import assert from "node:assert/strict";
import { createHmac, pbkdf2Sync } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { backup, DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import worker from "./worker.mjs";

const schema = readFileSync(new URL("./migrations/0001_foundation.sql", import.meta.url), "utf8");
const origin = "https://friday.owner-test.workers.dev";

function setup(db = new DatabaseSync(":memory:"), migrate = true) {
  if (migrate) {
    db.exec(schema);
    db.exec(readFileSync(new URL("./migrations/0002_local_worker.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0003_background_sync.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0004_worker_outcome.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0005_session_revocation.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0006_private_reads.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0007_workspace_relay.sql", import.meta.url), "utf8"));
    db.exec(readFileSync(new URL("./migrations/0008_private_relay_telemetry.sql", import.meta.url), "utf8"));
  }
  const binding = {
    prepare(sql) {
      const statement = db.prepare(sql);
      const bind = (...args) => ({
        run: () => statement.run(...args),
        all: () => ({ results: statement.all(...args) }),
        first: () => statement.get(...args) ?? null,
        bind,
      });
      return bind();
    },
    async batch(statements) {
      db.exec("BEGIN");
      try { const results = statements.map((item) => item.run()); db.exec("COMMIT"); return results; }
      catch (error) { db.exec("ROLLBACK"); throw error; }
    },
  };
  return { db, env: { CLOUD_ORIGIN: origin, CLOUD_OWNER_TOKEN: "a".repeat(43),
    CLOUD_SESSION_KEY: "b".repeat(43), CLOUD_WORKER_TOKEN: "c".repeat(43), DB: binding } };
}

function send(env, path, options = {}) {
  return worker.fetch(new Request(origin + path, options), env);
}

test("private ranking is durable, owner scoped, encrypted and lease fenced", async () => {
  const { env, db } = setup();
  const salt = Buffer.alloc(16, 4);
  const key = createHmac("sha256", env.CLOUD_SESSION_KEY).update("friday-password:synthetic-ranking").digest();
  env.CLOUD_SIGN_IN = "password";
  env.CLOUD_PASSWORD_RECORD = "owner:" + salt.toString("hex") + ":" + pbkdf2Sync(key, salt, 100000, 32, "sha256").toString("hex");
  env.CLOUD_PRIVATE_READ_KEY = "ab".repeat(32);
  async function login() {
    const r = await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
      body: JSON.stringify({ username: "owner", password: "synthetic-ranking" }) });
    return { Cookie: r.headers.get("Set-Cookie").split(";")[0], "X-Friday-CSRF": (await r.json()).csrf, Origin: origin };
  }
  const path = "/api/cloud/private-reads/";
  const owner = await login();
  assert.equal((await send(env, path + "ranking", { method: "POST", headers: owner })).status, 202);
  const queued = await send(env, path + "ranking", { method: "POST", headers: owner });
  const id = (await queued.json()).id;
  assert.equal((await send(env, path + id, { headers: owner })).status, 202);
  assert.equal((await send(env, path + id, { headers: await login() })).status, 404);
  assert.equal((await send(env, "/worker/v1/private-reads/claim", { method: "POST" })).status, 401);
  const headers = await enroll(env);
  const claim = async () => (await (await send(env, "/worker/v1/private-reads/claim", { method: "POST", headers })).json()).task;
  const first = await claim();
  const second = await claim();
  const task = first.id === id ? first : second;
  assert.equal(task.operation, "personal_ranking");
  db.prepare("UPDATE private_reads SET lease_until=0 WHERE id=?").run(id);
  const recovered = await claim();
  assert.equal(recovered.id, id);
  assert.notEqual(recovered.lease, task.lease);
  const result = { items: [{ title: "Synthetic private match", company: null, eligibility: "unknown", score: 72 }] };
  const finish = (lease) => send(env, "/worker/v1/private-reads/finish", { method: "POST", headers,
    body: JSON.stringify({ id, lease, status: 200, result }) });
  assert.equal((await finish("0".repeat(36))).status, 409);
  assert.equal((await finish(task.lease)).status, 409);
  assert.equal((await finish(recovered.lease)).status, 200);
  assert.equal((await finish(recovered.lease)).status, 409);
  const stored = db.prepare("SELECT request,response FROM private_reads WHERE id=?").get(id);
  assert.ok(!stored.request.includes("personal_ranking") && !stored.response.includes("Synthetic private match"));
  assert.deepEqual(await (await send(env, path + id, { headers: owner })).json(), result);
  assert.equal((await send(env, "/api/session", { method: "DELETE", headers: owner })).status, 204);
  assert.equal((await send(env, path + id, { headers: owner })).status, 401);
});

