"use client";

import { FormEvent, ReactNode, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { hostedRequest } from "./hosted-transport";

type SessionState = "checking" | "active" | "local" | "public" | "signed_out" | "unavailable";
const csrfHeader = "X-Friday-CSRF";
const channelName = "friday-dashboard-session";

let state: SessionState = "checking";
let csrf: string | null = null;
let workspace = false;
let revision = 0;
const listeners = new Set<() => void>();

function session(next: SessionState, token: string | null = null, fullWorkspace = false) {
  revision += 1;
  csrf = token;
  if (state !== next || workspace !== fullWorkspace) {
    state = next;
    workspace = fullWorkspace;
    listeners.forEach((notify) => notify());
  }
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}

function request(path: string, options: RequestInit = {}) {
  const url = new URL(path, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith("/api/") || url.username || url.password) {
    throw new Error("The API request must stay on the dashboard origin.");
  }
  return fetch(url, { ...options, cache: "no-store", credentials: "same-origin", redirect: "error" });
}

export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const expected = csrf;
  const headers = new Headers(options.headers);
  if (expected && !["GET", "HEAD", "OPTIONS"].includes((options.method ?? "GET").toUpperCase())) {
    headers.set(csrfHeader, expected);
  }
  const endpoint = new URL(path, window.location.origin).pathname;
  const localWorkspace = cloud && workspace && expected && !/^\/api\/(?:cloud(?:\/|$)|session(?:\/|$)|branding$|health$)/.test(endpoint);
  const response = localWorkspace
    ? await hostedRequest(request, path, options, expected)
    : await request(path, { ...options, headers });
  if (response.status === 401 && response.headers.has("WWW-Authenticate") && expected && csrf === expected) session("signed_out");
  return response;
}

function sessionToken(payload: { csrf?: unknown }) {
  const value = payload.csrf;
  if (typeof value !== "string" || !/^[a-f0-9]{64}$/.test(value)) {
    throw new Error("The backend returned an invalid session.");
  }
  return value;
}

async function recover(signal?: AbortSignal) {
  const started = revision;
  try {
    const response = await request("/api/session", { signal });
    const result = response.ok ? await response.json() : null;
    if (signal?.aborted || started !== revision) return;
    if (result?.mode === "local") session("local");
    else if (cloud && result?.mode === "public") session("public");
    else if (result) session("active", sessionToken(result), cloud && result.workspace === true);
    else if (response.status === 401) session("signed_out");
    else if (state !== "active" && state !== "local") session("unavailable");
  } catch {
    if (!signal?.aborted && started === revision && state !== "active" && state !== "local") session("unavailable");
  }
}

const button = "retry-button rounded-lg border px-3 py-2";
const cloud = process.env.NEXT_PUBLIC_FRIDAY_CLOUD === "1";

export function useDashboardSession() {
  return useSyncExternalStore(subscribe, () => state, () => "checking");
}

export function useHostedWorkspace() {
  return useSyncExternalStore(subscribe, () => workspace, () => false);
}

