import routes from "./workspace-routes.json" with { type: "json" };
import { crypt, privateReadsEnabled } from "./private-reads.mjs";

const identifier = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const templates = Object.entries(routes).filter(([path]) => path.includes("{")).map(([path, methods]) => [
  new RegExp("^" + path.replace(/\{[a-z_]+\}/g, "[A-Za-z0-9_:.\\-]{1,128}") + "$"), methods,
]);
const media = /^(?:application\/(?:json|pdf|octet-stream)|image\/(?:png|jpeg|webp)|text\/plain)$/;
const encoded = /^[A-Za-z0-9+/]*={0,2}$/;
const enrolled = "(SELECT CASE WHEN revoked=1 THEN '' ELSE digest END FROM worker_registration WHERE singleton=1) IS ?";

export const workspaceEnabled = (env) => privateReadsEnabled(env) && env.CLOUD_WORKSPACE_RELAY === "1";

export async function cleanupWorkspace(env, now) {
  await env.DB.batch([
    env.DB.prepare(`UPDATE private_reads SET request='',response='',status=499
      WHERE lane='workspace' AND replayable=0 AND expires<=? AND (status IS NULL OR status<>499)`).bind(now),
    env.DB.prepare(`DELETE FROM private_reads WHERE expires<=? AND
      (replayable=1 OR expires<=?)`).bind(now, now - 86400000),
  ]);
}

