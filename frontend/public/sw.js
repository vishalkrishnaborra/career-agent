/* Only a fresh top-level app launch has an offline fallback. Private requests use the network. */
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || request.mode !== "navigate" || request.destination !== "document"
    || url.origin !== self.location.origin || url.pathname !== "/" || url.search) return;

  event.respondWith(fetch(request, { cache: "no-store" }).catch(() => new Response(
    `<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>Workspace offline</title>
    <style>
    :root{color-scheme:dark;--bg:#141414;--fg:#eae5df;--muted:#a19d98;--accent:#d97757;--border:#736b64}
    @media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#f8f4ee;--fg:#28221e;--muted:#61564f;--accent:#963f2a;--border:#8b7e74}}
    body{font:1rem/1.6 system-ui,sans-serif;margin:0;color:var(--fg);background:var(--bg);
      padding:max(12vh,env(safe-area-inset-top)) max(1.5rem,env(safe-area-inset-right)) max(1.5rem,env(safe-area-inset-bottom)) max(1.5rem,env(safe-area-inset-left))}
    main{max-width:30rem;margin:auto}h1{line-height:1.15}p{color:var(--muted)}
    a{display:inline-block;color:var(--accent);border:1px solid var(--border);border-radius:.5rem;padding:.6rem .9rem}
    a:focus-visible{outline:2px solid;outline-offset:4px}
    </style></head><body><main><h1>Workspace offline</h1>
    <p>Reconnect to your workspace to continue. Your private records are available when the connection returns.</p>
    <a href="/">Retry connection</a></main></body></html>`,
    { status: 503, headers: {
      "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
      "X-Content-Type-Options": "nosniff",
    } },
  )));
});