export default function SessionGate({ children, sessionTarget }: { children: ReactNode; sessionTarget?: HTMLElement | null }) {
  const status = useDashboardSession();
  const codeInput = useRef<HTMLInputElement>(null);
  const usernameInput = useRef<HTMLInputElement>(null);
  const channel = useRef<BroadcastChannel | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [cloudMethod, setCloudMethod] = useState<"google" | "key" | "password" | "unavailable">();

  useEffect(() => {
    if (!cloud || status !== "signed_out") return;
    const controller = new AbortController();
    void request("/api/session/method", { signal: controller.signal }).then(async (response) => {
      const result = response.ok ? await response.json() : {};
      if (!controller.signal.aborted) {
        setCloudMethod(["google", "key", "password"].includes(result.method) ? result.method : "unavailable");
      }
    }).catch(() => { if (!controller.signal.aborted) setCloudMethod("unavailable"); });
    const url = new URL(window.location.href);
    if (url.searchParams.get("sign-in") === "failed") {
      setNotice("Google sign-in did not complete. Use the authorized account and try again.");
      url.searchParams.delete("sign-in");
      window.history.replaceState(window.history.state, "", url);
    }
    return () => controller.abort();
  }, [status]);

  useEffect(() => {
    const controller = new AbortController();
    function check() { void recover(controller.signal); }
    function pageShow(event: PageTransitionEvent) {
      if (event.persisted) { session("checking"); check(); }
    }
    check();
    window.addEventListener("focus", check);
    window.addEventListener("online", check);
    window.addEventListener("pageshow", pageShow);
    if (typeof BroadcastChannel !== "undefined") {
      channel.current = new BroadcastChannel(channelName);
      channel.current.onmessage = (event) => {
        if (event.data === "signed_out" && state !== "local") session("signed_out");
        else if (event.data === "signed_in") check();
      };
    }
    return () => {
      controller.abort();
      window.removeEventListener("focus", check);
      window.removeEventListener("online", check);
      window.removeEventListener("pageshow", pageShow);
      channel.current?.close();
      channel.current = null;
    };
  }, []);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = codeInput.current;
    if (!input) return;
    const payload = cloud && cloudMethod === "password"
      ? { username: usernameInput.current?.value.trim(), password: input.value }
      : { code: input.value.trim() };
    input.value = "";
    setNotice("");
    setBusy(true);
    try {
      const response = await request("/api/session", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      if (!response.ok) {
        const failure = await response.json().catch(() => null);
        throw new Error(failure?.detail || failure?.error || "Sign-in is unavailable.");
      }
      const result = await response.json();
      session("active", sessionToken(result), cloud && result.workspace === true);
      channel.current?.postMessage("signed_in");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Sign-in failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function signOut(all = false) {
    setBusy(true);
    setNotice("");
    try {
      const response = await apiFetch(all ? "/api/session/all" : "/api/session", { method: "DELETE" });
      if (response.status === 401 && all) throw new Error("Sign in again to revoke other sessions.");
      if (!response.ok && response.status !== 401) throw new Error("Could not sign out. Try again.");
      session("signed_out");
      channel.current?.postMessage("signed_out");
      setNotice(all ? "All dashboard sessions were revoked." : "Signed out.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not sign out. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (status === "local" || status === "public") return <>{children}</>;

  const controls = <section id="dashboard-session" aria-label="Dashboard session" data-state={status} className="info-panel mt-5 space-y-3 rounded-2xl border p-6">
      {status === "checking" && <p role="status">Checking your dashboard session…</p>}
      {status === "unavailable" && <>
        <p role="status">The session service is unavailable.</p>
        <button type="button" className={button} onClick={() => { session("checking"); void recover(); }}>Retry session</button>
      </>}
      {status === "signed_out" && cloud && cloudMethod === "password" && <form className="space-y-3" onSubmit={(event) => void signIn(event)}>
        <h2 className="text-xl font-medium">Sign in to FRIDAY</h2>
        <label className="block">Username
          <input className="profile-input block w-full max-w-lg rounded-lg border p-2" ref={usernameInput}
            autoComplete="username" spellCheck={false} required maxLength={64} disabled={busy} />
        </label>
        <label className="block">Password
          <input className="profile-input block w-full max-w-lg rounded-lg border p-2" ref={codeInput}
            type="password" autoComplete="current-password" required minLength={5} disabled={busy} />
        </label>
        <button type="submit" className={button} disabled={busy}>Sign in</button>
      </form>}
      {status === "signed_out" && cloud && cloudMethod !== "key" && cloudMethod !== "password" && <div className="space-y-3">
        <h2 className="text-xl font-medium">Sign in to FRIDAY</h2>
        {cloudMethod === "google" && <a className={button} href="/api/session/google">Continue with Google</a>}
        {cloudMethod === "unavailable" && <p role="status">Cloud sign-in is unavailable. Reload to try again.</p>}
        {!cloudMethod && <p role="status">Checking available sign-in methods…</p>}
      </div>}
      {status === "signed_out" && (!cloud || cloudMethod === "key") && <form className="space-y-3" onSubmit={(event) => void signIn(event)}>
        <h2 className="text-xl font-medium">Sign in to FRIDAY</h2>
        <p>{cloud ? "Enter your cloud owner access key." : "Enter a one-time code from your local terminal or your configured local profile token."}</p>
        <label className="block">{cloud ? "Cloud owner access key" : "Local sign-in code"}
          <input className="profile-input block w-full max-w-lg rounded-lg border p-2" ref={codeInput}
            type="password" autoComplete="off" spellCheck={false} required minLength={32} maxLength={512} disabled={busy} />
        </label>
        <button type="submit" className={button} disabled={busy}>Sign in</button>
        {!cloud && <details>
          <summary className="cursor-pointer">Get a new sign-in code</summary>
          <p>From the repository root, run <code>python -m backend.sessions setup</code> in the backend environment. Paste the code here within ten minutes.</p>
        </details>}
      </form>}
      {status === "active" && <div className="flex flex-wrap items-center gap-3">
        <p className="mr-auto">Signed in to the dashboard</p>
        <button type="button" className={button} disabled={busy} onClick={() => void signOut()}>Sign out</button>
        {!cloud && <details className="session-actions">
          <summary>Session options</summary>
          <button type="button" className={button} disabled={busy} onClick={() => void signOut(true)}>Revoke all sessions</button>
        </details>}
      </div>}
      {notice && <p role="status">{notice}</p>}
    </section>;
  return <>
    {status === "active" && sessionTarget !== undefined ? sessionTarget && createPortal(controls, sessionTarget) : controls}
    {status === "active" && children}
  </>;
}