function allowed(method, path) {
  if (typeof path !== "string" || !path.startsWith("/api/") || path.length > 4096 || /[\\#\u0000-\u001f]/.test(path)) return false;
  const pathname = path.split("?", 1)[0];
  if (!/^\/api(?:\/[A-Za-z0-9_.:-]+)+$/.test(pathname) || pathname.split("/").some((part) => part === "." || part === "..")) return false;
  const methods = routes[pathname] ?? templates.find(([pattern]) => pattern.test(pathname))?.[1];
  return methods?.includes(method) ?? false;
}

async function boundedJSON(request, limit) {
  const reader = request.body?.getReader();
  if (!reader) return null;
  let bytes = 0;
  let text = "";
  const decoder = new TextDecoder();
  for (;;) {
    const chunk = await reader.read();
    if (chunk.done) return JSON.parse(text + decoder.decode());
    bytes += chunk.value.length;
    if (bytes > limit) { await reader.cancel(); return null; }
    text += decoder.decode(chunk.value, { stream: true });
  }
}

export async function ownerWorkspace(request, env, url, owner, expires, reply) {
  if (!workspaceEnabled(env)) return reply({ detail: "The hosted private workspace is unavailable." }, 503);
  const now = Date.now();
  const id = url.pathname.split("/").at(-1);
  if (!identifier.test(id) || url.pathname !== "/api/cloud/workspace/" + id) return reply({ detail: "Not found." }, 404);
  if (request.method === "POST") {
    const command = await boundedJSON(request, 750000);
    if (!command || typeof command.method !== "string" || !allowed(command.method, command.path) ||
        typeof command.data !== "string" || !encoded.test(command.data) ||
        typeof command.type !== "string" || (command.type &&
          !/^(?:application\/json(?:; charset=utf-8)?|multipart\/form-data; boundary=[A-Za-z0-9'()+_,./:=?-]{1,100})$/i.test(command.type)) ||
        (command.method === "GET" && (command.data || command.type))) return reply({ detail: "This request is outside the hosted workspace scope or exceeds its size limit." }, 403);
    if (command.method === "PUT" && command.path.split("?", 1)[0] === "/api/ai/settings") {
      const settings = JSON.parse(atob(command.data));
      if (!settings || Array.isArray(settings) || Object.keys(settings).some((key) => !["model", "timeout_seconds"].includes(key))) {
        return reply({ detail: "Manage provider credentials in local FRIDAY." }, 403);
      }
    }
    const sealed = await crypt(env, JSON.stringify({ method: command.method, path: command.path, type: command.type, data: command.data }),
      id, "workspace-request");
    await env.DB.prepare(`INSERT OR IGNORE INTO private_reads(id,owner,request,expires,lane,replayable)
      SELECT ?,?,?,?,'workspace',? WHERE (SELECT COUNT(*) FROM private_reads
      WHERE lane='workspace' AND expires>? AND (status IS NULL OR status<>499))<100`)
      .bind(id, owner, sealed, Math.min(expires, now + 300000), command.method === "GET" ? 1 : 0, now).run();
    const row = await env.DB.prepare("SELECT id FROM private_reads WHERE id=? AND owner=? AND lane='workspace' AND expires>?")
      .bind(id, owner, now).first();
    return row ? reply({ queued: true }, 202) : reply({ detail: "The workspace queue is full or this request is unavailable." }, 429);
  }
  if (request.method === "DELETE") {
    const row = await env.DB.prepare(`UPDATE private_reads SET status=499,request='',response=''
      WHERE id=? AND owner=? AND lane='workspace' AND (lease IS NULL OR response IS NOT NULL) RETURNING id`)
      .bind(id, owner).first();
    return row ? reply({ accepted: true }) : reply({ detail: "The worker already started this request." }, 409);
  }
  if (request.method !== "GET") return reply({ detail: "Not found." }, 404);
  const row = await env.DB.prepare(`SELECT response,status,lease,lease_until,replayable FROM private_reads
    WHERE id=? AND owner=? AND lane='workspace' AND expires>?`).bind(id, owner, now).first();
  if (!row || row.status === 499) return reply({ detail: "The request expired or was cancelled." }, 404);
  if (row.response === null) {
    if (row.lease && !row.replayable && row.lease_until <= now) {
      return reply({ detail: "The local outcome is uncertain. Check the workspace record before repeating this action." }, 409);
    }
    return reply({ pending: true }, 202);
  }
  const result = JSON.parse(await crypt(env, row.response, id, "workspace-response", true));
  if (row.status >= 200 && row.status < 300) {
    await env.DB.prepare(`INSERT INTO schedule(name,status,checked) VALUES('workspace_delivery','ok',?)
      ON CONFLICT(name) DO UPDATE SET checked=excluded.checked WHERE schedule.checked<=?`).bind(now, now - 15000).run();
  }
  return reply({ result, status: row.status });
}

export async function workerWorkspace(request, env, url, digest, reply) {
  if (!workspaceEnabled(env) || request.method !== "POST") return reply({ detail: "Not found." }, 404);
  const now = Date.now();
  if (url.pathname === "/worker/v1/workspace/claim") {
    await env.DB.prepare(`INSERT INTO schedule(name,status,checked)
      SELECT 'workspace_relay','contact',? WHERE ${enrolled}
      ON CONFLICT(name) DO UPDATE SET checked=excluded.checked WHERE schedule.checked<=?`)
      .bind(now, digest, now - 30000).run();
    const lease = crypto.randomUUID();
    const row = await env.DB.prepare(`UPDATE private_reads SET lease=?,lease_until=? WHERE id=
      (SELECT id FROM private_reads WHERE lane='workspace' AND response IS NULL AND expires>?
        AND NOT EXISTS(SELECT 1 FROM revoked_dashboard_sessions WHERE digest=owner)
        AND (lease IS NULL OR (replayable=1 AND lease_until<=?)) ORDER BY expires LIMIT 1)
      AND ${enrolled} RETURNING id,request,expires`).bind(lease, now + 105000, now, now, digest).first();
    if (!row) return reply({ task: null });
    return reply({ task: { id: row.id, lease, expires: row.expires,
      command: JSON.parse(await crypt(env, row.request, row.id, "workspace-request", true)) } });
  }
  if (url.pathname !== "/worker/v1/workspace/finish") return reply({ detail: "Not found." }, 404);
  const result = await boundedJSON(request, 750000);
  if (!result || !identifier.test(result.id ?? "") || !identifier.test(result.lease ?? "") ||
      !Number.isInteger(result.status) || result.status < 200 || result.status > 599 ||
      typeof result.type !== "string" || !media.test(result.type) ||
      typeof result.data !== "string" || !encoded.test(result.data)) return reply({ detail: "Invalid workspace receipt." }, 400);
  const sealed = await crypt(env, JSON.stringify({ type: result.type, data: result.data }), result.id, "workspace-response");
  const row = await env.DB.prepare(`UPDATE private_reads SET response=?,status=?,request=''
    WHERE id=? AND lease=? AND lane='workspace' AND lease_until>? AND expires>? AND response IS NULL
      AND NOT EXISTS(SELECT 1 FROM revoked_dashboard_sessions WHERE digest=owner) AND ${enrolled} RETURNING id`)
    .bind(sealed, result.status, result.id, result.lease, now, now, digest).first();
  return row ? reply({ accepted: true }) : reply({ detail: "Lease unavailable." }, 409);
}
