/* Only a fresh top-level app launch has an offline fallback. Private requests use the network. */
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || request.mode !== "navigate" || request.destination !== "document"
    || url.origin !== self.location.origin || url.pathname !== "/" || url.search) return;

  event.respondWith(fetch(request, { cache: "no-store" }).catch(() => new Response(
    `<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Workspace offline</title>
    <style>
    :root{color-scheme:light dark}body{font:1rem/1.6 system-ui,sans-serif;margin:0;padding:12vh 1.5rem}
    main{max-width:30rem;margin:auto}a{color:LinkText}a:focus-visible{outline:2px solid;outline-offset:4px}
    </style></head><body><main><h1>Workspace offline</h1>
    <p>Connect to your workspace server to sign in and continue.</p><a href="/">Retry connection</a></main></body></html>`,
    { status: 503, headers: {
      "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
      "X-Content-Type-Options": "nosniff",
    } },
  )));
});
