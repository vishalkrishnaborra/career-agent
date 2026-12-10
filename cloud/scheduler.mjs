const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
export const boardPattern = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export function listingUrl(board, id) {
  const [provider, slug] = board.split(":");
  if (provider === "lever") return `https://jobs.lever.co/${slug}/${id}`;
  if (provider === "lever-eu") return `https://jobs.eu.lever.co/${slug}/${id}`;
  if (provider === "ashby") return `https://jobs.ashbyhq.com/${slug}/${id}`;
  return `https://job-boards.greenhouse.io/${board}/jobs/${id}`;
}

class Paused extends Error {
  constructor(status, retryAfter = 0) { super(status); this.status = status; this.retryAfter = retryAfter; }
}

async function boundedJson(url, options = {}, limit = 256_000) {
  const response = await fetch(url, { ...options, redirect: "error", signal: AbortSignal.timeout(6500) });
  if (response.status === 429 || response.status === 403) {
    await response.body?.cancel();
    const retry = response.headers.get("Retry-After");
    const delay = /^\d+$/.test(retry ?? "") ? Number(retry) * 1000 : Date.parse(retry) - Date.now();
    throw new Paused("upstream_limited", Number.isFinite(delay) ? Math.min(7 * DAY, Math.max(0, delay)) : 0);
  }
  if (!response.ok) {
    await response.body?.cancel();
    throw new Paused(response.status === 401 || response.status === 400 ? "authorization_required" : "upstream_unavailable");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let size = 0;
  let text = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return JSON.parse(text + decoder.decode());
    size += value.length;
    if (size > limit) {
      await reader.cancel();
      throw new Paused("response_too_large");
    }
    text += decoder.decode(value, { stream: true });
  }
}

async function discover(env, lease, now, name, provider, board) {
  if (!boardPattern.test(board ?? "")) throw new Paused("not_configured");
  const lever = provider.startsWith("lever");
  const greenhouse = provider === "greenhouse";
  const url = greenhouse ? `https://boards-api.greenhouse.io/v1/boards/${board}/jobs`
    : lever ? `https://api.${provider === "lever-eu" ? "eu." : ""}lever.co/v0/postings/${board}?mode=json&limit=100`
    : `https://api.ashbyhq.com/posting-api/job-board/${board}`;
  const payload = await boundedJson(url);
  const jobs = lever ? payload : payload?.jobs;
  if (!Array.isArray(jobs)) throw new Paused("invalid_feed");
  let complete = greenhouse ? payload.meta?.total === jobs.length && jobs.length <= 100
    : lever ? jobs.length < 100 : payload.apiVersion === "1" && jobs.length <= 100;
  const key = greenhouse ? board : provider + ":" + board;
  const rows = new Map();
  for (const job of jobs.slice(0, 100)) {
    if (provider === "ashby" && job?.isListed === false) continue;
    const id = provider === "ashby" && typeof job?.jobUrl === "string"
      ? job.jobUrl.split("/").at(-1) : job?.id;
    const title = lever ? job?.text : job?.title;
    const location = greenhouse ? job?.location?.name : lever ? job?.categories?.location : job?.location;
    if ((greenhouse ? !Number.isSafeInteger(id) || id <= 0
      : typeof id !== "string" || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)
        || (provider === "ashby" && (job.isListed !== true || job.jobUrl !== listingUrl(key, id))))
      || typeof title !== "string" || !title.trim() || rows.has(String(id))) {
      complete = false;
      continue;
    }
    rows.set(String(id), [String(id), title.trim().slice(0, 160), typeof location === "string" ? location.slice(0, 120) : ""]);
  }
  const data = JSON.stringify([...rows.values()]);
  const guard = "EXISTS (SELECT 1 FROM schedule WHERE name=? AND lease=? AND lease_until>?)";
  const delta = await env.DB.prepare(`SELECT EXISTS(SELECT 1 FROM json_each(?) AS item
    LEFT JOIN jobs ON board=? AND source_id=json_extract(item.value,'$[0]')
    WHERE seq IS NULL OR active=0 OR title<>json_extract(item.value,'$[1]') OR location<>json_extract(item.value,'$[2]'))
    OR (? AND EXISTS (SELECT 1 FROM jobs WHERE board=? AND active=1 AND source_id NOT IN
      (SELECT json_extract(value,'$[0]') FROM json_each(?)))) AS changed`)
    .bind(data, key, complete ? 1 : 0, key, data).first();
  await env.DB.batch([
    env.DB.prepare(`INSERT INTO jobs(board, source_id, title, location, first_seen, last_seen)
      SELECT ?, json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'), ?, ?
      FROM json_each(?) WHERE ${guard}
      ON CONFLICT(board, source_id) DO UPDATE SET title=excluded.title, location=excluded.location,
      last_seen=excluded.last_seen, active=1`)
      .bind(key, now, now, data, name, lease, Date.now()),
    env.DB.prepare(`UPDATE jobs SET active=0 WHERE board=? AND active=1 AND ? AND source_id NOT IN
      (SELECT json_extract(value,'$[0]') FROM json_each(?)) AND ${guard}`)
      .bind(key, complete ? 1 : 0, data, name, lease, Date.now()),
    env.DB.prepare(`UPDATE tasks SET state='expired' WHERE state='queued' AND job_seq IN
      (SELECT seq FROM jobs WHERE board=? AND active=0) AND ${guard}`)
      .bind(key, name, lease, Date.now()),
  ]);
  return { count: rows.size, changed: delta.changed, complete };
}