test("password mode accepts only the owner password and revokes a persistent session", async () => {
  const { env } = setup();
  const passphrase = "aaaaa";
  const salt = Buffer.alloc(16, 9);
  const digest = pbkdf2Sync(createHmac("sha256", env.CLOUD_SESSION_KEY).update("friday-password:" + passphrase).digest(),
    salt, 100000, 32, "sha256").toString("hex");
  env.CLOUD_SIGN_IN = "password";
  env.CLOUD_PASSWORD_RECORD = "owner:" + salt.toString("hex") + ":" + digest;
  const login = (password) => send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ username: "owner", password }) });
  assert.equal((await login("aaaa")).status, 401);
  const response = await login(passphrase);
  assert.equal(response.status, 201);
  assert.match(response.headers.get("Set-Cookie"), /Max-Age=2592000.*Secure; HttpOnly; SameSite=Strict/);
  const headers = { Cookie: response.headers.get("Set-Cookie").split(";")[0] };
  const dashboard = await send(env, "/api/cloud", { headers });
  assert.equal(dashboard.status, 200);
  assert.equal((await dashboard.json()).status.some((entry) => entry.name === "dashboard_login"), false);
  const { csrf } = await response.json();
  assert.equal((await send(env, "/api/session", { method: "DELETE", headers: { ...headers, Origin: origin, "X-Friday-CSRF": csrf } })).status, 204);
  assert.equal((await send(env, "/api/cloud", { headers })).status, 401);
  for (let attempt = 0; attempt < 8; attempt++) assert.equal((await login("wrong")).status, 401);
  assert.equal((await login(passphrase)).status, 429);
});

test("workspace relay scopes destinations and never reclaims an uncertain write", async () => {
  const { env, db } = setup();
  const salt = Buffer.alloc(16, 3);
  const passphrase = "synthetic workspace relay";
  const password = pbkdf2Sync(createHmac("sha256", env.CLOUD_SESSION_KEY).update("friday-password:" + passphrase).digest(),
    salt, 100000, 32, "sha256").toString("hex");
  Object.assign(env, { CLOUD_SIGN_IN: "password", CLOUD_WORKSPACE_RELAY: "1",
    CLOUD_PRIVATE_READ_KEY: "ee".repeat(32), CLOUD_PASSWORD_RECORD: "owner:" + salt.toString("hex") + ":" + password });
  const login = await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ username: "owner", password: passphrase }) });
  const signed = await login.json();
  assert.equal(signed.workspace, true);
  const owner = { Origin: origin, Cookie: login.headers.get("Set-Cookie").split(";")[0], "X-Friday-CSRF": signed.csrf };
  const id = crypto.randomUUID();
  const endpoint = "/api/cloud/workspace/" + id;
  const submit = (path, method = "POST") => send(env, endpoint, { method: "POST", headers: owner,
    body: JSON.stringify({ path, method, type: "", data: "" }) });
  assert.equal((await submit("/api/workflows/local-worker/browser/x/y")).status, 403);
  assert.equal((await submit("/api/jobs/../profile/sensitive")).status, 403);
  assert.equal((await submit("/api/conversations")).status, 202);
  assert.equal((await submit("/api/conversations")).status, 202);
  assert.equal((await send(env, endpoint, { headers: owner })).status, 202);
  const workerHeaders = await enroll(env);
  const claim = async () => (await (await send(env, "/worker/v1/workspace/claim", { method: "POST", headers: workerHeaders })).json()).task;
  const task = await claim();
  assert.equal(task.command.path, "/api/conversations");
  const health = await send(env, "/api/cloud/worker-status", { headers: owner });
  assert.ok((await health.json()).relay_seen > 0);
  assert.equal((await send(env, endpoint, { method: "DELETE", headers: owner })).status, 409);
  db.prepare("UPDATE private_reads SET lease_until=0 WHERE id=?").run(id);
  assert.equal(await claim(), null);
  assert.equal((await send(env, endpoint, { headers: owner })).status, 409);
  const readId = crypto.randomUUID();
  const readPath = "/api/cloud/workspace/" + readId;
  assert.equal((await send(env, readPath, { method: "POST", headers: owner, body: JSON.stringify({
    path: "/api/tailoring/drafts/example/comparison-pdf?version=1", method: "GET", type: "", data: "",
  }) })).status, 202);
  const preview = await claim();
  assert.equal(preview.id, readId);
  assert.equal((await send(env, "/worker/v1/workspace/finish", { method: "POST", headers: workerHeaders,
    body: JSON.stringify({ id: readId, lease: preview.lease, status: 200, type: "application/pdf", data: "JVBERi0=" }),
  })).status, 200);
  const result = await (await send(env, readPath, { headers: owner })).json();
  assert.deepEqual(result, { status: 200, result: { type: "application/pdf", data: "JVBERi0=" } });
  assert.ok(db.prepare("SELECT checked FROM schedule WHERE name='workspace_delivery'").get().checked > 0);
  db.exec("UPDATE schedule SET checked=checked+1 WHERE name IN ('workspace_relay','workspace_delivery')");
  assert.equal(db.prepare("SELECT count(*) AS total FROM sync_changes WHERE record IN ('workspace_relay','workspace_delivery')").get().total, 0);
  assert.equal((await send(env, readPath, { method: "DELETE", headers: owner })).status, 200);
  assert.equal((await send(env, readPath, { headers: owner })).status, 404);
});

