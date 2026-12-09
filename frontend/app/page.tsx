"use client";

import { useCallback, useEffect, useState } from "react";
import Dashboard from "./dashboard";
import SessionGate, { apiFetch } from "./session";

type Branding = {
  display_name: string;
  description: string;
};

type ConnectionState = "checking" | "connected" | "disconnected";
const statusLabel = { checking: "Connecting", connected: "Connected", disconnected: "Disconnected" };

export default function Home() {
  const [branding, setBranding] = useState<Branding | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("checking");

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

  return (
    <main className="dashboard-shell">
      <header className="dashboard-header">
        <div className="dashboard-brand">
          <span className="brand-mark" aria-hidden="true" />
          <div>
            <h1>{branding?.display_name ?? "Career workspace"}</h1>
            {branding && <p>{branding.description}</p>}
          </div>
        </div>
        <div className="dashboard-connection">
          <div className="connection-indicator" role="status">
            <span className={`status-dot status-${connection}`} aria-hidden="true" />
            <span>Backend {statusLabel[connection]}</span>
          </div>
          {connection === "disconnected" && (
            <button type="button" className="retry-button rounded-lg border px-3 py-2"
              onClick={() => void refreshConnection()}>Retry connection</button>
          )}
        </div>
      </header>
      <SessionGate>
        <Dashboard />
      </SessionGate>
    </main>
  );
}