async function recruitment(env) {
  if (![env.GMAIL_CLIENT_ID, env.GMAIL_CLIENT_SECRET, env.GMAIL_REFRESH_TOKEN].every(Boolean)) {
    throw new Paused("not_configured");
  }
  const credentials = new URLSearchParams({
    grant_type: "refresh_token", client_id: env.GMAIL_CLIENT_ID,
    client_secret: env.GMAIL_CLIENT_SECRET, refresh_token: env.GMAIL_REFRESH_TOKEN,
  });
  const token = await boundedJson("https://oauth2.googleapis.com/token", { method: "POST", body: credentials }, 8192);
  if (typeof token.access_token !== "string") throw new Paused("authorization_required");
  const query = new URLSearchParams({
    q: 'newer_than:7d {subject:interview subject:recruiting subject:recruitment subject:"application received"}',
    maxResults: "21", fields: "messages(id)",
  });
  const data = await boundedJson("https://gmail.googleapis.com/gmail/v1/users/me/messages?" + query, {
    headers: { Authorization: "Bearer " + token.access_token },
  }, 8192);
  if (data.messages !== undefined && !Array.isArray(data.messages)) throw new Paused("invalid_feed");
  return Math.min(21, data.messages?.length ?? 0);
}

async function maintainQueue(env, now) {
  await env.DB.batch([
    env.DB.prepare(`UPDATE tasks SET state='expired' WHERE id IN
      (SELECT id FROM tasks WHERE state IN ('queued','leased') AND expires<=? LIMIT 100)`).bind(now),
    env.DB.prepare(`UPDATE tasks SET state='expired' WHERE id IN
      (SELECT tasks.id FROM tasks JOIN jobs ON jobs.seq=tasks.job_seq
        WHERE tasks.state='leased' AND tasks.lease_until<=? AND jobs.active=0 LIMIT 100)`).bind(now),
    env.DB.prepare(`DELETE FROM tasks WHERE id IN
      (SELECT id FROM tasks WHERE expires<=? LIMIT 100)`).bind(now - DAY),
  ]);
}

async function tick(env, name, work) {
  const now = Date.now();
  const lease = crypto.randomUUID();
  await env.DB.prepare("INSERT OR IGNORE INTO schedule(name) VALUES(?)").bind(name).run();
  const row = await env.DB.prepare(`UPDATE schedule SET lease=?,lease_until=?
    WHERE name=? AND due<=? AND lease_until<=? RETURNING failures,quiet_runs`).bind(lease, now + 4 * MINUTE, name, now, now).first();
  if (!row) return;
  let status = "ok", count = null, failures = 0, quiet = 0;
  let delay = name === "recruitment" ? 60 * MINUTE : 6 * 60 * MINUTE;
  try {
    const result = await work(env, lease, now);
    if (typeof result === "number") count = result;
    else {
      count = result.count;
      status = result.complete ? "ok" : "partial";
      quiet = result.complete && !result.changed ? Math.min(2, row.quiet_runs + 1) : 0;
      delay = (result.changed && result.complete ? 3 : 6 * 2 ** quiet) * 60 * MINUTE;
    }
  } catch (error) {
    status = error instanceof Paused ? error.status : "unavailable";
    failures = Math.min(row.failures + 1, 6);
    delay = status === "not_configured" || status === "authorization_required" ? DAY
      : Math.min(DAY, Math.max(delay, 30 * MINUTE * 2 ** failures));
    if (error instanceof Paused) delay = Math.max(delay, error.retryAfter);
  }
  await env.DB.prepare(`UPDATE schedule SET due=?,lease=NULL,lease_until=0,failures=?,status=?,checked=?,count=?,quiet_runs=?
    WHERE name=? AND lease=? AND lease_until>?`).bind(now + delay, failures, status, now, count, quiet, name, lease, Date.now()).run();
}

export async function runSchedule(env) {
  if (env.CLOUD_SCHEDULER !== "on") return;
  // Independent leases let either feed continue after the other encounters a quota or token failure.
  const boards = [
    ["discovery", "greenhouse", env.GREENHOUSE_BOARD],
    ["discovery:lever", env.LEVER_REGION === "eu" ? "lever-eu" : "lever", env.LEVER_BOARD],
    ["discovery:ashby", "ashby", env.ASHBY_BOARD],
  ];
  const results = await Promise.allSettled([tick(env, "recruitment", recruitment), maintainQueue(env, Date.now()),
    ...boards.filter(([, , board]) => board).map(([name, provider, board]) =>
      tick(env, name, (env, lease, now) => discover(env, lease, now, name, provider, board))),
  ]);
  if (results.some((result) => result.status === "rejected")) throw new Error("Cloud schedule storage unavailable");
}