test("public development mode exposes only public job fields and keeps worker authentication", async () => {
  const { db, env } = setup();
  const owner = await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) });
  const oldCookie = owner.headers.get("Set-Cookie").split(";")[0];
  const { csrf } = await owner.json();
  env.CLOUD_SIGN_IN = "public";
  db.prepare("INSERT INTO jobs(board, source_id, title, location, first_seen, last_seen) VALUES(?,?,?,?,?,?)")
    .run("example", "42", "Synthetic Analyst", "Remote", Date.now(), Date.now());
  const ready = await send(env, "/api/session");
  assert.deepEqual(await ready.json(), { mode: "public" });
  assert.equal(ready.headers.has("Set-Cookie"), false);
  const feed = await send(env, "/api/public/listings?q=analyst");
  assert.deepEqual(await feed.json(), { jobs: [{ title: "Synthetic Analyst", location: "Remote",
    url: "https://job-boards.greenhouse.io/example/jobs/42", score: 1 }] });
  for (const path of ["/api/cloud", "/api/profile", "/api/session/google", "/api/session/google/callback"]) {
    assert.equal((await send(env, path, { headers: { Cookie: oldCookie } })).status, 403);
  }
  for (const path of ["/api/cloud/queue", "/api/cloud/cancel", "/api/cloud/revoke-worker", "/api/session"]) {
    const r = await send(env, path, { method: "POST", headers: { Origin: origin, Cookie: oldCookie, "X-Friday-CSRF": csrf },
      body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) });
    assert.equal(r.status, 403);
  }
  assert.equal((await send(env, "/worker/v1/heartbeat", { method: "POST" })).status, 401);
  delete env.CLOUD_SIGN_IN;
  assert.equal((await send(env, "/api/public/listings")).status, 401);
  assert.equal((await send(env, "/api/cloud", { headers: { Cookie: oldCookie } })).status, 200);
});

test("Google sign-in binds the callback to the browser and persists only an authorized owner session", async (t) => {
  const { env } = setup();
  Object.assign(env, { CLOUD_SIGN_IN: "google", CLOUD_GOOGLE_CLIENT_ID: "test.apps.googleusercontent.com",
    CLOUD_GOOGLE_CLIENT_SECRET: "synthetic", CLOUD_GOOGLE_OWNER_SUB: "123456789" });
  let subject = "999999999";
  let calls = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls++;
    assert.equal(options.redirect, "error");
    if (url === "https://oauth2.googleapis.com/token") {
      assert.equal(options.body.get("redirect_uri"), origin + "/api/session/google/callback");
      assert.match(options.body.get("code_verifier"), /^[a-f0-9]{64}$/);
      return Response.json({ access_token: "synthetic-token" });
    }
    assert.equal(url, "https://openidconnect.googleapis.com/v1/userinfo");
    return Response.json({ sub: subject, email_verified: true });
  });
  const start = await send(env, "/api/session/google");
  const redirect = new URL(start.headers.get("Location"));
  assert.equal(redirect.searchParams.get("code_challenge_method"), "S256");
  const flow = start.headers.get("Set-Cookie").split(";")[0];
  const callback = (state) => send(env, "/api/session/google/callback?code=synthetic&state=" + state, { headers: { Cookie: flow } });
  assert.equal((await callback("mismatch")).headers.get("Location"), "/?sign-in=failed");
  assert.equal(calls, 0);
  assert.equal((await callback(redirect.searchParams.get("state"))).headers.get("Location"), "/?sign-in=failed");
  subject = env.CLOUD_GOOGLE_OWNER_SUB;
  const signedIn = await callback(redirect.searchParams.get("state"));
  assert.equal(signedIn.headers.get("Location"), "/");
  const cookie = signedIn.headers.getSetCookie().find((entry) => entry.startsWith("__Host-friday_cloud="));
  assert.match(cookie, /Max-Age=2592000; Path=\/; Secure; HttpOnly; SameSite=Strict/);
  assert.equal((await send(env, "/api/session", { headers: { Cookie: cookie.split(";")[0] } })).status, 200);
  assert.equal((await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) })).status, 401);
  env.CLOUD_GOOGLE_OWNER_SUB = "555555555";
  assert.equal((await send(env, "/api/session", { headers: { Cookie: cookie.split(";")[0] } })).status, 401);
  delete env.CLOUD_GOOGLE_CLIENT_SECRET;
  assert.equal((await (await send(env, "/api/session/method")).json()).method, "unavailable");
  assert.equal((await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) })).status, 401);
});

