"""Local dashboard sessions and one-time sign-in codes."""

import argparse
import hmac
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from backend.config import PROJECT_ROOT

COOKIE = "__Host-friday_session"
CSRF_HEADER = "X-Friday-CSRF"
LOCAL_ORIGINS = ("http://127.0.0.1:3000", "http://localhost:3000")
ABSOLUTE = 7 * 24 * 3600
IDLE = 12 * 3600
SETUP_TTL = 600
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_ID = re.compile(r"[a-zA-Z0-9_-]{43}")


def dashboard_origins(value=None):
    if not value:
        return LOCAL_ORIGINS
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or value != f"https://{parsed.netloc}"):
        raise ValueError("FRIDAY_DASHBOARD_ORIGIN must be an exact HTTPS origin.")
    return (value,)


def dashboard_auth_mode(value="required", public_origin=None):
    if value not in {"required", "local"}:
        raise ValueError("FRIDAY_AUTH_MODE must be required or local.")
    if value == "local" and public_origin:
        raise ValueError("FRIDAY_AUTH_MODE=local cannot be used with FRIDAY_DASHBOARD_ORIGIN.")
    return value


def _loopback(value):
    try:
        address = ip_address(value)
        return (getattr(address, "ipv4_mapped", None) or address).is_loopback
    except ValueError:
        return False


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def csrf_for(session):
    return digest("friday-csrf-v1:" + session)


def unauthorized():
    return HTTPException(401, "Dashboard sign-in is required.", headers={"WWW-Authenticate": "Bearer"})


