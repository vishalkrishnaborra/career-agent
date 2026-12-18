"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Dashboard from "./dashboard";
import CloudWorkspace from "./cloud-workspace";
import SessionGate, { apiFetch, useHostedWorkspace } from "./session";
import AppearanceControls from "./appearance-controls";
import Mascot from "./mascot";
import Startup from "./startup";
import { presentation, webBrand } from "./web-brand";
import { WorkspaceNotice } from "./workspace-shell";

type Branding = {
  display_name: string;
  description: string;
};

type ConnectionState = "checking" | "connected" | "disconnected" | "offline" | "reconnecting";
const statusLabel = { checking: "Connecting", connected: "Connected", disconnected: "Unavailable", offline: "Offline", reconnecting: "Reconnecting" };
const cloud = process.env.NEXT_PUBLIC_FRIDAY_CLOUD === "1";

export default function Home() {
  const hostedWorkspace = useHostedWorkspace();
  const [cloudView, setCloudView] = useState(false);
  const [workerStatus, setWorkerStatus] = useState<"checking" | "ready" | "offline" | "relay" | "unknown">("checking");
  const [branding, setBranding] = useState<Branding | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [appearanceTarget, setAppearanceTarget] = useState<HTMLDivElement | null>(null);
  const [sessionTarget, setSessionTarget] = useState<HTMLDivElement | null>(null);
  const probe = useRef<AbortController | null>(null);

  useEffect(() => {
    if (cloud) setCloudView(new URLSearchParams(window.location.search).get("view") === "cloud");
  }, []);

  useEffect(() => {
    if (!cloud || !hostedWorkspace || cloudView) return;
    const controller = new AbortController();
    async function check() {
      try {
        const response = await apiFetch("/api/cloud/worker-status", {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
        });
        if (!response.ok) throw new Error("Worker status unavailable");
        const { worker_seen, relay_seen } = await response.json();
        const now = Date.now();
        if (!controller.signal.aborted) setWorkerStatus(!worker_seen || now - worker_seen >= 180000
          ? "offline" : !relay_seen || now - relay_seen >= 150000 ? "relay" : "ready");
      } catch {
        if (!controller.signal.aborted) setWorkerStatus("unknown");
      }
    }
    void check();
    const timer = setInterval(() => { if (!document.hidden) void check(); }, 15000);
    window.addEventListener("online", check);
    window.addEventListener("focus", check);
    return () => {
      controller.abort();
      clearInterval(timer);
      window.removeEventListener("online", check);
      window.removeEventListener("focus", check);
    };
  }, [hostedWorkspace, cloudView]);

  const refreshConnection = useCallback(async (reconnect = true) => {
    probe.current?.abort();
    if (!navigator.onLine) {
      setConnection("offline");
      return;
    }
    const controller = new AbortController();
    probe.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    setConnection(reconnect ? "reconnecting" : "checking");
    try {
      const [healthResponse, brandingResponse] = await Promise.all([
        apiFetch("/api/health", { signal: controller.signal }),
        apiFetch("/api/branding", { signal: controller.signal }),
      ]);
      if (!healthResponse.ok || !brandingResponse.ok) throw new Error("Connection check failed.");
      const [health, brandingData] = await Promise.all([healthResponse.json(), brandingResponse.json()]);
      if (health?.status !== "ok" || typeof brandingData?.display_name !== "string" ||
        typeof brandingData.description !== "string") throw new Error("Invalid backend response.");
      if (probe.current !== controller) return;
      setBranding(brandingData);
      setConnection("connected");
    } catch {
      if (probe.current === controller) setConnection(navigator.onLine ? "disconnected" : "offline");
    } finally {
      window.clearTimeout(timeout);
    }
  }, []);

  useEffect(() => {
    function online() { void refreshConnection(); }
    function offline() {
      stopProbe();
      setConnection("offline");
    }
    void refreshConnection(false);
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    return () => {
      stopProbe();
      window.removeEventListener("online", online);
      window.removeEventListener("offline", offline);
    };
    function stopProbe() {
      const previous = probe.current;
      probe.current = null;
      previous?.abort();
    }
  }, [refreshConnection]);

  const checking = connection === "checking" || connection === "reconnecting";
  const diagnostics = <div className="dashboard-connection">
    <div className="connection-indicator" role="status">
      <span className={`status-dot status-${connection}`} aria-hidden="true" />
      <span>{cloud ? "Cloud service" : "Backend"} {statusLabel[connection]}</span>
    </div>
    <button type="button" className="retry-button rounded-lg border px-3 py-2" disabled={checking || connection === "offline"}
      onClick={() => void refreshConnection()}>Check connection</button>
  </div>;

  return (
    <main className="dashboard-shell">
      <Startup />
      <a className="skip-link" href="#workspace" onClick={(event) => {
        const workspace = document.getElementById("workspace");
        if (workspace) {
          event.preventDefault();
          workspace.focus();
        }
      }}>Skip to workspace</a>
      <header className="dashboard-header">
        <div className="dashboard-brand">
          {presentation.mascot
            ? <Mascot state={checking ? "working" : connection === "connected" ? "ready" : "offline"} />
            : <img className="brand-mark" src={webBrand.icons.small} width={44} height={44} alt="" />}
          <div>
            <h1>{branding?.display_name ?? webBrand.name}</h1>
          </div>
        </div>
        {cloud && <span className="workspace-environment">Cloud</span>}
        {cloud && hostedWorkspace && <a className="retry-button" href={cloudView ? "/" : "/?view=cloud"}>
          {cloudView ? "Personal workspace" : "Cloud discovery and queue"}
        </a>}
        {connection === "disconnected" && <details>
          <summary>Connection unavailable</summary>
          {diagnostics}
        </details>}
      </header>
      {(connection === "offline" || connection === "reconnecting") && <div className="connection-banner"><WorkspaceNotice tone="warning">
        {connection === "offline" ? "You’re offline. Reconnect to load records or finish actions." : "Reconnecting to your workspace…"}
      </WorkspaceNotice></div>}
      {cloud && hostedWorkspace && !cloudView && workerStatus !== "ready" && <div className="connection-banner">
          <WorkspaceNotice tone="warning">{{
            checking: "Checking the connection to your local workspace.",
            offline: "The Debian worker is offline. Private requests can wait in the queue for up to five minutes.",
            relay: "The worker is connected. The local workspace is still starting, paused, or unavailable.",
            unknown: "Worker status could not be checked. FRIDAY will retry automatically.",
          }[workerStatus]} <a href="/?view=cloud">Open cloud discovery</a></WorkspaceNotice>
        </div>}
      <AppearanceControls target={appearanceTarget} />
      <div id="workspace" tabIndex={-1}>
        <SessionGate sessionTarget={sessionTarget}>{cloud && (!hostedWorkspace || cloudView) ?
          <CloudWorkspace online={connection !== "offline"} appearance={<div ref={setAppearanceTarget} />}
            diagnostics={diagnostics} session={<div ref={setSessionTarget} />} /> :
          <Dashboard appearance={<div ref={setAppearanceTarget} />} diagnostics={diagnostics} session={<div ref={setSessionTarget} />} />}
        </SessionGate>
      </div>
    </main>
  );
}