test("discovery rotates five boards and keeps listings when a paged snapshot overlaps", async (t) => {
  const { db, env } = setup();
  Object.assign(env, { CLOUD_SCHEDULER: "on", LEVER_BOARDS: "one,two,three,four,five,one,../invalid" });
  const calls = [];
  let overlap = false;
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async (target) => {
    const url = new URL(target);
    const board = url.pathname.split("/").at(-1);
    const offset = Number(url.searchParams.get("skip") ?? 0);
    const limit = Number(url.searchParams.get("limit"));
    calls.push([board, offset]);
    const indices = overlap
      ? (offset === 0 ? Array.from({ length: 20 }, (_, index) => index) : [19])
      : Array.from({ length: Math.min(limit, 91 - offset) }, (_, index) => offset + index);
    return Response.json(indices.map((id) => ({ id: `12345678-1234-1234-1234-${String(id).padStart(12, "0")}`,
      text: "Synthetic posting", categories: { location: "Remote" } })));
  };
  const run = async () => {
    let pending;
    worker.scheduled({}, env, { waitUntil(promise) { pending = promise; } });
    await pending;
  };
  try {
    const start = performance.now();
    await run();
    assert.deepEqual(new Set(calls.map(([board]) => board)), new Set(["one", "two", "three"]));
    await run();
    t.diagnostic(`Five paged boards, 455 rows, 25 requests: ${(performance.now() - start).toFixed(1)} ms in local SQLite`);
    assert.equal(calls.length, 25);
    assert.equal(db.prepare("SELECT count(*) AS count FROM jobs WHERE active=1").get().count, 455);
    assert.equal(db.prepare("SELECT count(*) AS count FROM schedule WHERE name LIKE 'discovery:lever:%' AND status='ok'").get().count, 5);
    overlap = true;
    db.exec("UPDATE schedule SET due=0 WHERE name='discovery:lever:one'");
    await run();
    assert.equal(db.prepare("SELECT status FROM schedule WHERE name='discovery:lever:one'").get().status, "partial");
    assert.equal(db.prepare("SELECT count(*) AS count FROM jobs WHERE active=1").get().count, 455);
    db.prepare("UPDATE schedule SET status='upstream_limited',due=? WHERE name='discovery:lever:one'").run(Date.now() + 60_000);
    db.exec("UPDATE schedule SET due=0 WHERE name='discovery:lever:two'");
    const before = calls.length;
    await run();
    assert.equal(calls.length, before);
  } finally {
    globalThis.fetch = oldFetch;
    db.close();
  }
});

test("deployment readiness rejects partial schema and hosted loopback settings", async () => {
  const { db, env } = setup();
  assert.equal((await send(env, "/health")).status, 200);
  assert.equal((await send({ ...env, CLOUD_LOCAL: "1" }, "/health")).status, 503);
  const local = "http://127.0.0.1:8787";
  assert.equal((await worker.fetch(new Request(local + "/health"), {
    ...env, CLOUD_ORIGIN: local, CLOUD_LOCAL: "1",
  })).status, 200);
  db.exec("DROP TABLE revoked_dashboard_sessions");
  const response = await send(env, "/health");
  assert.equal(response.status, 503);
  assert.equal(response.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await response.json(), { status: "unavailable" });
  db.close();
});

