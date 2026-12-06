from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol

import httpx
from pydantic import ValidationError

from backend.job_models import Compensation, JobData, RefreshStatus, SourceView, canonical_job_url, safe_job_url
from backend.provider_http import read_json

PAGE_SIZE = 100
MAX_PAGES = 20
MAX_ROWS = 5000
REQUEST_TIMEOUT = 5
_NOT_MODIFIED = object()
MAX_RESPONSE = 6 * 1024 * 1024


@dataclass
class Page:
    jobs: list[tuple[str, JobData]] = field(default_factory=list)
    skipped: int = 0
    complete: bool = False
    unchanged: bool = False
    etag: str | None = None
    modified: str | None = None


class SourceFailure(RuntimeError):
    def __init__(self, status: RefreshStatus, retry_after: float = 0) -> None:
        super().__init__(status)
        self.status = status
        self.retry_after = retry_after


class JobSource(Protocol):
    def host(self, source: SourceView) -> str: ...

    def pages(
        self, source: SourceView, client: httpx.AsyncClient,
        before_request: Callable[[str], Awaitable[None]], validators: dict[str, str],
    ) -> AsyncIterator[Page]: ...


class _VisibleText(HTMLParser):
    _BLOCK = ("br", "li", "ul", "ol", "div", "p", "h1", "h2", "h3", "h4", "tr")
    _HIDDEN = ("script", "style", "template")

    def __init__(self) -> None:
        super().__init__()
        self.fragments: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        elif tag in self._BLOCK and not self.hidden:
            self.fragments.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self._BLOCK:
            self.fragments.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.fragments.append(data)


def _text(value: object, limit: int = 240) -> str | None:
    return (" ".join(value.split())[:limit] or None) if isinstance(value, str) else None


def _description(plain: object, html: object = None) -> str | None:
    if isinstance(plain, str) and plain.strip():
        return plain.strip()[:24000]
    if not isinstance(html, str):
        return None
    parser = _VisibleText()
    try:
        parser.feed(unescape(unescape(html[:100000])))
        parser.close()
    except (AssertionError, ValueError):
        return None
    return ("\n".join(line.strip() for line in "".join(parser.fragments).splitlines() if line.strip())[:24000] or None)


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _locations(*values) -> list[str]:
    return list(dict.fromkeys(text for value in values if (text := _text(value))))[:24]


def _workplace(value: object) -> str | None:
    return {"onsite": "on_site", "remote": "remote", "hybrid": "hybrid"}.get(
        str(value).lower().replace("-", "").replace("_", "")
    )


