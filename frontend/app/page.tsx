"use client";

import { useCallback, useEffect, useState } from "react";
import Dashboard from "./dashboard";
import CloudWorkspace from "./cloud-workspace";
import SessionGate, { apiFetch } from "./session";
import AppearanceControls from "./appearance-controls";
import Mascot from "./mascot";
import Startup from "./startup";
import { presentation, webBrand } from "./web-brand";

type Branding = {
  display_name: string;
  description: string;
};

type ConnectionState = "checking" | "connected" | "disconnected";
const statusLabel = { checking: "Connecting", connected: "Connected", disconnected: "Disconnected" };
const cloud = process.env.NEXT_PUBLIC_FRIDAY_CLOUD === "1";

export default function Home() {
  const [branding, setBranding] = useState<Branding | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [appearanceTarget, setAppearanceTarget] = useState<HTMLDivElement | null>(null);
  const [sessionTarget, setSessionTarget] = useState<HTMLDivElement | null>(null);

  const refreshConnection = useCallback(async () => {
    setConnection("checking");
    try {
      const [healthResponse, brandingResponse] = await Promise.all([
        apiFetch("/api/health"),
        apiFetch("/api/branding"),
      ]);
      if (!healthResponse.ok || !brandingResponse.ok) throw new Error("Connection check failed.");
      const [health, brandingData] = await Promise.all([healthResponse.json(), brandingResponse.json()]);
      if (health?.status !== "ok" || typeof brandingData?.display_name !== "string" ||
        typeof brandingData.description !== "string") throw new Error("Invalid backend response.");
      setBranding(brandingData);
      setConnection("connected");
    } catch {
      setConnection("disconnected");
    }
  }, []);

  useEffect(() => {
    void refreshConnection();
  }, [refreshConnection]);

  const diagnostics = <div className="dashboard-connection">
    <div className="connection-indicator" role="status">
      <span className={`status-dot status-${connection}`} aria-hidden="true" />
      <span>Backend {statusLabel[connection]}</span>
    </div>
    <button type="button" className="retry-button rounded-lg border px-3 py-2" disabled={connection === "checking"}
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
            ? <Mascot state={connection === "checking" ? "working" : connection === "connected" ? "ready" : "offline"} />
            : <img className="brand-mark" src={webBrand.icons.small} width={44} height={44} alt="" />}
          <div>
            <h1>{branding?.display_name ?? webBrand.name}</h1>
            {cloud && branding && <p>{branding.description}</p>}
          </div>
        </div>
        {cloud && <div className="dashboard-connection">
          <div className="connection-indicator" role="status">
            <span className={`status-dot status-${connection}`} aria-hidden="true" />
            <span>Backend {statusLabel[connection]}</span>
          </div>
          {connection === "disconnected" && (
            <button type="button" className="retry-button rounded-lg border px-3 py-2"
              onClick={() => void refreshConnection()}>Retry connection</button>
          )}
          <AppearanceControls />
        </div>}
        {!cloud && connection === "disconnected" && <details>
          <summary>Connection unavailable</summary>
          {diagnostics}
        </details>}
      </header>
      {!cloud && <AppearanceControls target={appearanceTarget} />}
      <div id="workspace" tabIndex={-1}>
        <SessionGate sessionTarget={cloud ? undefined : sessionTarget}>{cloud ? <CloudWorkspace /> :
          <Dashboard appearance={<div ref={setAppearanceTarget} />} diagnostics={diagnostics} session={<div ref={setSessionTarget} />} />}
        </SessionGate>
      </div>
    </main>
  );
}
