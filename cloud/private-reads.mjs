const encoder = new TextEncoder();
const decoder = new TextDecoder();
const idPattern = /^[a-f0-9-]{36}$/;
const limit = 64 * 1024;

function rankingResult(result) {
  const label = (value) => value === null || (typeof value === "string" && value.length <= 512);
  return Array.isArray(result.items) && result.items.length <= 10 &&
    result.items.every((item) => item && label(item.title) && label(item.company) &&
      typeof item.eligibility === "string" && /^[a-z_]{1,40}$/.test(item.eligibility) &&
      Number.isFinite(item.score) && item.score >= 0 && item.score <= 100);
}

export function privateReadsEnabled(env) {
  return env.CLOUD_SIGN_IN === "password" && /^[a-f0-9]{64}$/.test(env.CLOUD_PRIVATE_READ_KEY ?? "");
}

export async function crypt(env, value, id, purpose, opening = false) {
  const key = await crypto.subtle.importKey("raw",
    Uint8Array.from(env.CLOUD_PRIVATE_READ_KEY.match(/../g), (part) => parseInt(part, 16)),
    "AES-GCM", false, [opening ? "decrypt" : "encrypt"]);
  const bytes = opening ? Uint8Array.from(atob(value), (character) => character.charCodeAt(0)) : encoder.encode(value);
  const iv = opening ? bytes.slice(0, 12) : crypto.getRandomValues(new Uint8Array(12));
  const parameters = { name: "AES-GCM", iv, additionalData: encoder.encode(id + ":" + purpose) };
  if (opening) return decoder.decode(await crypto.subtle.decrypt(parameters, key, bytes.slice(12)));
  let binary = String.fromCharCode(...iv);
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt(parameters, key, bytes));
  for (let offset = 0; offset < ciphertext.length; offset += 8192) {
    binary += String.fromCharCode(...ciphertext.subarray(offset, offset + 8192));
  }
  return btoa(binary);
}

export async function privateReadOwner(request, env, url, owner, sessionExpires, reply) {
  if (!privateReadsEnabled(env)) return reply({ error: "Private reads are unavailable." }, 503);
  const now = Date.now();
  if (request.method === "POST" && url.pathname === "/api/cloud/private-reads/ranking") {
    const id = crypto.randomUUID();
    const sealed = await crypt(env, "personal_ranking", id, "request");
    await env.DB.prepare("DELETE FROM private_reads WHERE lane='ranking' AND expires<=?").bind(now).run();
    const row = await env.DB.prepare(`INSERT INTO private_reads(id,owner,request,expires)
      SELECT ?,?,?,? WHERE (SELECT COUNT(*) FROM private_reads WHERE lane='ranking')<20
      RETURNING id`).bind(id, owner, sealed, Math.min(now + 300000, sessionExpires)).first();
    return row ? reply({ id }, 202) : reply({ error: "Private read queue is full." }, 429);
  }
  const id = /^\/api\/cloud\/private-reads\/([a-f0-9-]{36})$/.exec(url.pathname)?.[1];
  if (request.method !== "GET" || !id) return reply({ error: "Not found." }, 404);
  const row = await env.DB.prepare("SELECT response,status FROM private_reads WHERE id=? AND owner=? AND expires>?")
    .bind(id, owner, now).first();
  if (!row) return reply({ error: "Private read expired or unavailable." }, 404);
  if (row.response === null) return reply({ pending: true }, 202);
  return reply(JSON.parse(await crypt(env, row.response, id, "response", true)), row.status);
}

export async function privateReadWorker(request, env, url, digest, reply) {
  if (!privateReadsEnabled(env)) return reply({ error: "Private reads are unavailable." }, 404);
  if (request.method !== "POST") return reply({ error: "Not found." }, 404);
  const now = Date.now();
  const enrolled = "(SELECT CASE WHEN revoked=1 THEN '' ELSE digest END FROM worker_registration WHERE singleton=1) IS ?";
  if (url.pathname === "/worker/v1/private-reads/claim") {
    const lease = crypto.randomUUID();
    const task = await env.DB.prepare(`UPDATE private_reads SET lease=?,lease_until=?
      WHERE id=(SELECT id FROM private_reads WHERE lane='ranking' AND response IS NULL AND expires>? AND
      NOT EXISTS(SELECT 1 FROM revoked_dashboard_sessions WHERE digest=owner) AND
      (lease IS NULL OR lease_until<=?) ORDER BY expires,id LIMIT 1) AND ${enrolled}
      RETURNING id,request,expires`).bind(lease, now + 25000, now, now, digest).first();
    if (!task) return reply({ task: null });
    return reply({ task: { id: task.id, lease, expires: task.expires,
      operation: await crypt(env, task.request, task.id, "request", true) } });
  }
  if (url.pathname !== "/worker/v1/private-reads/finish") return reply({ error: "Not found." }, 404);
  const reader = request.body?.getReader();
  if (!reader) return reply({ error: "Invalid result." }, 400);
  let size = 0;
  let text = "";
  const stream = new TextDecoder();
  for (;;) {
    const chunk = await reader.read();
    if (chunk.done) break;
    size += chunk.value.length;
    if (size > limit) { await reader.cancel(); return reply({ error: "Result too large." }, 413); }
    text += stream.decode(chunk.value, { stream: true });
  }
  const body = JSON.parse(text + stream.decode());
  if (!body || !idPattern.test(body.id ?? "") || !idPattern.test(body.lease ?? "") ||
      ![200, 503].includes(body.status) || !body.result || typeof body.result !== "object") {
    return reply({ error: "Invalid result." }, 400);
  }
  if (body.status === 200 && !rankingResult(body.result)) return reply({ error: "Invalid ranking result." }, 400);
  const result = body.status === 200
    ? { items: body.result.items.map(({ title, company, eligibility, score }) => ({ title, company, eligibility, score })) }
    : { error: "Local ranking is unavailable or paused." };
  const sealed = await crypt(env, JSON.stringify(result), body.id, "response");
  const row = await env.DB.prepare(`UPDATE private_reads SET response=?,status=?,lease=NULL,lease_until=NULL
    WHERE id=? AND lane='ranking' AND lease=? AND lease_until>? AND expires>? AND response IS NULL AND
    NOT EXISTS(SELECT 1 FROM revoked_dashboard_sessions WHERE digest=owner) AND ${enrolled}
    RETURNING id`).bind(sealed, body.status, body.id, body.lease, now, now, digest).first();
  return row ? reply({ accepted: true }) : reply({ error: "Lease unavailable." }, 409);
}
