from __future__ import annotations

import asyncio
import logging
import json
import sqlite3
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Callable, Iterator, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from backend.ai import (
    CredentialStore, ModelInfo, ModelProvider, ProviderError, ProviderReply,
    ProviderSettings, QuotaSnapshot, validate_reply,
)
from backend.vault import VaultError

ProviderID = Literal["gemini", "groq", "openrouter", "ollama"]
Task = Literal["planning", "extraction", "evaluation"]
_ORDER: list[ProviderID] = ["ollama", "openrouter", "gemini", "groq"]
_TRANSIENT = {"rate_limited", "quota_exhausted", "limit_unknown", "unavailable", "timeout"}
_PROBE_TTL = 300
_ROUTE_TIMEOUT = 8
_PROVIDER_TIMEOUT = 2
LOCAL_MODEL_ROUTE_TIMEOUT = 105
_Output = TypeVar("_Output", bound=BaseModel)


class RoutingPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    planning: Annotated[list[ProviderID], Field(max_length=4)] = Field(default_factory=lambda: _ORDER.copy())
    extraction: Annotated[list[ProviderID], Field(max_length=4)] = Field(default_factory=lambda: _ORDER.copy())
    evaluation: Annotated[list[ProviderID], Field(max_length=4)] = Field(default_factory=lambda: _ORDER.copy())
    daily_requests: int = Field(default=30, ge=0, le=1000)
    daily_per_provider: int = Field(default=20, ge=0, le=1000)
    retries: int = Field(default=1, ge=0, le=2)
    context_bytes: int = Field(default=12000, ge=1024, le=64000)
    cache_seconds: int = Field(default=120, ge=0, le=300)
    adaptive: bool = False

    @model_validator(mode="after")
    def unique_order(self) -> RoutingPreferences:
        for order in (self.planning, self.extraction, self.evaluation):
            if len(order) != len(set(order)):
                raise ValueError("Use each provider at most once per task.")
        return self


class RoutingPaused(ProviderError):
    def __init__(self, retry_at: float | None = None) -> None:
        super().__init__("routing_paused")
        self.retry_at = retry_at


@dataclass(frozen=True)
class RoutePermit:
    provider: ProviderID
    guard: Callable[[str, bool], None]
    observe: Callable[[Literal["check", "result"], bool, ProviderReply | None], None]


class Usage(BaseModel):
    provider: ProviderID
    checks: int = 0
    requests: int = 0
    responses: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    reported_cost_usd: float | None = None
    average_latency_ms: int | None = None


class RoutingDecision(BaseModel):
    task: Task
    privacy: Literal["local", "public"]
    provider: ProviderID | None
    outcome: Literal["selected", "cache_hit", "paused", "context_limit", "rejected"]
    latency_ms: int
    context_bytes: int
    pinned: bool
    strategy: Literal["configured", "latency", "headroom"] = "configured"


class _Probe(BaseModel):
    info: ModelInfo | None = None
    checked_at: float
    error: str | None = None
    blocked_until: float = 0
    cost_alert: bool = False


class ProviderView(ProviderSettings):
    requires_key: bool
    connection: Literal["not_configured", "untested", "connected", "failed", "stale"]
    zero_cost_verified: bool
    free_tier_confirmed: bool
    structured: bool
    quota: QuotaSnapshot | None
    blocked_until: float | None
    cost_alert: bool


def _day() -> str:
    return datetime.now(UTC).date().isoformat()