async function signIn(env) {
  const response = await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) });
  assert.equal(response.status, 201);
  const cookie = response.headers.get("Set-Cookie");
  assert.match(cookie, /Secure; HttpOnly; SameSite=Strict/);
  return { Cookie: cookie.split(";")[0], "X-Friday-CSRF": (await response.json()).csrf };
}

async function enroll(env) {
  const enrollment = { Authorization: "Bearer " + env.CLOUD_WORKER_TOKEN };
  const path = "/worker/v1/heartbeat";
  assert.equal((await send(env, path, { method: "POST", headers: enrollment })).status, 401);
  const credential = "d".repeat(43);
  assert.equal((await send(env, "/worker/v1/register", {
    method: "POST", headers: enrollment, body: JSON.stringify({ credential }),
  })).status, 200);
  return { Authorization: "Bearer " + credential };
}

test("owner sign-out revokes that session without revoking other sessions", async () => {
  const { env } = setup();
  const first = await signIn(env);
  const second = await signIn(env);
  assert.equal((await send(env, "/api/session", { method: "DELETE",
    headers: { ...first, Origin: origin, "X-Friday-CSRF": "wrong" } })).status, 403);
  assert.equal((await send(env, "/api/session", { method: "DELETE",
    headers: { ...first, Origin: origin } })).status, 204);
  assert.equal((await send(env, "/api/cloud", { headers: first })).status, 401);
  assert.equal((await send(env, "/api/cloud", { headers: second })).status, 200);
});

test("worker authentication rejects malformed requests before touching D1", async () => {
  const { env } = setup();
  env.DB = { prepare() { throw new Error("Unexpected database access"); } };
  const path = "/worker/v1/claim";
  assert.equal((await send(env, path, { method: "POST" })).status, 401);
  assert.equal((await send(env, path, { method: "POST", headers: { Authorization: "Bearer malformed" } })).status, 401);
  assert.equal((await send(env, path, { method: "POST",
    headers: { Authorization: "Bearer " + env.CLOUD_WORKER_TOKEN, Origin: origin } })).status, 401);
});

test("independent scheduled discovery and recruitment persist bounded results and back off", async (t) => {
  const { db, env } = setup();
  Object.assign(env, { CLOUD_SCHEDULER: "on", GREENHOUSE_BOARD: "synthetic",
    GMAIL_CLIENT_ID: "synthetic", GMAIL_CLIENT_SECRET: "synthetic", GMAIL_REFRESH_TOKEN: "synthetic" });
  const calls = [];
  let quota = false;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push(url);
    assert.equal(options.redirect, "error");
    if (url.startsWith("https://boards-api.greenhouse.io/")) {
      return quota ? new Response(null, { status: 429, headers: { "Retry-After": "172800" } }) : Response.json({ jobs: [
        { id: 1, title: "<script>synthetic</script>", location: { name: "Remote" }, absolute_url: "https://untrusted.test/" },
        { id: 2, title: "Synthetic Analyst" },
      ], meta: { total: 2 } });
    }
    if (url === "https://oauth2.googleapis.com/token") return Response.json({ access_token: "synthetic" });
    assert.match(url, /^https:\/\/gmail.googleapis.com\/gmail\/v1\/users\/me\/messages\?/);
    return Response.json({ messages: [{ id: "do-not-persist" }] });
  });
  const run = async () => {
    const waiting = [];
    worker.scheduled({}, env, { waitUntil: (promise) => waiting.push(promise) });
    await Promise.all(waiting);
  };
  await Promise.all([run(), run()]);
  assert.equal(calls.length, 3);
  assert.equal(db.prepare("SELECT count(*) AS n FROM jobs").get().n, 2);
  assert.equal(db.prepare("SELECT count FROM schedule WHERE name='recruitment'").get().count, 1);
  quota = true;
  db.exec("UPDATE schedule SET due=0");
  await run();
  assert.equal(db.prepare("SELECT status FROM schedule WHERE name='discovery'").get().status, "upstream_limited");
  assert.equal(db.prepare("SELECT due-checked AS delay FROM schedule WHERE name='discovery'").get().delay, 172800000);
  assert.equal(db.prepare("SELECT status FROM schedule WHERE name='recruitment'").get().status, "ok");
  await run();
  assert.equal(calls.length, 6);
  const dashboard = await send(env, "/api/cloud?q=analyst", { headers: await signIn(env) });
  const body = await dashboard.json();
  assert.equal(body.jobs[0].title, "Synthetic Analyst");
  assert.equal(body.jobs[1].title, "<script>synthetic</script>");
  assert.doesNotMatch(JSON.stringify(body), /do-not-persist|untrusted\.test/);
});