def _date(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 45:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def _pay(data: dict, summary: object = None, *, ashby: bool = False) -> Compensation | None:
    details = {
        "minimum": _amount(data.get("minValue" if ashby else "min")),
        "maximum": _amount(data.get("maxValue" if ashby else "max")),
        "currency": _text(data.get("currencyCode" if ashby else "currency")),
        "interval": _text(data.get("interval")),
        "summary": _text(summary, 600),
    }
    try:
        return Compensation.model_validate(details)
    except ValidationError:
        return Compensation(summary=details["summary"]) if details["summary"] else None


def _amount(value: object) -> int | float | None:
    return value if type(value) in (int, float) and 0 <= value <= 10**12 else None


def _greenhouse(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    if "internal_job_id" in item and item["internal_job_id"] is None:
        return None
    if type(item.get("id")) is not int or item["id"] <= 0:
        raise ValueError
    metadata = {
        str(entry.get("name", "")).strip().casefold(): entry.get("value")
        for entry in map(_object, _list(item.get("metadata")))
    }
    url = safe_job_url(item.get("absolute_url")) if isinstance(item.get("absolute_url"), str) else None
    sponsorship = _text(metadata.get("visa sponsorship"))
    return str(item["id"]), JobData(
        company=source.company, title=_text(item.get("title")), description=_description(None, item.get("content")),
        locations=_locations(_object(item.get("location")).get("name")),
        posting_url=url, application_url=url, posting_date=_date(item.get("first_published")),
        deadline=_date(item.get("application_deadline")),
        employment_type=_text(metadata.get("employment type")),
        eligibility=_text(metadata.get("eligibility"), 600),
        work_authorization=_text(metadata.get("work authorization"), 600),
        sponsorship={"yes": "offered", "no": "not_offered"}.get(sponsorship.casefold() if sponsorship else ""),
        compensation=_pay({}, metadata.get("salary range")),
    )


def _lever(item: dict, source: SourceView) -> tuple[str, JobData]:
    key = item.get("id")
    if not isinstance(key, str) or not key.strip() or len(key) > 120 or any(ord(char) < 33 for char in key):
        raise ValueError
    categories = _object(item.get("categories"))
    sections = [_description(item.get("descriptionPlain"), item.get("description"))]
    for entry in map(_object, _list(item.get("lists"))[:64]):
        sections.extend((_text(entry.get("text")), _description(None, entry.get("content"))))
    sections.append(_description(item.get("additionalPlain"), item.get("additional")))
    return key, JobData(
        title=_text(item.get("text")), company=source.company,
        description="\n\n".join(section for section in sections if section)[:24000] or None,
        locations=_locations(categories.get("location"), *_list(categories.get("allLocations"))[:24]),
        employment_type=_text(categories.get("commitment")), workplace_type=_workplace(item.get("workplaceType")),
        compensation=_pay(_object(item.get("salaryRange")), item.get("salaryDescriptionPlain")),
        posting_url=safe_job_url(item["hostedUrl"]) if isinstance(item.get("hostedUrl"), str) else None,
        application_url=safe_job_url(item["applyUrl"]) if isinstance(item.get("applyUrl"), str) else None,
    )


def _ashby(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    listed = item.get("isListed")
    if listed is False:
        return None
    if listed is not True:
        raise ValueError
    url = safe_job_url(item["jobUrl"]) if isinstance(item.get("jobUrl"), str) else None
    key = canonical_job_url(url)
    if key is None:
        raise ValueError
    compensation = _object(item.get("compensation"))
    salary = [
        component for component in map(_object, _list(compensation.get("summaryComponents")))
        if component.get("compensationType") == "Salary"
    ]
    return key, JobData(
        title=_text(item.get("title")), company=source.company,
        description=_description(item.get("descriptionPlain"), item.get("descriptionHtml")),
        locations=_locations(item.get("location"), *(value.get("location") for value in map(_object, _list(item.get("secondaryLocations"))[:24]))),
        workplace_type=_workplace(item.get("workplaceType")), employment_type=_text(item.get("employmentType")),
        compensation=_pay(
            salary[0] if len(salary) == 1 else {},
            compensation.get("scrapeableCompensationSalarySummary") or compensation.get("compensationTierSummary"),
            ashby=True,
        ),
        posting_date=_date(item.get("publishedAt")), posting_url=url,
        application_url=safe_job_url(item["applyUrl"]) if isinstance(item.get("applyUrl"), str) else None,
    )


def _normalize(items: list, source: SourceView, normalizer) -> Page:
    page = Page(skipped=max(0, len(items) - MAX_ROWS))
    identifiers = set()
    for item in items[:MAX_ROWS]:
        try:
            if not isinstance(item, dict):
                raise ValueError
            result = normalizer(item, source)
            if result is None:
                continue
            if result[0] in identifiers:
                raise ValueError
            identifiers.add(result[0])
            page.jobs.append(result)
        except (ValidationError, ValueError):
            page.skipped += 1
    return page


def _retry_seconds(value: str | None) -> float:
    if value and len(value) < 100:
        if value.isascii() and value.isdecimal():
            return min(253402214400 - datetime.now(UTC).timestamp(), max(1, int(value)))
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is not None:
                return max(1, (parsed - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return 60


async def _get(client, before_request, host, path, *, params=None, validators=None):
    await before_request(host)
    try:
        async with client.stream("GET", f"https://{host}{path}", params=params, headers=validators) as response:
            status = response.status_code
            if status == 304 and validators:
                return _NOT_MODIFIED, response.headers
            if status == 429:
                raise SourceFailure("rate_limited", _retry_seconds(response.headers.get("retry-after")))
            if status in (401, 403, 451):
                raise SourceFailure("restricted")
            if status == 503 and response.headers.get("retry-after"):
                raise SourceFailure("unavailable", _retry_seconds(response.headers["retry-after"]))
            if status != 200:
                raise SourceFailure("unavailable")
            return await read_json(response, MAX_RESPONSE), response.headers
    except httpx.TimeoutException:
        raise SourceFailure("timeout") from None
    except httpx.RequestError:
        raise SourceFailure("unavailable") from None


def _validator(value: str | None) -> str | None:
    return value if value and len(value) <= 256 and value.isascii() and all(32 <= ord(c) < 127 for c in value) else None


class SnapshotBoard:
    def __init__(self, provider: str) -> None:
        self.provider = provider

    def host(self, source: SourceView) -> str:
        return "boards-api.greenhouse.io" if self.provider == "greenhouse" else "api.ashbyhq.com"

    async def pages(self, source, client, before_request, validators):
        greenhouse = self.provider == "greenhouse"
        path = f"/v1/boards/{source.board}/jobs" if greenhouse else f"/posting-api/job-board/{source.board}"
        params = {"content": "true"} if greenhouse else {"includeCompensation": "true"}
        payload, headers = await _get(client, before_request, self.host(source), path, params=params, validators=validators)
        if payload is _NOT_MODIFIED:
            yield Page(unchanged=True)
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise SourceFailure("invalid")
        items = payload["jobs"]
        page = _normalize(items, source, _greenhouse if greenhouse else _ashby)
        if greenhouse:
            total = _object(payload.get("meta")).get("total")
            expected = type(total) is int and total == len(items)
        else:
            expected = payload.get("apiVersion") == "1"
        page.complete = expected and not page.skipped
        page.etag = _validator(headers.get("etag"))
        page.modified = _validator(headers.get("last-modified"))
        yield page


class LeverBoard:
    def host(self, source: SourceView) -> str:
        return "api.eu.lever.co" if source.region == "eu" else "api.lever.co"

    async def pages(self, source, client, before_request, validators):
        seen = set()
        for index in range(MAX_PAGES):
            items, _ = await _get(client, before_request, self.host(source), f"/v0/postings/{source.board}", params={
                "mode": "json", "skip": index * PAGE_SIZE, "limit": PAGE_SIZE,
            })
            if not isinstance(items, list) or len(items) > PAGE_SIZE:
                raise SourceFailure("invalid")
            page = _normalize(items, source, _lever)
            current = {key for key, _ in page.jobs}
            if seen.intersection(current):
                # Offset feeds can move while paging. Keep the earlier reads and leave listings open.
                raise SourceFailure("invalid")
            seen.update(current)
            page.complete = len(items) < PAGE_SIZE
            yield page
            if page.complete:
                break


SOURCES: dict[str, JobSource] = {
    "greenhouse": SnapshotBoard("greenhouse"), "lever": LeverBoard(), "ashby": SnapshotBoard("ashby"),
}
