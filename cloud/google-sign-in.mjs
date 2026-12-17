const flowCookie = "__Host-friday_google";
export const callbackPath = "/api/session/google/callback";
const random = () => Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) => byte.toString(16).padStart(2, "0")).join("");
const flow = (value, age) => flowCookie + "=" + value + "; Max-Age=" + age + "; Path=/; Secure; HttpOnly; SameSite=Lax";
const base64url = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");

export function googleReady(env) {
  return /^[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com$/.test(env.CLOUD_GOOGLE_CLIENT_ID ?? "") &&
    Boolean(env.CLOUD_GOOGLE_CLIENT_SECRET) &&
    (env.CLOUD_GOOGLE_OWNER_SUB
      ? /^[0-9]{5,64}$/.test(env.CLOUD_GOOGLE_OWNER_SUB)
      : /^[a-z0-9.+_-]+@gmail\.com$/.test(env.CLOUD_GOOGLE_OWNER_EMAIL ?? ""));
}

export async function startGoogle(env) {
  const state = random(), verifier = random();
  const challenge = base64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  url.search = new URLSearchParams({
    client_id: env.CLOUD_GOOGLE_CLIENT_ID, redirect_uri: env.CLOUD_ORIGIN + callbackPath,
    response_type: "code", scope: "openid email", state, code_challenge: challenge, code_challenge_method: "S256",
  }).toString();
  return { location: url.href, cookie: flow(state + "." + verifier, 600) };
}

export const clearGoogle = () => flow("", 0);

export async function verifyGoogle(request, env, url) {
  const value = request.headers.get("Cookie")?.split(/;\s*/).find((part) => part.startsWith(flowCookie + "="))?.slice(flowCookie.length + 1);
  const match = /^([a-f0-9]{64})\.([a-f0-9]{64})$/.exec(value ?? "");
  const code = url.searchParams.get("code");
  if (!match || url.searchParams.get("state") !== match[1] || !code || code.length > 2048 || url.searchParams.has("error")) return false;
  const tokens = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST", redirect: "error", signal: AbortSignal.timeout(8000),
    body: new URLSearchParams({
      code, client_id: env.CLOUD_GOOGLE_CLIENT_ID, client_secret: env.CLOUD_GOOGLE_CLIENT_SECRET,
      redirect_uri: env.CLOUD_ORIGIN + callbackPath, grant_type: "authorization_code", code_verifier: match[2],
    }),
  });
  if (!tokens.ok) return false;
  const { access_token: token } = await tokens.json();
  if (typeof token !== "string" || !/^[A-Za-z0-9_.~-]{1,4096}$/.test(token)) return false;
  const info = await fetch("https://openidconnect.googleapis.com/v1/userinfo", {
    headers: { Authorization: "Bearer " + token }, redirect: "error", signal: AbortSignal.timeout(8000),
  });
  if (!info.ok) return false;
  const { sub, email, email_verified: verified } = await info.json();
  return verified === true && typeof sub === "string" && (env.CLOUD_GOOGLE_OWNER_SUB
    ? sub === env.CLOUD_GOOGLE_OWNER_SUB
    : typeof email === "string" && email.toLowerCase() === env.CLOUD_GOOGLE_OWNER_EMAIL);
}
