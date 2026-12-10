import { listingUrl, runSchedule } from "./scheduler.mjs";

const encoder = new TextEncoder();
const sessionCookie = "__Host-friday_cloud";
const secretPattern = /^[A-Za-z0-9_-]{43,96}$/;
const headers = {
  "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "Content-Security-Policy": "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
};
const json = (body, status = 200) => Response.json(body, { status, headers });
const html = (body) => new Response("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>FRIDAY Cloud</title><main>" + body + "</main>", {
  headers: { ...headers, "Content-Type": "text/html; charset=utf-8" },
});
const escape = (text) => String(text).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const redirect = (cookie) => new Response(null, { status: 303, headers: { ...headers, Location: "/", "Set-Cookie": cookie } });
const cookie = (value, age) => sessionCookie + "=" + value + "; Max-Age=" + age + "; Path=/; Secure; HttpOnly; SameSite=Strict";
const allowedKinds = new Set(["completed", "released"]);

function configured(env, origin) {
  const keys = [env.CLOUD_OWNER_TOKEN, env.CLOUD_SESSION_KEY, env.CLOUD_WORKER_TOKEN];
  const local = /^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$/.test(origin) && env.CLOUD_LOCAL === "1";
  const https = /^https:\/\/[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.workers\.dev$/.test(origin);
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
  return [key, encoder.encode(env.CLOUD_ORIGIN + "\n" + env.CLOUD_OWNER_TOKEN + "\n" + value)];
}

async function session(request, env) {
  const value = request.headers.get("Cookie")?.split(/;\s*/).find((item) => item.startsWith(sessionCookie + "="))?.slice(sessionCookie.length + 1);
  const match = /^(\d{13}\.[a-f0-9-]{36})\.([a-f0-9]{64})$/.exec(value ?? "");
  if (!match || Number(match[1].split(".")[0]) <= Date.now()) return false;
  const [key, data] = await signed(env, match[1]);
  return crypto.subtle.verify("HMAC", key, Uint8Array.from(match[2].match(/../g), (part) => parseInt(part, 16)), data);
}

async function makeSession(env) {
  const ttl = 3600;
  const value = (Date.now() + ttl * 1000) + "." + crypto.randomUUID();
  const [key, data] = await signed(env, value);
  const signature = [...new Uint8Array(await crypto.subtle.sign("HMAC", key, data))]
    .map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return cookie(value + "." + signature, ttl);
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
    WHERE seq>? ORDER BY seq LIMIT 50`).bind(cursor).all();
  const jobs = results.map((row) => ({ ...row, url: listingUrl(row.board, row.source_id) }));
  return { jobs, cursor: jobs.at(-1)?.seq ?? cursor };
}

async function dashboard(env, url) {
  const term = (url.searchParams.get("q") ?? "").trim().toLowerCase().slice(0, 64);
  const terms = term.split(/\s+/).filter(Boolean).slice(0, 6);
  const { results: status } = await env.DB.prepare("SELECT name,status,checked,count FROM schedule ORDER BY name").all();
  const { results: pending } = await env.DB.prepare(`SELECT tasks.state, tasks.id, jobs.title FROM tasks
    JOIN jobs ON jobs.seq=tasks.job_seq WHERE expires>? ORDER BY created DESC LIMIT 20`).bind(Date.now()).all();
  const { results: recent } = await env.DB.prepare(`SELECT seq,board,source_id,title,location FROM jobs
    WHERE last_seen>? ORDER BY last_seen DESC,seq DESC LIMIT 100`).bind(Date.now() - 7 * 86_400_000).all();
  const jobs = recent.map((job) => ({
    ...job, score: terms.filter((word) => job.title.toLowerCase().includes(word)).length,
  })).sort((a, b) => b.score - a.score).slice(0, 20);
  const statusLine = status.map((item) => "<li>" + escape(item.name) + " — " + escape(item.status) +
    (item.count === null ? "" : item.name === "recruitment" && item.count === 21 ? " · 21+ recent subject matches" : " · " + item.count) + "</li>").join("");
  return html("<h1>FRIDAY Cloud</h1><form method=post action=/logout><button>Sign out</button></form>" +
    "<h2>Background work</h2><ul>" + (statusLine || "<li>No scheduled results yet</li>") + "</ul>" +
    "<h2>Public listings</h2><form action=/><label>Rank by title keywords <input name=q maxlength=64 value=\"" + escape(term) +
    "\"></label><button>Rank</button></form><ul>" + jobs.map((job) => "<li><a href=\"" +
    escape(listingUrl(job.board, job.source_id)) + "\">" + escape(job.title) + "</a> · " + escape(job.location) +
    (terms.length ? " · " + job.score + " keyword matches" : "") +
    "<form method=post action=/queue><input type=hidden name=job_seq value=" + job.seq +
    "><button>Queue for local import</button></form></li>").join("") + "</ul><h2>Local review queue</h2><ul>" +
    pending.map((item) => "<li>" + escape(item.title) + " — " + escape(item.state) + "</li>").join("") + "</ul>");
}

async function workerRequest(request, env, url) {
  const auth = request.headers.get("Authorization") ?? "";
  if (request.headers.has("Origin") || !auth.startsWith("Bearer ") || !await equal(auth.slice(7), env.CLOUD_WORKER_TOKEN)) {
    return json({ error: "Worker authorization required" }, 401);
  }
  const now = Date.now();
  if (request.method === "GET" && url.pathname === "/worker/v1/jobs") {
    const cursor = Number(url.searchParams.get("after") ?? "0");
    if (!Number.isSafeInteger(cursor) || cursor < 0) return json({ error: "Invalid cursor" }, 400);
    return json(await list(env, cursor));
  }
  if (request.method === "POST" && url.pathname === "/worker/v1/claim") {
    const lease = crypto.randomUUID();
    const task = await env.DB.prepare(`UPDATE tasks SET state='leased',lease=?,lease_until=?
      WHERE id=(SELECT id FROM tasks WHERE expires>? AND (state='queued' OR (state='leased' AND lease_until<=?))
        ORDER BY created,id LIMIT 1) RETURNING id,job_seq,kind,lease,lease_until`)
      .bind(lease, now + 5 * 60_000, now, now).first();
    if (!task) return json({ task: null });
    const listing = await env.DB.prepare("SELECT seq,board,source_id,title,location FROM jobs WHERE seq=?").bind(task.job_seq).first();
    return json({ task: { ...task, listing: { ...listing, url: listingUrl(listing.board, listing.source_id) } } });
  }
  if (request.method === "POST" && url.pathname === "/worker/v1/finish") {
    const body = JSON.parse(await decode(request));
    if (!body || Object.keys(body).sort().join(",") !== "id,lease,state" ||
        ![body.id, body.lease].every((item) => typeof item === "string" && /^[a-f0-9-]{36}$/.test(item)) ||
        !allowedKinds.has(body.state)) return json({ error: "Invalid receipt" }, 400);
    const row = await env.DB.prepare(`UPDATE tasks SET state=?,lease_until=0
      WHERE id=? AND lease=? AND ((state='leased' AND lease_until>? AND expires>?) OR state=?)
      RETURNING id`).bind(body.state, body.id, body.lease, now, now, body.state).first();
    return row ? json({ accepted: true }) : json({ error: "Lease unavailable" }, 409);
  }
  return json({ error: "Not found" }, 404);
}

async function handle(request, env) {
  const url = new URL(request.url);
  if (!configured(env, url.origin)) return json({ error: "Cloud configuration unavailable" }, 503);
  if (url.pathname === "/health" && request.method === "GET") {
    await env.DB.prepare("SELECT name FROM schedule LIMIT 1").first();
    return json({ status: "ready" });
  }
  if (url.pathname.startsWith("/worker/")) return workerRequest(request, env, url);
  const sameOrigin = request.headers.get("Origin") === url.origin && request.headers.get("Sec-Fetch-Site") !== "cross-site";
  if (request.method === "POST" && !sameOrigin) return json({ error: "Request origin invalid" }, 403);
  if (url.pathname === "/login" && request.method === "POST") {
    const body = new URLSearchParams(await decode(request));
    if (!await equal(body.get("token") ?? "", env.CLOUD_OWNER_TOKEN)) return json({ error: "Authorization required" }, 401);
    return redirect(await makeSession(env));
  }
  if (!await session(request, env)) {
    return url.pathname === "/" && request.method === "GET"
      ? html("<h1>FRIDAY Cloud</h1><form method=post action=/login><label>Owner access key <input name=token type=password required></label><button>Sign in</button></form>")
      : json({ error: "Authorization required" }, 401);
  }
  if (request.method === "GET" && url.pathname === "/") return dashboard(env, url);
  if (request.method === "POST" && url.pathname === "/logout") return redirect(cookie("", 0));
  if (request.method === "POST" && url.pathname === "/queue") {
    const seq = Number(new URLSearchParams(await decode(request)).get("job_seq"));
    if (!Number.isSafeInteger(seq) || seq <= 0) return json({ error: "Invalid listing" }, 400);
    const now = Date.now();
    await env.DB.batch([
      env.DB.prepare(`DELETE FROM tasks WHERE id IN
        (SELECT id FROM tasks WHERE expires<=? ORDER BY created LIMIT 100)`).bind(now - 86_400_000),
      env.DB.prepare("UPDATE tasks SET state='expired' WHERE expires<=? AND state IN ('queued','leased')").bind(now),
      env.DB.prepare(`INSERT OR IGNORE INTO tasks(id,job_seq,kind,created,expires,state)
        SELECT ?,seq,'review_listing',?,?,'queued' FROM jobs WHERE seq=? AND
        (SELECT COUNT(*) FROM tasks WHERE state IN ('queued','leased'))<100`)
        .bind(crypto.randomUUID(), now, now + 7 * 86_400_000, seq),
    ]);
    const active = await env.DB.prepare("SELECT id FROM tasks WHERE job_seq=? AND state IN ('queued','leased')").bind(seq).first();
    return active ? new Response(null, { status: 303, headers: { ...headers, Location: "/" } })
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
    if (configured(env, env.CLOUD_ORIGIN ?? "")) ctx.waitUntil(runSchedule(env));
  },
};
