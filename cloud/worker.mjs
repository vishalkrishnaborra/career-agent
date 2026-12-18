import { listingUrl, runSchedule } from "./scheduler.mjs";
import { privateReadOwner, privateReadsEnabled, privateReadWorker } from "./private-reads.mjs";
import { cleanupWorkspace, ownerWorkspace, workerWorkspace, workspaceEnabled } from "./workspace-relay.mjs";
import { callbackPath, clearGoogle, googleReady, startGoogle, verifyGoogle } from "./google-sign-in.mjs";

const encoder = new TextEncoder();
const sessionCookie = "__Host-friday_cloud";
const googleSessionAge = 30 * 86400;
const passwordMode = (env) => env.CLOUD_SIGN_IN === "password";
const passwordRecord = (env) => /^([a-zA-Z0-9_.-]{1,64}):([a-f0-9]{32}):([a-f0-9]{64})$/.exec(env.CLOUD_PASSWORD_RECORD ?? "");

async function passwordMatches(env, body, record) {
  if (typeof body?.username !== "string" || typeof body.password !== "string") return false;
  const length = Array.from(body.password).length;
  if (length < 5 || length > 256) return false;
  const pepper = await crypto.subtle.importKey("raw", encoder.encode(env.CLOUD_SESSION_KEY),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const input = await crypto.subtle.sign("HMAC", pepper, encoder.encode("friday-password:" + body.password));
  const key = await crypto.subtle.importKey("raw", input, "PBKDF2", false, ["deriveBits"]);
  const digest = hex(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", iterations: 100000,
    salt: Uint8Array.from(record[2].match(/../g), (byte) => parseInt(byte, 16)) }, key, 256));
  return await equal(digest, record[3]) && body.username === record[1];
}
const secretPattern = /^[A-Za-z0-9_-]{43,96}$/;
const headers = {
  "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "Content-Security-Policy": "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
};
const json = (body, status = 200, extra = {}) => Response.json(body, { status, headers: { ...headers, ...extra } });
const unauthorized = () => json({ detail: "Dashboard sign-in is required." }, 401, { "WWW-Authenticate": "Session" });
const hex = (buffer) => [...new Uint8Array(buffer)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
const csrfFor = async (value) => hex(await crypto.subtle.digest("SHA-256", encoder.encode("friday-cloud-csrf:" + value)));
const cookie = (value, age) => sessionCookie + "=" + value + "; Max-Age=" + age + "; Path=/; Secure; HttpOnly; SameSite=Strict";
const allowedKinds = new Set(["completed", "released"]);
const pendingReasons = new Set(["running", "needs_review", "busy", "paused", "configure_local_model", "needs_job_evidence"]);
const terminalReasons = new Set(["captcha", "manual_intervention", "failed", "uncertain", "cancelled", "unavailable"]);

function configured(env, origin) {
  const keys = [env.CLOUD_OWNER_TOKEN, env.CLOUD_SESSION_KEY, env.CLOUD_WORKER_TOKEN];
  const local = /^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$/.test(origin) && env.CLOUD_LOCAL === "1";
  const https = !env.CLOUD_LOCAL && /^https:\/\/[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.workers\.dev$/.test(origin);
  return origin === env.CLOUD_ORIGIN && (https || local) && keys.every((key) => secretPattern.test(key ?? "")) &&
    new Set(keys).size === 3;
}

async function equal(candidate, expected) {
  if (!secretPattern.test(candidate)) return false;
  const key = await crypto.subtle.importKey("raw", encoder.encode(expected), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
  const signature = await crypto.subtle.sign("HMAC", key, encoder.encode(expected));
  return crypto.subtle.verify("HMAC", key, signature, encoder.encode(candidate));
}

async function signed(env, value) {
  const key = await crypto.subtle.importKey("raw", encoder.encode(env.CLOUD_SESSION_KEY),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
  const identity = passwordMode(env) ? "password:" + env.CLOUD_PASSWORD_RECORD : env.CLOUD_SIGN_IN === "google"
    ? "google:" + JSON.stringify([env.CLOUD_GOOGLE_CLIENT_ID, env.CLOUD_GOOGLE_OWNER_SUB || env.CLOUD_GOOGLE_OWNER_EMAIL, env.CLOUD_OWNER_TOKEN])
    : env.CLOUD_OWNER_TOKEN;
  return [key, encoder.encode(env.CLOUD_ORIGIN + "\n" + identity + "\n" + value)];
}

async function session(request, env) {
  const value = request.headers.get("Cookie")?.split(/;\s*/).find((item) => item.startsWith(sessionCookie + "="))?.slice(sessionCookie.length + 1);
  const match = /^(\d{13}\.[a-f0-9-]{36})\.([a-f0-9]{64})$/.exec(value ?? "");
  if (!match || Number(match[1].split(".")[0]) <= Date.now()) return false;
  const [key, data] = await signed(env, match[1]);
  if (!await crypto.subtle.verify("HMAC", key, Uint8Array.from(match[2].match(/../g), (part) => parseInt(part, 16)), data)) {
    return null;
  }
  const revoked = await env.DB.prepare("SELECT digest FROM revoked_dashboard_sessions WHERE digest=?")
    .bind(await csrfFor("revocation:" + value)).first();
  return revoked ? null : value;
}

async function makeSession(env, ttl = 3600) {
  const value = (Date.now() + ttl * 1000) + "." + crypto.randomUUID();
  const [key, data] = await signed(env, value);
  const signature = [...new Uint8Array(await crypto.subtle.sign("HMAC", key, data))]
    .map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return value + "." + signature;
}

async function decode(request) {
  if (!request.body) throw new TypeError("Payload required");
  const reader = request.body.getReader(), decoder = new TextDecoder();
  let text = "", size = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return text + decoder.decode();
    size += value.length;
    if (size > 4096) {
      await reader.cancel();
      throw new TypeError("Payload exceeds limit");
    }
    text += decoder.decode(value, { stream: true });
  }
}

async function list(env, cursor) {
  const { results } = await env.DB.prepare(`SELECT seq,board,source_id,title,location FROM jobs
    WHERE seq>? AND active=1 AND instr(board,':')=0 ORDER BY seq LIMIT 50`).bind(cursor).all();
  const jobs = results.map((row) => ({ ...row, url: listingUrl(row.board, row.source_id) }));
  return { jobs, cursor: jobs.at(-1)?.seq ?? cursor };
}

async function publicListings(env, url) {
  const term = (url.searchParams.get("q") ?? "").trim().toLowerCase().slice(0, 64);
  const terms = term.split(/\s+/).filter(Boolean).slice(0, 6);
  const { results: recent } = await env.DB.prepare(`SELECT seq,board,source_id,title,location FROM jobs
    WHERE active=1 AND last_seen>? ORDER BY last_seen DESC,seq DESC LIMIT 100`).bind(Date.now() - 7 * 86_400_000).all();
  return recent.map((job) => ({
    ...job, url: listingUrl(job.board, job.source_id), score: terms.filter((word) => job.title.toLowerCase().includes(word)).length,
  })).sort((a, b) => b.score - a.score).slice(0, 20);
}

async function dashboard(env, url) {
  const { results: status } = await env.DB.prepare("SELECT name,status,checked,count,due FROM schedule WHERE name <> 'dashboard_login' ORDER BY name").all();
  const { results: pending } = await env.DB.prepare(`SELECT CASE WHEN tasks.cancelled THEN 'cancelled' ELSE tasks.state END AS state,
    tasks.id, tasks.capability, tasks.worker_reason AS reason, jobs.title FROM tasks
    JOIN jobs ON jobs.seq=tasks.job_seq WHERE expires>? ORDER BY created DESC LIMIT 20`).bind(Date.now()).all();
  const jobs = await publicListings(env, url);
  const heartbeat = status.find((item) => item.name === "worker");
  return json({ jobs, private_ranking: privateReadsEnabled(env),
    status: status.filter((item) => !["worker", "sync", "workspace_relay", "workspace_delivery"].includes(item.name)), tasks: pending,
    sync: status.find((item) => item.name === "sync") ?? null,
    worker_seen: heartbeat?.checked ?? null });
}

async function workerRequest(request, env, url) {
  const auth = request.headers.get("Authorization") ?? "";
  const presented = auth.slice(7);
  if (request.headers.has("Origin") || !auth.startsWith("Bearer ") || !secretPattern.test(presented)) {
    return json({ error: "Worker authorization required" }, 401);
  }
  const registered = await env.DB.prepare("SELECT digest,enrollment,revoked FROM worker_registration WHERE singleton=1").first();
  if (request.method === "POST" && url.pathname === "/worker/v1/register" && await equal(presented, env.CLOUD_WORKER_TOKEN)) {
    const body = JSON.parse(await decode(request));
    if (typeof body?.credential !== "string" || !secretPattern.test(body.credential)
        || body.credential === env.CLOUD_WORKER_TOKEN || body.credential === env.CLOUD_OWNER_TOKEN
        || body.credential === env.CLOUD_SESSION_KEY) return json({ error: "Invalid credential" }, 400);
    const enrollment = await csrfFor(env.CLOUD_WORKER_TOKEN);
    const row = await env.DB.prepare(`INSERT INTO worker_registration(singleton,digest,enrollment) VALUES(1,?,?)
      ON CONFLICT(singleton) DO UPDATE SET digest=excluded.digest,enrollment=excluded.enrollment,revoked=0
      WHERE worker_registration.enrollment<>excluded.enrollment
      RETURNING singleton`).bind(await csrfFor(body.credential), enrollment).first();
    if (!row && (!registered || registered.revoked || registered.enrollment !== enrollment ||
        registered.digest !== await csrfFor(body.credential))) return json({ error: "Enrollment already consumed" }, 409);
    return json({ registered: true });
  }
  if (!registered || registered.revoked || registered.enrollment !== await csrfFor(env.CLOUD_WORKER_TOKEN) ||
      !await equal(await csrfFor(presented), registered.digest)) {
    return json({ error: "Worker authorization required" }, 401);
  }
  const now = Date.now();
  const workerDigest = registered.digest;
  if (url.pathname.startsWith("/worker/v1/private-reads/")) {
    return privateReadWorker(request, env, url, workerDigest, json);
  }
  if (url.pathname.startsWith("/worker/v1/workspace/")) {
    return workerWorkspace(request, env, url, workerDigest, json);
  }
  if ((request.method === "GET" && url.pathname === "/worker/v1/jobs") ||
      (request.method === "POST" && ['/worker/v1/claim','/worker/v1/heartbeat'].includes(url.pathname))) {
    await env.DB.prepare(`INSERT INTO schedule(name,status,checked) SELECT 'worker','contact',?
      WHERE (SELECT CASE WHEN revoked=1 THEN '' ELSE digest END FROM worker_registration WHERE singleton=1) IS ?
      ON CONFLICT(name) DO UPDATE SET checked=excluded.checked WHERE schedule.checked<?`).bind(now, workerDigest, now - 60000).run();
  }
  if (request.method === "POST" && url.pathname === "/worker/v1/heartbeat") return json({ accepted: true });
  if (request.method === "GET" && url.pathname === "/worker/v2/changes") {
    const cursor = Number(url.searchParams.get("after") ?? "0");
    if (!Number.isSafeInteger(cursor) || cursor < 0) return json({ error: "Invalid cursor" }, 400);
    const latest = await env.DB.prepare("SELECT MAX(cursor) AS cursor FROM sync_changes").first();
    if (cursor > (latest.cursor ?? 0)) return json({ error: "Review cursor after cloud restore" }, 409);
    const { results } = await env.DB.prepare(`SELECT cursor,kind,payload FROM sync_changes
      WHERE cursor>? ORDER BY cursor LIMIT 40`).bind(cursor).all();
    return json({ changes: results.map((row) => ({ ...row, payload: JSON.parse(row.payload) })),
      cursor: results.at(-1)?.cursor ?? cursor });
  }
  if (request.method === "POST" && url.pathname === "/worker/v2/sync-status") {
    const { cursor, status } = JSON.parse(await decode(request)) ?? {};
    if (!Number.isSafeInteger(cursor) || cursor < 0 || !["ok", "backlog", "retrying"].includes(status))
      return json({ error: "Invalid synchronization status" }, 400);
    const row = await env.DB.prepare(`INSERT INTO schedule(name,status,checked,count)
      SELECT 'sync',?,?,CASE WHEN ?='retrying' THEN 0 ELSE ? END
      WHERE (SELECT CASE WHEN revoked=1 THEN '' ELSE digest END
      FROM worker_registration WHERE singleton=1) IS ?
      AND (?='retrying' OR ?<=COALESCE((SELECT MAX(cursor) FROM sync_changes),0))
      ON CONFLICT(name) DO UPDATE SET status=excluded.status,checked=excluded.checked,
        count=MAX(schedule.count,excluded.count) WHERE ? >= schedule.count
      RETURNING name`).bind(status, now, status, cursor, workerDigest, status, cursor, cursor).first();
    return row ? json({ accepted: true }) : json({ error: "Stale synchronization status" }, 409);
  }
  if (request.method === "GET" && url.pathname === "/worker/v1/jobs") {
    const cursor = Number(url.searchParams.get("after") ?? "0");
    if (!Number.isSafeInteger(cursor) || cursor < 0) return json({ error: "Invalid cursor" }, 400);
    return json(await list(env, cursor));
  }
  if (request.method === "POST" && url.pathname === "/worker/v1/claim") {
    const lease = crypto.randomUUID();
    const task = await env.DB.prepare(`UPDATE tasks SET state='leased',lease=?,lease_until=?
      WHERE id=(SELECT id FROM tasks WHERE expires>? AND EXISTS(SELECT 1 FROM jobs WHERE seq=job_seq AND active=1)
        AND (state='queued' OR (state='leased' AND lease_until<=?))
        ORDER BY CASE state WHEN 'queued' THEN 0 ELSE 1 END,created,id LIMIT 1)
        AND (SELECT CASE WHEN revoked=1 THEN '' ELSE digest END FROM worker_registration WHERE singleton=1) IS ?
        RETURNING id,job_seq,kind,capability,lease,lease_until`)
      .bind(lease, now + 5 * 60_000, now, now, workerDigest).first();
    if (!task) return json({ task: null });
    const listing = await env.DB.prepare("SELECT seq,board,source_id,title,location FROM jobs WHERE seq=?").bind(task.job_seq).first();
    return json({ task: { ...task, listing: { ...listing, url: listingUrl(listing.board, listing.source_id) } } });
  }
  if (request.method === "POST" && url.pathname === "/worker/v1/finish") {
    const body = JSON.parse(await decode(request));
    if (!body || !["id,lease,state", "id,lease,reason,state"].includes(Object.keys(body).sort().join(",")) ||
        ![body.id, body.lease].every((item) => typeof item === "string" && /^[a-f0-9-]{36}$/.test(item)) ||
        !(body.state === "deferred" ? pendingReasons.has(body.reason)
          : allowedKinds.has(body.state) && (body.reason === undefined ||
            (body.state === "released" && (terminalReasons.has(body.reason) || body.reason === "needs_review"))))) {
      return json({ error: "Invalid receipt" }, 400);
    }
    const deferred = body.state === "deferred";
    const row = await env.DB.prepare(`UPDATE tasks SET state=?,lease_until=CASE WHEN ? THEN lease_until ELSE 0 END,
      worker_reason=? WHERE id=? AND lease=? AND ((state='leased' AND lease_until>? AND expires>?)
        OR (state=? AND state<>'leased' AND worker_reason IS ?))
      AND (SELECT CASE WHEN revoked=1 THEN '' ELSE digest END FROM worker_registration WHERE singleton=1) IS ?
      AND (? IS NULL OR
        (capability IN ('browser','inference') AND (? <> 'needs_review' OR ?)) OR
        (capability='documents' AND NOT ? AND ? IN ('needs_review','unavailable')))
      RETURNING id`).bind(deferred ? "leased" : body.state, deferred ? 1 : 0, body.reason ?? null,
        body.id, body.lease, now, now, body.state, body.reason ?? null, workerDigest,
        body.reason ?? null, body.reason ?? null, deferred ? 1 : 0, deferred ? 1 : 0, body.reason ?? null).first();
    return row ? json({ accepted: true }) : json({ error: "Lease unavailable" }, 409);
  }
  return json({ error: "Not found" }, 404);
}

async function handle(request, env) {
  const url = new URL(request.url);
  if (!configured(env, url.origin)) return json({ error: "Cloud configuration unavailable" }, 503);
  if (url.pathname === "/health" && request.method === "GET") {
    try {
      await env.DB.batch([
        env.DB.prepare("SELECT quiet_runs FROM schedule LIMIT 1"),
        env.DB.prepare("SELECT worker_reason FROM tasks LIMIT 1"),
        env.DB.prepare("SELECT cursor FROM sync_changes LIMIT 1"),
        env.DB.prepare("SELECT digest FROM revoked_dashboard_sessions LIMIT 1"),
        env.DB.prepare("SELECT revoked FROM worker_registration LIMIT 1"),
      ]);
    } catch {
      return json({ status: "unavailable" }, 503);
    }
    return json({ status: "ready" });
  }
  if (url.pathname.startsWith("/worker/")) return workerRequest(request, env, url);
  if (request.method === "GET" && url.pathname === "/api/branding") {
    return json({ display_name: env.CLOUD_DISPLAY_NAME || "FRIDAY", description: "Cloud workspace" });
  }
  if (request.method === "GET" && url.pathname === "/api/health") return json({ status: "ok" });
  if (env.CLOUD_SIGN_IN === "public") {
    if (request.method === "GET" && url.pathname === "/api/session") return json({ mode: "public" });
    if (request.method === "GET" && url.pathname === "/api/public/listings") {
      const jobs = await publicListings(env, url);
      return json({ jobs: jobs.map(({ title, location, url: href, score }) => ({ title, location, url: href, score })) });
    }
    return json({ error: "This operation is unavailable in the public workspace." }, 403);
  }
  const google = env.CLOUD_SIGN_IN === "google";
  const keySignIn = !env.CLOUD_SIGN_IN || env.CLOUD_SIGN_IN === "key";
  const googleConfigured = google && googleReady(env);
  const password = passwordMode(env) && passwordRecord(env);
  if (request.method === "GET" && url.pathname === "/api/session/method") {
    return json({ method: password ? "password" : googleConfigured ? "google" : keySignIn ? "key" : "unavailable" });
  }
  if (googleConfigured && request.method === "GET") {
    if (url.pathname === "/api/session/google") {
      const start = await startGoogle(env);
      return new Response(null, { status: 303, headers: { ...headers, Location: start.location, "Set-Cookie": start.cookie } });
    }
    if (url.pathname === callbackPath) {
      const reply = new Headers({ ...headers, Location: "/?sign-in=failed", "Set-Cookie": clearGoogle() });
      try {
        if (await verifyGoogle(request, env, url)) {
          const value = await makeSession(env, googleSessionAge);
          reply.set("Location", "/");
          reply.append("Set-Cookie", cookie(value, googleSessionAge));
        }
      } catch {
        // Keep provider response data and callback parameters out of logs.
      }
      return new Response(null, { status: 303, headers: reply });
    }
  }
  const write = ["POST", "DELETE"].includes(request.method);
  const sameOrigin = request.headers.get("Origin") === url.origin && request.headers.get("Sec-Fetch-Site") !== "cross-site";
  if (write && !sameOrigin) return json({ error: "Request origin invalid" }, 403);
  if (url.pathname === "/api/session" && request.method === "POST") {
    if (!keySignIn && !password) return unauthorized();
    const body = JSON.parse(await decode(request));
    if (password) {
      const now = Date.now();
      const attempt = await env.DB.prepare(`INSERT INTO schedule(name,due,count) VALUES('dashboard_login',?,1)
        ON CONFLICT(name) DO UPDATE SET count=CASE WHEN due<=? THEN 1 ELSE count+1 END,
          due=CASE WHEN due<=? THEN excluded.due ELSE due END
        WHERE due<=? OR count<10 RETURNING count`).bind(now + 300000, now, now, now).first();
      if (!attempt) return json({ error: "Too many sign-in attempts. Try again in five minutes." }, 429);
      if (!await passwordMatches(env, body, password)) return unauthorized();
      const value = await makeSession(env, googleSessionAge);
      return json({ csrf: await csrfFor(value), workspace: workspaceEnabled(env) }, 201, { "Set-Cookie": cookie(value, googleSessionAge) });
    }
    if (typeof body?.code !== "string" || !await equal(body.code, env.CLOUD_OWNER_TOKEN)) return unauthorized();
    const value = await makeSession(env);
    return json({ csrf: await csrfFor(value) }, 201, { "Set-Cookie": cookie(value, 3600) });
  }
  if (!url.pathname.startsWith("/api/")) return json({ error: "Not found" }, 404);
  if (!keySignIn && !googleConfigured && !password) return unauthorized();
  const value = await session(request, env);
  if (!value) return unauthorized();
  if (write && request.headers.get("X-Friday-CSRF") !== await csrfFor(value)) return json({ error: "Invalid request proof" }, 403);
  if (url.pathname.startsWith("/api/cloud/workspace/")) {
    return ownerWorkspace(request, env, url, await csrfFor("revocation:" + value), Number(value.split(".")[0]), json);
  }
  if (url.pathname.startsWith("/api/cloud/private-reads/")) {
    return privateReadOwner(request, env, url, await csrfFor("revocation:" + value), Number(value.split(".")[0]), json);
  }
  if (url.pathname === "/api/session") {
    if (request.method === "GET") return json({ csrf: await csrfFor(value), workspace: workspaceEnabled(env) });
    if (request.method === "DELETE") {
      await env.DB.batch([
        env.DB.prepare(`DELETE FROM revoked_dashboard_sessions WHERE digest IN
          (SELECT digest FROM revoked_dashboard_sessions WHERE expires<=? LIMIT 100)`).bind(Date.now()),
        env.DB.prepare("INSERT OR IGNORE INTO revoked_dashboard_sessions VALUES (?,?)")
          .bind(await csrfFor("revocation:" + value), Number(value.split(".")[0])),
      ]);
      return new Response(null, { status: 204, headers: { ...headers, "Set-Cookie": cookie("", 0) } });
    }
  }
  if (request.method === "GET" && url.pathname === "/api/cloud") return dashboard(env, url);
  if (request.method === "GET" && url.pathname === "/api/cloud/worker-status") {
    const { results } = await env.DB.prepare("SELECT name,checked FROM schedule WHERE name IN ('worker','workspace_relay')").all();
    return json({ worker_seen: results.find((row) => row.name === "worker")?.checked ?? null,
      relay_seen: results.find((row) => row.name === "workspace_relay")?.checked ?? null });
  }
  if (request.method === "POST" && url.pathname === "/api/cloud/revoke-worker") {
    await env.DB.batch([
      env.DB.prepare(`INSERT INTO worker_registration(singleton,digest,enrollment,revoked) VALUES(1,'',?,1)
        ON CONFLICT(singleton) DO UPDATE SET revoked=1`).bind(await csrfFor(env.CLOUD_WORKER_TOKEN)),
      env.DB.prepare("DELETE FROM schedule WHERE name='worker'"),
      env.DB.prepare("DELETE FROM schedule WHERE name='sync'"),
      env.DB.prepare("DELETE FROM schedule WHERE name='workspace_relay'"),
      env.DB.prepare("DELETE FROM schedule WHERE name='workspace_delivery'"),
    ]);
    return json({ revoked: true });
  }
  if (request.method === "POST" && url.pathname === "/api/cloud/cancel") {
    const id = JSON.parse(await decode(request))?.id;
    if (typeof id !== "string" || !/^[a-f0-9-]{36}$/.test(id)) return json({ error: "Invalid task" }, 400);
    const row = await env.DB.prepare("UPDATE tasks SET state='expired',cancelled=1 WHERE id=? AND state='queued' RETURNING id").bind(id).first();
    return row ? json({ cancelled: true }) : json({ error: "Only queued tasks can be cancelled" }, 409);
  }
  if (request.method === "POST" && url.pathname === "/api/cloud/queue") {
    const payload = JSON.parse(await decode(request));
    const seq = payload?.job_seq;
    const capability = payload?.capability ?? "import";
    if (!["import","documents","browser","inference"].includes(capability)) return json({ error: "Invalid capability" }, 400);
    if (!Number.isSafeInteger(seq) || seq <= 0) return json({ error: "Invalid listing" }, 400);
    const now = Date.now();
    await env.DB.batch([
      env.DB.prepare(`DELETE FROM tasks WHERE id IN
        (SELECT id FROM tasks WHERE expires<=? ORDER BY created LIMIT 100)`).bind(now - 86_400_000),
      env.DB.prepare("UPDATE tasks SET state='expired' WHERE expires<=? AND state IN ('queued','leased')").bind(now),
      env.DB.prepare(`INSERT OR IGNORE INTO tasks(id,job_seq,kind,created,expires,state,capability)
        SELECT ?,seq,'review_listing',?,?,'queued',? FROM jobs WHERE seq=? AND active=1 AND
        (SELECT COUNT(*) FROM tasks WHERE state IN ('queued','leased'))<100`)
        .bind(crypto.randomUUID(), now, now + 7 * 86_400_000, capability, seq),
    ]);
    const active = await env.DB.prepare("SELECT id FROM tasks WHERE job_seq=? AND state IN ('queued','leased') AND capability=?").bind(seq, capability).first();
    return active ? json({ queued: true }, 202)
      : json({ error: "Listing unavailable or queue full" }, 409);
  }
  return json({ error: "Not found" }, 404);
}

export default {
  async fetch(request, env) {
    try { return await handle(request, env); }
    catch (error) {
      return error instanceof SyntaxError || error instanceof TypeError
        ? json({ error: "Invalid request" }, 400)
        : json({ error: "Cloud service temporarily unavailable" }, 503);
    }
  },
  scheduled(_event, env, ctx) {
    if (configured(env, env.CLOUD_ORIGIN ?? "")) {
      ctx.waitUntil(runSchedule(env));
      if (privateReadsEnabled(env)) {
        ctx.waitUntil(cleanupWorkspace(env, Date.now()));
      }
    }
  },
};