class Sessions:
    def __init__(self, data_dir, *, origins=LOCAL_ORIGINS, bearer=None, clock=time.time, mode="required"):
        self.path = Path(data_dir) / "sessions.sqlite3"
        self.origins = origins
        self.bearer_digest = digest(bearer) if bearer and len(bearer) >= 32 else None
        self.clock = clock
        self.mode = mode

    def require_local_dashboard(self, request):
        # The local launcher uses uvicorn without proxy-header rewriting so the
        # ASGI peer and destination still describe the actual socket.
        server = request.scope.get("server")
        client = request.client
        failure = HTTPException(403, "Local dashboard access requires a same-origin loopback connection.")
        if (not client or not server or not _loopback(client.host) or not _loopback(server[0])
                or request.scope.get("scheme") != "http"):
            raise failure

        headers = request.headers
        host = headers.get("host", "")
        origin = "http://" + headers.get("x-forwarded-host", host)
        peers = headers.getlist("x-forwarded-for")
        if (host not in {f"127.0.0.1:{server[1]}", f"localhost:{server[1]}"}
                or origin not in LOCAL_ORIGINS
                or any(name in headers for name in ("forwarded", "x-real-ip", "x-forwarded-prefix"))
                or any(len(headers.getlist(name)) > 1 for name in (
                    "host", "origin", "sec-fetch-site", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-port",
                ))
                or any(not _loopback(peer.strip()) for chain in peers for peer in chain.split(","))
                or headers.get("x-forwarded-proto", "http") != "http"
                or headers.get("x-forwarded-port", "3000") != "3000"
                or headers.get("sec-fetch-site") != "same-origin"
                or headers.get("origin", origin) != origin
                or (request.method not in SAFE_METHODS and "origin" not in headers)):
            raise failure

    @contextmanager
    def _db(self, *, write=False):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.path, timeout=3) as db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS dashboard_sessions (
                        id TEXT PRIMARY KEY, expires REAL NOT NULL, seen REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS dashboard_setup (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), id TEXT NOT NULL, expires REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS dashboard_signin_attempts (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), since REAL NOT NULL, attempts INTEGER NOT NULL
                    );
                """)
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        except (OSError, sqlite3.Error):
            raise HTTPException(503, "Dashboard session storage is unavailable.") from None
        finally:
            if "db" in locals():
                db.close()

    def issue_code(self):
        code = token_urlsafe(32)
        with self._db(write=True) as db:
            db.execute("INSERT OR REPLACE INTO dashboard_setup VALUES (1,?,?)", (digest(code), self.clock() + SETUP_TTL))
            db.execute("DELETE FROM dashboard_signin_attempts")
        return code

    def _check_origin(self, request):
        origins = request.headers.getlist("origin")
        sites = request.headers.getlist("sec-fetch-site")
        if len(origins) != 1 or origins[0] not in self.origins or len(sites) > 1 or "cross-site" in sites:
            raise HTTPException(403, "Dashboard request origin is invalid.")

    def _active_cookie(self, value, *, renew=False):
        key = digest(value)
        now = self.clock()
        with self._db() as db:
            row = db.execute("SELECT expires,seen FROM dashboard_sessions WHERE id=?", (key,)).fetchone()
        if row is None or now >= row[0] or now - row[1] >= IDLE:
            raise unauthorized()
        if renew and now - row[1] >= 60:
            with self._db(write=True) as db:
                updated = db.execute("""UPDATE dashboard_sessions SET seen=MAX(seen,?)
                    WHERE id=? AND expires>? AND seen>?""", (now, key, now, now - IDLE))
                if not updated.rowcount:
                    raise unauthorized()
        return value

    def browser(self, request):
        value = request.cookies.get(COOKIE, "")
        sites = request.headers.getlist("sec-fetch-site")
        if not _ID.fullmatch(value) or "cross-site" in sites or len(sites) > 1:
            raise unauthorized()
        unsafe = request.method not in SAFE_METHODS
        if unsafe or request.headers.get("origin") is not None:
            self._check_origin(request)
        if unsafe:
            proof = request.headers.getlist(CSRF_HEADER)
            if (len(proof) != 1 or not re.fullmatch(r"[a-f0-9]{64}", proof[0])
                    or not hmac.compare_digest(proof[0], csrf_for(value))):
                raise HTTPException(403, "The dashboard request failed its CSRF check.")
        return self._active_cookie(value, renew=unsafe)

    def authorize(self, request: Request):
        if self.mode == "local":
            self.require_local_dashboard(request)
            return
        authorization = request.headers.get("authorization")
        if authorization is not None:
            if not self.bearer_digest:
                raise HTTPException(503, "Local bearer authorization is not configured.")
            scheme, _, supplied = authorization.partition(" ")
            if (len(supplied) <= 512 and scheme.lower() == "bearer"
                    and hmac.compare_digest(digest(supplied), self.bearer_digest)):
                return
            raise unauthorized()
        self.browser(request)

    def sign_in(self, request, supplied):
        self._check_origin(request)
        now = self.clock()
        candidate = digest(supplied)
        raw = token_urlsafe(32)
        with self._db(write=True) as db:
            row = db.execute("SELECT since,attempts FROM dashboard_signin_attempts WHERE singleton=1").fetchone()
            since, attempts = row if row and now - row[0] < 60 else (now, 0)
            if attempts >= 8:
                raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.", headers={"Retry-After": "60"})
            setup = db.execute("SELECT id,expires FROM dashboard_setup WHERE singleton=1").fetchone()
            use_code = bool(setup and now < setup[1] and hmac.compare_digest(setup[0], candidate))
            accepted = use_code or bool(self.bearer_digest and hmac.compare_digest(self.bearer_digest, candidate))
            if not accepted:
                db.execute("INSERT OR REPLACE INTO dashboard_signin_attempts VALUES (1,?,?)", (since, attempts + 1))
            else:
                db.execute("DELETE FROM dashboard_signin_attempts")
                if use_code:
                    db.execute("DELETE FROM dashboard_setup")
                db.execute("DELETE FROM dashboard_sessions WHERE expires<=? OR seen<=?", (now, now - IDLE))
                prior = request.cookies.get(COOKIE, "")
                if _ID.fullmatch(prior):
                    db.execute("DELETE FROM dashboard_sessions WHERE id=?", (digest(prior),))
                db.execute("INSERT INTO dashboard_sessions VALUES (?,?,?)", (digest(raw), now + ABSOLUTE, now))
        if not accepted:
            raise HTTPException(401, "The sign-in code or local token is invalid or expired.")
        return raw

    def sign_out(self, request, *, all_sessions=False):
        value = self.browser(request)
        with self._db(write=True) as db:
            if all_sessions:
                db.execute("DELETE FROM dashboard_sessions")
                db.execute("DELETE FROM dashboard_setup")
            else:
                db.execute("DELETE FROM dashboard_sessions WHERE id=?", (digest(value),))


def session_router(service):
    router = APIRouter(prefix="/api/session")

    @router.get("")
    def status(request: Request):
        if service.mode == "local":
            service.require_local_dashboard(request)
            return {"mode": "local"}
        return {"csrf": csrf_for(service.browser(request))}

    @router.post("", status_code=201)
    async def sign_in(request: Request, response: Response):
        if service.mode == "local":
            raise HTTPException(404, "Sign-in is disabled in local dashboard mode.")
        service._check_origin(request)
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, "Use the dashboard sign-in form.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 2048:
                raise HTTPException(413, "Sign-in input is too large.")
            data.extend(chunk)
        try:
            payload = json.loads(data)
            code = payload["code"]
            if not isinstance(code, str) or not 32 <= len(code) <= 512 or not code.isascii() or not code.isprintable():
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            raise HTTPException(422, "Enter a valid local sign-in code.") from None
        value = await run_in_threadpool(service.sign_in, request, code)
        response.set_cookie(COOKIE, value, max_age=ABSOLUTE, secure=True, httponly=True, samesite="strict", path="/")
        return {"csrf": csrf_for(value)}

    def clear(response):
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")

    @router.delete("", status_code=204)
    def sign_out(request: Request, response: Response):
        if service.mode == "local":
            raise HTTPException(404, "Dashboard sessions are disabled in local mode.")
        service.sign_out(request)
        clear(response)

    @router.delete("/all", status_code=204)
    def revoke(request: Request, response: Response):
        if service.mode == "local":
            raise HTTPException(404, "Dashboard sessions are disabled in local mode.")
        service.sign_out(request, all_sessions=True)
        clear(response)

    return router


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a single-use FRIDAY dashboard sign-in code.")
    parser.add_argument("command", choices=["setup"])
    parser.add_argument("--data-dir", default=os.environ.get("FRIDAY_DATA_DIR") or PROJECT_ROOT / "data")
    options = parser.parse_args()
    if dashboard_auth_mode(os.environ.get("FRIDAY_AUTH_MODE", "required"), os.environ.get("FRIDAY_DASHBOARD_ORIGIN")) == "local":
        parser.error("Sign-in codes are unused in local dashboard mode.")
    print(Sessions(options.data_dir).issue_code())
