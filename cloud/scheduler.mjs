const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
export const boardPattern = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const listingUrl = (board, id) => "https://job-boards.greenhouse.io/" + board + "/jobs/" + id;

class Paused extends Error {
  constructor(status) { super(status); this.status = status; }
}

async function boundedJson(url, options = {}, limit = 256_000) {
  const response = await fetch(url, { ...options, redirect: "error", signal: AbortSignal.timeout(6500) });
  if (response.status === 429 || response.status === 403) {
    await response.body?.cancel();
    throw new Paused("upstream_limited");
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

async function discover(env, lease, now) {
  const board = env.GREENHOUSE_BOARD;
  if (!boardPattern.test(board ?? "")) throw new Paused("not_configured");
  const payload = await boundedJson("https://boards-api.greenhouse.io/v1/boards/" + board + "/jobs");
  if (!Array.isArray(payload.jobs)) throw new Paused("invalid_feed");
  const rows = payload.jobs.slice(0, 100).filter((job) =>
    Number.isSafeInteger(job?.id) && job.id > 0 && typeof job.title === "string" && job.title.trim(),
  ).map((job) => [String(job.id), job.title.trim().slice(0, 160),
    typeof job.location?.name === "string" ? job.location.name.slice(0, 120) : ""]);
  await env.DB.batch([
    env.DB.prepare(`INSERT INTO jobs(board, source_id, title, location, first_seen, last_seen)
      SELECT ?, json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'), ?, ?
      FROM json_each(?) WHERE EXISTS (SELECT 1 FROM schedule WHERE name='discovery' AND lease=? AND lease_until>?)
      ON CONFLICT(board, source_id) DO UPDATE SET title=excluded.title, location=excluded.location, last_seen=excluded.last_seen`)
      .bind(board, now, now, JSON.stringify(rows), lease, Date.now()),
    env.DB.prepare(`DELETE FROM jobs WHERE seq IN (SELECT seq FROM jobs WHERE last_seen<?
      AND NOT EXISTS (SELECT 1 FROM tasks WHERE job_seq=jobs.seq AND expires>?) LIMIT 100)
      AND EXISTS (SELECT 1 FROM schedule WHERE name='discovery' AND lease=? AND lease_until>?)`)
      .bind(now - 60 * DAY, now, lease, Date.now()),
  ]);
  return rows.length;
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

async function tick(env, name, work) {
  const now = Date.now();
  const lease = crypto.randomUUID();
  await env.DB.prepare("INSERT OR IGNORE INTO schedule(name) VALUES(?)").bind(name).run();
  const row = await env.DB.prepare(`UPDATE schedule SET lease=?,lease_until=?
    WHERE name=? AND due<=? AND lease_until<=? RETURNING failures`).bind(lease, now + 4 * MINUTE, name, now, now).first();
  if (!row) return;
  let status = "ok", count = null, failures = 0;
  let delay = name === "recruitment" ? 60 * MINUTE : 6 * 60 * MINUTE;
  try {
    count = await work(env, lease, now);
  } catch (error) {
    status = error instanceof Paused ? error.status : "unavailable";
    failures = Math.min(row.failures + 1, 6);
    delay = status === "not_configured" || status === "authorization_required" ? DAY
      : Math.min(DAY, Math.max(delay, 30 * MINUTE * 2 ** failures));
  }
  await env.DB.prepare(`UPDATE schedule SET due=?,lease=NULL,lease_until=0,failures=?,status=?,checked=?,count=?
    WHERE name=? AND lease=? AND lease_until>?`).bind(now + delay, failures, status, now, count, name, lease, Date.now()).run();
}

export async function runSchedule(env) {
  if (env.CLOUD_SCHEDULER !== "on") return;
  // Independent leases let either feed continue after the other encounters a quota or token failure.
  const results = await Promise.allSettled([tick(env, "discovery", discover), tick(env, "recruitment", recruitment)]);
  if (results.some((result) => result.status === "rejected")) throw new Error("Cloud schedule storage unavailable");
}
