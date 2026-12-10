import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import worker from "./worker.mjs";

const schema = readFileSync(new URL("./migrations/0001_foundation.sql", import.meta.url), "utf8");
const origin = "https://friday.owner-test.workers.dev";

function setup() {
  const db = new DatabaseSync(":memory:");
  db.exec(schema);
  db.exec(readFileSync(new URL("./migrations/0002_local_worker.sql", import.meta.url), "utf8"));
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

async function signIn(env) {
  const response = await send(env, "/api/session", { method: "POST", headers: { Origin: origin },
    body: JSON.stringify({ code: env.CLOUD_OWNER_TOKEN }) });
  assert.equal(response.status, 201);
  const cookie = response.headers.get("Set-Cookie");
  assert.match(cookie, /Secure; HttpOnly; SameSite=Strict/);
  return { Cookie: cookie.split(";")[0], "X-Friday-CSRF": (await response.json()).csrf };
}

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
      return quota ? new Response(null, { status: 429 }) : Response.json({ jobs: [
        { id: 1, title: "<script>synthetic</script>", location: { name: "Remote" }, absolute_url: "https://untrusted.test/" },
        { id: 2, title: "Synthetic Analyst" },
      ] });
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
  assert.equal(db.prepare("SELECT status FROM schedule WHERE name='recruitment'").get().status, "ok");
  await run();
  assert.equal(calls.length, 6);
  const dashboard = await send(env, "/api/cloud?q=analyst", { headers: await signIn(env) });
  const body = await dashboard.json();
  assert.equal(body.jobs[0].title, "Synthetic Analyst");
  assert.equal(body.jobs[1].title, "<script>synthetic</script>");
  assert.doesNotMatch(JSON.stringify(body), /do-not-persist|untrusted\.test/);
});

test("owner and worker scopes are separate, queue leases fence replays and expiry", async () => {
  const { db, env } = setup();
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','42','Analyst','Remote',0,0)");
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
  const headers = { Authorization: "Bearer " + env.CLOUD_WORKER_TOKEN };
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
  assert.ok(db.prepare("SELECT checked FROM schedule WHERE name='worker'").get().checked);
  const owner = { ...await signIn(env), Origin: origin };
  db.exec("INSERT INTO jobs VALUES(1,'synthetic','42','Analyst','Remote',0,0)");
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
