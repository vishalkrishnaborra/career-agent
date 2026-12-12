import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const origin = "http://localhost:3000";
const source = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");

function worker(fetch) {
  const handlers = new Map();
  runInNewContext(source, {
    self: { location: { origin }, addEventListener: (name, handler) => handlers.set(name, handler) },
    fetch, Response, URL,
  });
  return (url, overrides = {}) => {
    let response;
    handlers.get("fetch")({
      request: { url, method: "GET", mode: "navigate", destination: "document", ...overrides },
      respondWith: (value) => { response = value; },
    });
    return response;
  };
}

test("only the same-origin root document can receive the offline fallback", async () => {
  const navigate = worker(() => Promise.reject(new Error("offline")));
  for (const [url, options] of [
    [origin + "/api/session"],
    [origin + "/api/tailoring/drafts/example/render/pdf"],
    [origin + "/?code=synthetic"],
    [origin + "/", { method: "POST" }],
    [origin + "/", { destination: "iframe" }],
    [origin + "/", { mode: "cors" }],
    ["https://example.test/"],
  ]) {
    assert.equal(navigate(url, options), undefined);
  }
  const fallback = await navigate(origin + "/");
  assert.equal(fallback.status, 503);
  assert.equal(fallback.headers.get("Cache-Control"), "no-store");
  assert.match(fallback.headers.get("Content-Security-Policy"), /default-src 'none'/);
  const document = await fallback.text();
  assert.match(document, /Workspace offline/);
  assert.doesNotMatch(document, /<script|<iframe|<form|\/api\//i);
});

test("an online launch always fetches a fresh document and preserves HTTP errors", async () => {
  const response = new Response("Server unavailable", { status: 503 });
  const navigate = worker(async (_request, options) => {
    assert.equal(options.cache, "no-store");
    return response;
  });
  assert.equal(await navigate(origin + "/"), response);
});