test("provider snapshots sync updates and retire only after a complete feed", async (t) => {
  const { db, env } = setup();
  Object.assign(env, { CLOUD_SCHEDULER: "on", LEVER_BOARD: "sample", LEVER_REGION: "eu", ASHBY_BOARD: "sample" });
  const id = "12345678-abcd-4321-9876-abcdefabcdef";
  let revised = false;
  let retire = false;
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    calls.push(url);
    if (url.startsWith("https://api.eu.lever.co/")) {
      return Response.json(retire ? [] : [{ id, text: revised ? "Revised" : "Lever role" }]);
    }
    assert.equal(url, "https://api.ashbyhq.com/posting-api/job-board/sample");
    return Response.json({
      apiVersion: retire ? "1" : "unknown",
      jobs: revised ? [] : [{ isListed: true, title: "Ashby role", jobUrl: `https://jobs.ashbyhq.com/sample/${id}` }],
    });
  });
  const run = () => new Promise((resolve, reject) => {
    worker.scheduled({}, env, { waitUntil: (pending) => pending.then(resolve, reject) });
  });
  await run();
  assert.equal(calls.length, 2);
  const owner = await signIn(env);
  assert.equal((await send(env, "/worker/v2/changes", { headers: owner })).status, 401);
  const headers = await enroll(env);
  const read = async (cursor) => (await send(env, "/worker/v2/changes?after=" + cursor, { headers })).json();
  const first = await read(0);
  assert.equal((await send(env, "/worker/v2/changes?after=9000", { headers })).status, 409);
  assert.equal(first.changes.filter((item) => item.kind === "job").length, 2);
  assert.equal(first.changes.filter((item) => item.kind === "notification").length, 3);
  const job = first.changes.find((item) => item.payload.board === "lever-eu:sample").payload;
  assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: { ...owner, Origin: origin },
    body: JSON.stringify({ job_seq: job.seq }) })).status, 202);
  revised = true;
  db.exec("UPDATE schedule SET due=0");
  await run();
  const second = await read(first.cursor);
  assert.equal(second.changes.find((item) => item.kind === "job").payload.title, "Revised");
  assert.equal(second.changes.find((item) => item.kind === "task").payload.state, "queued");
  assert.equal(db.prepare("SELECT active FROM jobs WHERE board='ashby:sample'").get().active, 1);
  retire = true;
  db.exec("UPDATE schedule SET due=0");
  await run();
  const third = await read(second.cursor);
  assert.equal(third.changes.filter((item) => item.kind === "job" && item.payload.active === 0).length, 2);
  assert.equal(third.changes.find((item) => item.kind === "task").payload.state, "expired");
  assert.equal((await send(env, "/worker/v2/sync-status", { method: "POST", headers,
    body: JSON.stringify({ cursor: third.cursor, status: "ok" }) })).status, 200);
  assert.equal((await send(env, "/worker/v2/sync-status", { method: "POST", headers,
    body: JSON.stringify({ cursor: first.cursor, status: "retrying" }) })).status, 409);
  const dashboard = await (await send(env, "/api/cloud", { headers: owner })).json();
  assert.deepEqual(dashboard.jobs, []);
  assert.equal(dashboard.sync.status, "ok");
});