class RoutingStore:
    def __init__(self, credentials: CredentialStore) -> None:
        self.credentials = credentials

    @contextmanager
    def _db(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self.credentials._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS routing_preferences (
                    id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS routing_probes (
                    provider TEXT PRIMARY KEY, version TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS routing_usage (
                    day TEXT, provider TEXT, checks INTEGER NOT NULL DEFAULT 0,
                    requests INTEGER NOT NULL DEFAULT 0, responses INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER, output_tokens INTEGER, reported_cost_usd REAL,
                    PRIMARY KEY(day, provider)
                );
                CREATE TABLE IF NOT EXISTS routing_decisions (
                    seq INTEGER PRIMARY KEY, day TEXT NOT NULL, data TEXT NOT NULL
                );
            """)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _preferences(db: sqlite3.Connection) -> RoutingPreferences:
        row = db.execute("SELECT data FROM routing_preferences WHERE id = 1").fetchone()
        return RoutingPreferences.model_validate_json(row["data"]) if row else RoutingPreferences()

    def preferences(self) -> RoutingPreferences:
        with self._db() as db:
            return self._preferences(db)

    def save_preferences(self, preferences: RoutingPreferences) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO routing_preferences VALUES (1, ?)", (preferences.model_dump_json(),))

    @staticmethod
    def _read_probe(db, provider, version) -> _Probe | None:
        row = db.execute(
            "SELECT data FROM routing_probes WHERE provider = ? AND version = ?", (provider, version)
        ).fetchone()
        return _Probe.model_validate_json(row["data"]) if row else None

    @staticmethod
    def _save_probe(db, provider, version, probe: _Probe) -> None:
        db.execute("INSERT OR REPLACE INTO routing_probes VALUES (?, ?, ?)", (provider, version, probe.model_dump_json()))

    def probe(self, provider: str, version: str | None) -> _Probe | None:
        with self._db() as db:
            return self._read_probe(db, provider, version)

    @staticmethod
    def _confirmed(db, provider, version):
        return provider == "gemini" and db.execute("SELECT 1 FROM gemini_free_tier WHERE version = ?", (version,)).fetchone() is not None

    def confirmed(self, provider, version):
        with self._db() as db:
            return self._confirmed(db, provider, version)

    def confirm_gemini(self, confirmed: bool):
        with self._db(write=True) as db:
            if not confirmed:
                db.execute("DELETE FROM gemini_free_tier")
                return
            row = self.credentials._read(db, "gemini")
            if row is None or not row["credential"]:
                raise ProviderError("not_configured")
            db.execute("INSERT OR REPLACE INTO gemini_free_tier VALUES (1, ?)", (self.credentials._version(row),))

    @classmethod
    def _zero_cost(cls, db, provider, version, info):
        # Gemini eligibility is based on the operator's confirmation, never inferred from metadata.
        return cls._confirmed(db, provider, version) if provider == "gemini" else info.zero_cost_verified

    def begin_check(self, provider: str) -> None:
        with self._db() as db:
            db.execute("""
                INSERT INTO routing_usage (day, provider, checks) VALUES (?, ?, 1)
                ON CONFLICT(day, provider) DO UPDATE SET checks = checks + 1
            """, (_day(), provider))

    def record_probe(self, provider: str, version: str, probe: _Probe) -> None:
        with self._db(write=True) as db:
            row = self.credentials._read(db, provider)
            if row is None or self.credentials._version(row) != version:
                return
            old = self._read_probe(db, provider, version)
            if old:
                probe.cost_alert = old.cost_alert
                probe.blocked_until = max(old.blocked_until, probe.blocked_until)
            self._save_probe(db, provider, version, probe)

    def reserve(self, provider: str, version: str) -> str | None:
        day = _day()
        with self._db(write=True) as db:
            config = self.credentials._read(db, provider)
            if config is None or self.credentials._version(config) != version:
                raise ProviderError("not_configured")
            probe = self._read_probe(db, provider, version)
            if (
                not probe or probe.cost_alert or probe.blocked_until > time.time()
                or time.time() - probe.checked_at >= _PROBE_TTL
                or not probe.info or not self._zero_cost(db, provider, version, probe.info) or not probe.info.structured
            ):
                raise ProviderError("unavailable")
            policy = self._preferences(db)
            totals = db.execute("""
                SELECT COALESCE(SUM(requests), 0),
                    COALESCE(SUM(CASE WHEN provider = ? THEN requests ELSE 0 END), 0)
                FROM routing_usage WHERE day = ?
            """, (provider, day)).fetchone()
            if totals[0] >= policy.daily_requests or totals[1] >= policy.daily_per_provider:
                return None
            db.execute("""
                INSERT INTO routing_usage (day, provider, requests) VALUES (?, ?, 1)
                ON CONFLICT(day, provider) DO UPDATE SET requests = requests + 1
            """, (day, provider))
            return day

    def record_result(
        self, provider: str, version: str, day: str, *,
        reply: ProviderReply | None = None, quota: QuotaSnapshot | None = None,
        delay: float = 0,
    ) -> None:
        with self._db(write=True) as db:
            if reply:
                db.execute("""
                    UPDATE routing_usage SET responses = responses + 1,
                        input_tokens = COALESCE(input_tokens + ?, input_tokens, ?),
                        output_tokens = COALESCE(output_tokens + ?, output_tokens, ?),
                        reported_cost_usd = COALESCE(reported_cost_usd + ?, reported_cost_usd, ?)
                    WHERE day = ? AND provider = ?
                """, (
                    reply.input_tokens, reply.input_tokens, reply.output_tokens, reply.output_tokens,
                    reply.reported_cost_usd, reply.reported_cost_usd, day, provider,
                ))
            probe = self._read_probe(db, provider, version)
            if probe:
                if quota and probe.info:
                    probe.info.quota = quota
                if delay:
                    probe.blocked_until = max(probe.blocked_until, time.time() + delay)
                if reply and (reply.reported_cost_usd or 0) > 0:
                    probe.cost_alert = True
                self._save_probe(db, provider, version, probe)

    def usage(self, providers: dict[str, ModelProvider]) -> list[Usage]:
        with self._db() as db:
            records = {
                row["provider"]: dict(row)
                for row in db.execute("SELECT * FROM routing_usage WHERE day = ?", (_day(),)).fetchall()
            }
            latency = {row["provider"]: row["latency"] for row in db.execute("""
                SELECT json_extract(data,'$.provider') AS provider,
                       CAST(AVG(json_extract(data,'$.latency_ms')) AS INTEGER) AS latency
                FROM routing_decisions WHERE day=? AND json_extract(data,'$.outcome')='selected'
                GROUP BY provider
            """, (_day(),))}
        return [
            Usage.model_validate({**records.get(provider, {}), "provider": provider, "average_latency_ms": latency.get(provider),
                "estimated_cost_usd": 0.0 if records.get(provider, {}).get("requests") else None})
            for provider in providers
        ]

    def record_decision(self, decision: RoutingDecision) -> None:
        with self._db(write=True) as db:
            db.execute("INSERT INTO routing_decisions(day,data) VALUES (?,?)", (_day(), decision.model_dump_json()))
            db.execute("DELETE FROM routing_decisions WHERE seq <= (SELECT MAX(seq)-200 FROM routing_decisions)")

    def decisions(self) -> list[RoutingDecision]:
        with self._db() as db:
            return [RoutingDecision.model_validate_json(row["data"]) for row in
                    db.execute("SELECT data FROM routing_decisions WHERE day=? ORDER BY seq DESC LIMIT 50", (_day(),))]

    def latency_samples(self, task: Task) -> dict[str, int]:
        samples: dict[str, list[int]] = {}
        for decision in self.decisions():
            if (decision.task == task and decision.privacy == "public" and decision.provider
                    and decision.outcome == "selected" and not decision.pinned):
                samples.setdefault(decision.provider, []).append(decision.latency_ms)
        return {provider: sorted(values)[len(values) // 2] for provider, values in samples.items() if len(values) >= 3}


def _quota_delay(quota: QuotaSnapshot | None) -> float:
    if quota and (quota.remaining_requests == 0 or quota.remaining_tokens == 0):
        return max(1, quota.retry_after_seconds or 60)
    return 0


def _failure_delay(error: ProviderError, attempt: int) -> float:
    if error.quota and error.quota.retry_after_seconds is not None:
        return max(0.1, error.quota.retry_after_seconds)
    if error.code == "quota_exhausted":
        return 300
    if error.code in ("rate_limited", "limit_unknown"):
        return 2
    if error.code in _TRANSIENT:
        return 0.15 * 2 ** min(attempt, 3)
    return 60


class ModelRouter:
    def __init__(self, providers: dict[str, ModelProvider], credentials: CredentialStore, *,
                 generation_enabled: bool = False, require_approval: bool = False) -> None:
        self.providers = providers
        self.credentials = credentials
        self.store = RoutingStore(credentials)
        self.generation_enabled = generation_enabled
        self.require_approval = require_approval
        self._cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._public_slots = [asyncio.Lock() for _ in range(32)]

    def view(self, provider: ModelProvider) -> ProviderView:
        settings = self.credentials.settings(provider)
        configured = bool(settings.model and (provider.id == "ollama" or settings.has_api_key))
        version = self.credentials.version(provider.id) if configured else None
        probe = self.store.probe(provider.id, version) if configured else None
        confirmed = self.store.confirmed(provider.id, version)
        fresh = bool(probe and time.time() - probe.checked_at < _PROBE_TTL)
        connection = "not_configured" if not configured else "untested"
        if probe:
            connection = ("failed" if probe.error else "connected") if fresh else "stale"
        return ProviderView(
            **settings.model_dump(), requires_key=provider.id != "ollama", connection=connection,
            zero_cost_verified=bool(provider.id != "gemini" and fresh and probe.info and probe.info.zero_cost_verified and not probe.cost_alert),
            free_tier_confirmed=confirmed,
            structured=bool(fresh and probe.info and probe.info.structured),
            quota=probe.info.quota if probe and probe.info else None,
            blocked_until=probe.blocked_until if probe and probe.blocked_until > time.time() else None,
            cost_alert=bool(probe and probe.cost_alert),
        )

    async def check(self, provider: ModelProvider) -> None:
        await self._check(provider, self.credentials.snapshot(provider.id))

    async def _check(self, provider: ModelProvider, snapshot: tuple[str, int, SecretStr, str]) -> _Probe:
        model, timeout, key, version = snapshot
        self.store.begin_check(provider.id)
        try:
            async with asyncio.timeout(timeout):
                info = await provider.check_connection(model, key, timeout)
        except (ProviderError, TimeoutError) as failure:
            error = failure if isinstance(failure, ProviderError) else ProviderError("timeout")
            self.store.record_probe(provider.id, version, _Probe(
                error=error.code, info=ModelInfo(quota=error.quota) if error.quota else None,
                checked_at=time.time(), blocked_until=time.time() + _failure_delay(error, 0),
            ))
            raise error from None
        probe = _Probe(info=info, checked_at=time.time())
        if info and (delay := _quota_delay(info.quota)):
            probe.blocked_until = time.time() + delay
        self.store.record_probe(provider.id, version, probe)
        return self.store.probe(provider.id, version) or probe

    def _prefer(self, eligible, task, size):
        """Adapt between comparable, currently eligible routes only."""
        if len(eligible) < 2:
            return eligible, "configured"
        samples = self.store.latency_samples(task)
        observed = {}
        now = time.time()
        for provider in eligible:
            version = self.credentials.version(provider.id)
            probe = self.store.probe(provider.id, version)
            if not (probe and probe.info and probe.info.structured and probe.info.context_tokens
                    and now - probe.checked_at < _PROBE_TTL and not probe.error
                    and not probe.cost_alert and probe.blocked_until <= now
                    and not _quota_delay(probe.info.quota)
                    and (self.store.confirmed(provider.id, version) if provider.id == "gemini" else probe.info.zero_cost_verified)
                    and size + 1280 <= probe.info.context_tokens):
                # Preserve configured priority and hard quota stops when availability changes.
                return eligible, "configured"
            observed[provider.id] = probe.info.context_tokens
        if size >= 4000:
            return sorted(eligible, key=lambda provider: -observed[provider.id]), "headroom"
        if all(provider.id in samples for provider in eligible):
            return sorted(eligible, key=lambda provider: samples[provider.id]), "latency"
        return eligible, "configured"

    def _decision(self, **data) -> None:
        try:
            self.store.record_decision(RoutingDecision(**data))
        except (sqlite3.Error, VaultError):
            logging.getLogger(__name__).warning("Routing metrics could not be recorded.")

    async def generate(
        self, prompt: str, output: type[_Output], *, task: Task = "planning",
        privacy: Literal["local", "public"] = "local",
        allowed_cloud: frozenset[ProviderID] = frozenset(),
        permit: RoutePermit | None = None,
    ) -> _Output:
        if not self.generation_enabled or (self.require_approval and permit is None):
            raise ProviderError("generation_disabled")
        if privacy not in ("local", "public") or task not in ("planning", "extraction", "evaluation"):
            raise ProviderError("invalid_request")
        policy = self.store.preferences()
        schema = output.model_json_schema()
        schema_bytes = json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode()
        context = prompt.encode() + b"\0" + schema_bytes
        started = time.monotonic()
        provider_id, outcome, strategy = None, "paused", "configured"
        if len(context) > policy.context_bytes:
            self._decision(task=task, privacy=privacy, provider=None,
                outcome="context_limit", latency_ms=0, context_bytes=len(context), pinned=permit is not None)
            raise ProviderError("context_limit")
        eligible = [
            self.providers[name] for name in getattr(policy, task)
            if name in self.providers and (name == "ollama" or (privacy == "public" and name in allowed_cloud))
            and (permit is None or name == permit.provider)
        ]
        if policy.adaptive and permit is None:
            eligible, strategy = self._prefer(eligible, task, len(context))
        # Approved and private calls never share work. Public duplicates wait for the
        # first call to populate its validated cache entry.
        slot = self._public_slots[sha256(context).digest()[0] % len(self._public_slots)]
        try:
            route_timeout = LOCAL_MODEL_ROUTE_TIMEOUT if any(provider.id == "ollama" for provider in eligible) else _ROUTE_TIMEOUT
            async with asyncio.timeout(route_timeout):
                if permit is None and privacy == "public" and policy.cache_seconds:
                    async with slot:
                        result, provider_id, outcome = await self._route(
                            eligible, policy, task, privacy, prompt, schema, context, output, permit)
                else:
                    result, provider_id, outcome = await self._route(
                        eligible, policy, task, privacy, prompt, schema, context, output, permit)
                return result
        except TimeoutError:
            raise RoutingPaused() from None
        except ProviderError as error:
            if not isinstance(error, RoutingPaused):
                outcome = "rejected"
            raise
        finally:
            self._decision(task=task, privacy=privacy, provider=provider_id,
                outcome=outcome, latency_ms=round((time.monotonic() - started) * 1000),
                context_bytes=len(context), pinned=permit is not None, strategy=strategy)

    async def _route(self, eligible, policy, task, privacy, prompt, schema, context, output, permit):
        next_times: list[float] = []
        candidates = eligible
        for round_number in range(policy.retries + 1):
            retry_delays: list[float] = []
            retry_providers = []
            for provider in candidates:
                try:
                    snapshot = self.credentials.snapshot(provider.id)
                except (ProviderError, VaultError):
                    continue
                model, timeout, key, version = snapshot
                gemini = provider.id == "gemini"
                if gemini and not self.store.confirmed(provider.id, version):
                    continue
                if permit:
                    permit.guard(version, False)
                local = provider.id == "ollama"
                timeout = min(timeout, 30 if local else 5 if gemini else _PROVIDER_TIMEOUT)
                snapshot = model, min(timeout, _PROVIDER_TIMEOUT) if local else timeout, key, version
                probe = self.store.probe(provider.id, version)
                if probe and probe.cost_alert:
                    continue
                moment = time.time()
                if probe and probe.blocked_until > moment:
                    if gemini:
                        raise RoutingPaused(probe.blocked_until)
                    next_times.append(probe.blocked_until)
                    continue
                if probe is None or probe.error or moment - probe.checked_at >= _PROBE_TTL or (
                    probe.info and _quota_delay(probe.info.quota)
                ):
                    try:
                        probe = await self._check(provider, snapshot)
                        if permit:
                            permit.observe("check", True, None)
                    except ProviderError:
                        if permit:
                            permit.observe("check", False, None)
                        failed = self.store.probe(provider.id, version)
                        if failed and failed.blocked_until > moment:
                            if gemini:
                                raise RoutingPaused(failed.blocked_until) from None
                            next_times.append(failed.blocked_until)
                            remaining = failed.blocked_until - time.time()
                            if 0 < remaining <= 0.8:
                                retry_delays.append(remaining)
                                retry_providers.append(provider)
                        continue
                info = probe.info
                if not info or (not gemini and not info.zero_cost_verified) or not info.structured or not info.context_tokens:
                    continue
                if probe.cost_alert or probe.blocked_until > time.time():
                    if probe.blocked_until > time.time():
                        if gemini:
                            raise RoutingPaused(probe.blocked_until)
                        next_times.append(probe.blocked_until)
                    continue
                budget = len(context) + 1280  # Conservative UTF-8 bound plus output and provider framing.
                if budget > info.context_tokens:
                    continue
                # A cache hit still requires an eligible route and the same provider configuration.
                fingerprint = sha256(f"{provider.id}:{version}:{task}:{privacy}:".encode() + context).hexdigest()
                cached = self._cache.get(fingerprint) if permit is None and privacy == "public" and policy.cache_seconds else None
                if cached and time.monotonic() - cached[0] <= policy.cache_seconds:
                    if self.credentials.version(provider.id) != version or gemini and not self.store.confirmed(provider.id, version):
                        continue
                    self._cache.move_to_end(fingerprint)
                    return validate_reply(cached[1], output), provider.id, "cache_hit"
                warm = getattr(provider, "warm_model", None) if local else None
                if warm:
                    try:
                        await warm(model, key)
                    except ProviderError as error:
                        retry_at = time.time() + max(5, _failure_delay(error, round_number))
                        if permit:
                            raise RoutingPaused(retry_at) from None
                        next_times.append(retry_at)
                        continue
                try:
                    day = self.store.reserve(provider.id, version)
                except ProviderError:
                    continue
                if day is None:
                    tomorrow = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    if gemini:
                        raise RoutingPaused(tomorrow.timestamp())
                    next_times.append(tomorrow.timestamp())
                    continue
                if permit:
                    permit.guard(version, True)
                try:
                    async with asyncio.timeout(timeout):
                        raw = await provider.generate_json(model, key, timeout, prompt, schema)
                except (ProviderError, TimeoutError) as failure:
                    error = failure if isinstance(failure, ProviderError) else ProviderError("timeout")
                    delay = _failure_delay(error, round_number)
                    self.store.record_result(provider.id, version, day, quota=error.quota, delay=delay)
                    if permit:
                        permit.observe("result", False, None)
                        raise RoutingPaused(time.time() + delay) from None
                    if gemini and (error.code in ("quota_exhausted", "rate_limited", "limit_unknown") or _quota_delay(error.quota)):
                        raise RoutingPaused(time.time() + delay) from None
                    next_times.append(time.time() + delay)
                    if error.code in _TRANSIENT and delay <= 0.8:
                        retry_delays.append(delay)
                        retry_providers.append(provider)
                    continue
                reply = raw if isinstance(raw, ProviderReply) else ProviderReply(text=raw)
                self.store.record_result(provider.id, version, day, reply=reply, quota=reply.quota, delay=_quota_delay(reply.quota))
                if permit:
                    permit.observe("result", (reply.reported_cost_usd or 0) == 0, reply)
                if (reply.reported_cost_usd or 0) > 0:
                    raise RoutingPaused()
                try:
                    result = validate_reply(reply, output)
                except ProviderError:
                    if permit:
                        raise
                    continue
                if permit is None and privacy == "public" and policy.cache_seconds and len(reply.text.encode()) <= 65536:
                    self._cache[fingerprint] = (time.monotonic(), reply.text)
                    self._cache.move_to_end(fingerprint)
                    if len(self._cache) > 64:
                        self._cache.popitem(last=False)
                return result, provider.id, "selected"
            if round_number == policy.retries or not retry_delays:
                break
            await asyncio.sleep(max(retry_delays) + 0.005)
            candidates = retry_providers
        raise RoutingPaused(min((when for when in next_times if when > time.time()), default=None))
