type Requester = (path: string, options?: RequestInit) => Promise<Response>;

function encode(bytes: Uint8Array) {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  return btoa(binary);
}

export async function hostedRequest(request: Requester, path: string, options: RequestInit, csrf: string) {
  const target = new URL(path, window.location.origin);
  if (target.origin !== window.location.origin || !target.pathname.startsWith("/api/")) {
    throw new Error("The workspace API request must stay on the dashboard origin.");
  }
  const original = new Request(target, options);
  const bytes = original.body ? new Uint8Array(await original.arrayBuffer()) : new Uint8Array();
  if (bytes.length > 540000) return Response.json({ detail: "This file exceeds the hosted relay limit. Use local FRIDAY." }, { status: 413 });
  const signal = options.signal;
  const requestSignal = () => signal
    ? AbortSignal.any([signal, AbortSignal.timeout(12000)]) : AbortSignal.timeout(12000);
  const headers = { "X-Friday-CSRF": csrf, "Content-Type": "application/json" };
  const endpoint = "/api/cloud/workspace/" + crypto.randomUUID();
  const payload = JSON.stringify({ method: original.method, path: target.pathname + target.search,
    type: bytes.length ? original.headers.get("Content-Type") ?? "" : "", data: encode(bytes) });
  const cleanup = () => { void request(endpoint, { method: "DELETE", headers, keepalive: true }).catch(() => {}); };

  try {
    const submitted = await request(endpoint, { method: "POST", headers, body: payload, signal: requestSignal() });
    if (submitted.status !== 202) return submitted;
    const deadline = Date.now() + 310000;
    for (let interval = 2000;; interval = Math.min(interval + 500, 8000)) {
      await new Promise<void>((resolve, reject) => {
        const abort = () => { clearTimeout(timer); reject(signal?.reason); };
        const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, interval);
        if (signal?.aborted) abort();
        else signal?.addEventListener("abort", abort, { once: true });
      });
      if (Date.now() >= deadline) return Response.json({
        detail: "The local workspace did not respond before the request expired. Check its connection and try again.",
      }, { status: 504 });
      const response = await request(endpoint, { signal: requestSignal() });
      if (response.status === 202) continue;
      if (!response.ok) return response;
      const { result, status } = await response.json();
      const data = Uint8Array.from(atob(result.data), (byte) => byte.charCodeAt(0));
      cleanup();
      return new Response([204, 205, 304].includes(status) ? null : data, { status,
        headers: { "Content-Type": result.type, "Cache-Control": "no-store" } });
    }
  } catch (error) {
    if (signal?.aborted) {
      cleanup();
    } else if (original.method !== "GET") {
      return Response.json({ detail: "The connection dropped before the result was confirmed. Check the local record before repeating this action." },
        { status: 409 });
    } else {
      return Response.json({ detail: "Could not reach hosted FRIDAY. Check the connection and retry." }, { status: 503 });
    }
    throw error;
  }
}