test("owner and worker scopes are separate, queue leases fence replays and expiry", async () => {
  const { db, env } = setup();
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','42','Analyst','Remote',0,0,1)");
  assert.equal((await send(env, "/health")).status, 200);
  assert.equal((await send({ ...env, CLOUD_SESSION_KEY: "" }, "/health")).status, 503);
  assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: { Origin: origin } })).status, 401);
  assert.equal((await send(env, "/api/session", { method: "POST", headers: { Origin: "https://outside.test" },
    body: "token=" + env.CLOUD_OWNER_TOKEN })).status, 403);
  const owner = await signIn(env);
  assert.equal((await send(env, "/api/cloud/queue", { method: "POST",
    headers: { Cookie: owner.Cookie, Origin: origin }, body: '{"job_seq":1}' })).status, 403);
  assert.equal((await send(env, "/api/profile", { headers: owner })).status, 404);
  assert.equal((await send(env, "/api/cloud", { headers: owner })).headers.get("Cache-Control"), "no-store");
  assert.equal((await send(env, "/worker/v1/jobs", { headers: owner })).status, 401);
  const headers = await enroll(env);
  const catalogue = await (await send(env, "/worker/v1/jobs?after=0", { headers })).json();
  assert.equal(catalogue.cursor, 1);
  assert.equal(catalogue.jobs[0].url, "https://job-boards.greenhouse.io/synthetic/jobs/42");
  assert.equal((await send(env, "/worker/v1/jobs", { headers: { ...headers, Origin: origin } })).status, 401);
  for (let times = 0; times < 2; times++) {
    assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: { ...owner, Origin: origin }, body: JSON.stringify({ job_seq: 1 }) })).status, 202);
  }
  const claim = async () => (await (await send(env, "/worker/v1/claim", { method: "POST", headers })).json()).task;
  const task = await claim();
  assert.equal(await claim(), null);
  db.exec("UPDATE tasks SET lease_until=0");
  const next = await claim();
  assert.equal(next.id, task.id);
  assert.notEqual(next.lease, task.lease);
  const finish = (item) => send(env, "/worker/v1/finish", { method: "POST", headers,
    body: JSON.stringify({ id: item.id, lease: item.lease, state: "completed" }) });
  assert.equal((await finish(task)).status, 409);
  assert.equal((await finish(next)).status, 200);
  assert.equal((await finish(next)).status, 200);
  assert.equal(await claim(), null);
});

test("registration is replay-safe and rotation and revocation fence worker access", async () => {
  const { env, db } = setup();
  const base = { Authorization: "Bearer " + env.CLOUD_WORKER_TOKEN };
  const key = "d".repeat(43);
  const register = (environment, headers, credential) => send(environment, "/worker/v1/register", {
    method: "POST", headers, body: JSON.stringify({ credential }),
  });
  assert.equal((await register(env, base, key)).status, 200);
  assert.equal((await register(env, base, key)).status, 200);
  assert.equal((await register(env, base, "e".repeat(43))).status, 409);
  const heart = (environment, value) => send(environment, "/worker/v1/heartbeat", {
    method: "POST", headers: { Authorization: "Bearer " + value },
  });
  assert.equal((await heart(env, env.CLOUD_WORKER_TOKEN)).status, 401);
  assert.equal((await heart(env, key)).status, 200);
  assert.equal((await heart({ ...env, CLOUD_WORKER_TOKEN: "f".repeat(43) }, key)).status, 401);
  assert.ok(db.prepare("SELECT checked FROM schedule WHERE name='worker'").get().checked);
  const owner = { ...await signIn(env), Origin: origin };
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','42','Analyst','Remote',0,0,1)");
  assert.equal((await send(env, "/api/cloud/queue", {
    method: "POST", headers: owner, body: '{"job_seq":1,"capability":"shell"}',
  })).status, 400);
  assert.equal((await send(env, "/api/cloud/queue", {
    method: "POST", headers: owner, body: '{"job_seq":1,"capability":"documents"}',
  })).status, 202);
  const id = db.prepare("SELECT id FROM tasks").get().id;
  assert.equal((await send(env, "/api/cloud/cancel", {
    method: "POST", headers: owner, body: JSON.stringify({ id }),
  })).status, 200);
  assert.equal(db.prepare("SELECT cancelled FROM tasks").get().cancelled, 1);
  assert.equal((await send(env, "/api/cloud/revoke-worker", {method:"POST",headers:owner})).status, 200);
  assert.equal((await heart(env,key)).status, 401);
  assert.equal((await register(env, base, key)).status, 409);
  const rotated = { ...env, CLOUD_WORKER_TOKEN: "f".repeat(43) };
  assert.equal((await register(rotated, {Authorization:"Bearer "+"f".repeat(43)}, "g".repeat(43))).status, 200);
  assert.equal((await heart(rotated,key)).status, 401);
  assert.equal((await heart(rotated,"g".repeat(43))).status, 200);
});

test("deferred worker outcomes are redacted and do not block other queued jobs", async () => {
  const { env, db } = setup();
  const owner = { ...await signIn(env), Origin: origin };
  const headers = await enroll(env);
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','41','First','Remote',0,0,1),(2,'synthetic','42','Second','Remote',0,0,1)");
  for (const job_seq of [1, 2]) {
    assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: owner,
      body: JSON.stringify({ job_seq, capability: "browser" }) })).status, 202);
  }
  const claim = async () => (await (await send(env, "/worker/v1/claim", { method: "POST", headers })).json()).task;
  const finish = (task, state, reason) => send(env, "/worker/v1/finish", { method: "POST", headers,
    body: JSON.stringify({ id: task.id, lease: task.lease, state, reason }) });
  const first = await claim();
  assert.equal((await finish(first, "deferred", "private-value")).status, 400);
  assert.equal((await finish(first, "deferred", "needs_review")).status, 200);
  db.prepare("UPDATE tasks SET lease_until=0 WHERE id=?").run(first.id);
  const second = await claim();
  assert.notEqual(second.id, first.id);
  assert.equal((await finish(second, "completed")).status, 200);
  const retry = await claim();
  assert.equal(retry.id, first.id);
  assert.equal((await finish(first, "released", "captcha")).status, 409);
  assert.equal((await finish(retry, "released", "captcha")).status, 200);
  assert.equal((await finish(retry, "released", "captcha")).status, 200);
  assert.equal((await finish(retry, "released", "failed")).status, 409);
  const dashboard = await (await send(env, "/api/cloud", { headers: owner })).json();
  assert.equal(dashboard.tasks.find((task) => task.id === retry.id).reason, "captcha");
  assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: owner,
    body: JSON.stringify({ job_seq: 1, capability: "documents" }) })).status, 202);
  const documents = await claim();
  assert.equal((await finish(documents, "deferred", "needs_review")).status, 409);
  assert.equal((await finish(documents, "released", "needs_review")).status, 200);
});

test("backup and rollback preserve public queue state but rotated secrets fence restored credentials", async () => {
  const db = new DatabaseSync(":memory:");
  db.exec(schema);
  db.exec(readFileSync(new URL("./migrations/0002_local_worker.sql", import.meta.url), "utf8"));
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','42','Analyst','Remote',0,0)");
  db.exec(readFileSync(new URL("./migrations/0003_background_sync.sql", import.meta.url), "utf8"));
  db.exec(readFileSync(new URL("./migrations/0004_worker_outcome.sql", import.meta.url), "utf8"));
  db.exec(readFileSync(new URL("./migrations/0005_session_revocation.sql", import.meta.url), "utf8"));
  const { env } = setup(db, false);
  const owner = { ...await signIn(env), Origin: origin };
  const workerHeaders = await enroll(env);
  const migrated = await send(env, "/worker/v2/changes", { headers: workerHeaders });
  assert.equal((await migrated.json()).changes[0].payload.title, "Analyst");
  assert.equal((await send(env, "/api/cloud/queue", { method: "POST", headers: owner,
    body: '{"job_seq":1}' })).status, 202);
  const directory = mkdtempSync(join(tmpdir(), "friday-d1-restore-"));
  const file = join(directory, "backup.sqlite");
  let copied;
  try {
    await backup(db, file);
    const crash = { ...env, DB: { prepare() { throw new Error("D1 quota exhausted"); } } };
    assert.equal((await send(crash, "/api/cloud", { headers: owner })).status, 503);
    assert.equal((await send(env, "/api/cloud/revoke-worker", { method: "POST", headers: owner })).status, 200);
    copied = new DatabaseSync(file);
    assert.equal(copied.prepare("PRAGMA integrity_check").get().integrity_check, "ok");
    const { env: restored } = setup(copied, false);
    restored.CLOUD_WORKER_TOKEN = "f".repeat(43);
    restored.CLOUD_SESSION_KEY = "g".repeat(43);
    assert.equal((await send(restored, "/api/cloud", { headers: owner })).status, 401);
    assert.equal((await send(restored, "/worker/v1/claim", { method: "POST", headers: workerHeaders })).status, 401);
    const next = "h".repeat(43);
    assert.equal((await send(restored, "/worker/v1/register", { method: "POST",
      headers: { Authorization: "Bearer " + restored.CLOUD_WORKER_TOKEN },
      body: JSON.stringify({ credential: next }) })).status, 200);
    const claim = await send(restored, "/worker/v1/claim", { method: "POST",
      headers: { Authorization: "Bearer " + next } });
    assert.equal((await claim.json()).task.listing.title, "Analyst");
  } finally {
    copied?.close();
    db.close();
    rmSync(directory, { recursive: true });
  }
});
