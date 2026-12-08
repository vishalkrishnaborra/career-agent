"use client";

import BriefingSection from "./briefing-section";

import { useCallback, useEffect, useState } from "react";
import ProfileSection from "./profile-section";
import DocumentsSection from "./documents-section";
import KnowledgeSection from "./knowledge-section";
import OnboardingSection from "./onboarding-section";
import AISettingsSection from "./ai-settings-section";
import WorkflowsSection from "./workflows-section";
import JobDiscoverySection from "./job-discovery-section";
import ResumeTemplateSection from "./resume-template-section";
import ResumeTailoringSection from "./resume-tailoring-section";
import ApplicationSection from "./application-section";

type Branding = {
  display_name: string;
  description: string;
};

type ConnectionState = "checking" | "connected" | "disconnected";

const configuredBackendUrl = process.env.NEXT_PUBLIC_BACKEND_URL?.trim();
const backendUrl = (
  configuredBackendUrl || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

function isBranding(value: unknown): value is Branding {
  if (typeof value !== "object" || value === null) {
    return false;
  }

  const branding = value as Record<string, unknown>;
  return (
    typeof branding.display_name === "string" &&
    typeof branding.description === "string"
  );
}

export default function Home() {
  const [branding, setBranding] = useState<Branding | null>(null);
  const [connection, setConnection] =
    useState<ConnectionState>("checking");

  const refreshConnection = useCallback(async () => {
    setConnection("checking");

    try {
      const [healthResponse, brandingResponse] = await Promise.all([
        fetch(`${backendUrl}/api/health`, { cache: "no-store" }),
        fetch(`${backendUrl}/api/branding`, { cache: "no-store" }),
      ]);

      if (!healthResponse.ok || !brandingResponse.ok) {
        throw new Error("Backend request failed.");
      }

      const [health, brandingData]: [unknown, unknown] = await Promise.all([
        healthResponse.json(),
        brandingResponse.json(),
      ]);

      if (
        typeof health !== "object" ||
        health === null ||
        !("status" in health) ||
        health.status !== "ok" ||
        !isBranding(brandingData)
      ) {
        throw new Error("Backend response was invalid.");
      }

      setBranding(brandingData);
      setConnection("connected");
    } catch {
      setBranding(null);
      setConnection("disconnected");
    }
  }, []);

  useEffect(() => {
    void refreshConnection();
  }, [refreshConnection]);

  const statusLabel = {
    checking: "Connecting",
    connected: "Connected",
    disconnected: "Disconnected",
  }[connection];

  return (
    <main className="min-h-screen px-6 py-10 md:px-12 md:py-14">
      <div className="mx-auto w-full max-w-5xl">
        <header className="flex flex-wrap items-center justify-between gap-5">
          <div className="flex items-center gap-3">
            <span className="brand-mark" aria-hidden="true" />
            <span className="eyebrow">Personal career workspace</span>
          </div>
          <div className="connection-indicator" aria-live="polite">
            <span
              className={`status-dot status-${connection}`}
              aria-hidden="true"
            />
            <span>Backend {statusLabel}</span>
          </div>
          <nav className="flex flex-wrap gap-2">
            <a className="profile-link rounded-lg border px-4 py-2" href="#job-discovery">
              Jobs
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#resume-templates">
              Templates
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#resume-tailoring">
              Resume preparation
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#applications">Applications</a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#workflows">
              Workflows
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#ai-settings">
              AI settings
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#profile">
              Profile
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#documents">
              Documents
            </a>
            <a className="profile-link rounded-lg border px-4 py-2" href="#knowledge">
              Knowledge
            </a>
          </nav>
        </header>

        <section className="hero-panel mt-16 rounded-2xl border p-8 md:mt-24 md:p-14">
          <p className="eyebrow accent-text">Career intelligence system</p>
          <h1 className="mt-5 text-4xl font-medium tracking-tight md:text-6xl">
            {branding?.display_name ?? "Workspace"}
          </h1>
          <p className="description mt-5 max-w-2xl text-lg leading-8">
            {branding?.description ??
              "Connect to the local backend to load workspace branding."}
          </p>
          {connection === "disconnected" && (
            <div className="mt-7 flex flex-wrap items-center gap-4">
              <p className="supporting-text">
                The backend is unavailable. No live workspace data is shown.
              </p>
              <button
                className="retry-button rounded-lg border px-4 py-2"
                onClick={() => void refreshConnection()}
                type="button"
              >
                Retry connection
              </button>
            </div>
          )}
        </section>

        <section
          aria-label="Workspace overview"
          className="mt-5 grid gap-4 md:grid-cols-2"
        >
          <article className="info-panel rounded-2xl border p-6 md:p-8">
            <p className="eyebrow">Development phase</p>
            <h2 className="mt-5 text-xl font-medium">M4.2 · Job-specific resume preparation</h2>
            <p className="supporting-text mt-3">
              Tailor content for shortlisted jobs, compare changes, and review exact resume versions.
            </p>
          </article>
          <article className="info-panel rounded-2xl border p-6 md:p-8">
            <p className="eyebrow">System scope</p>
            <h2 className="mt-5 text-xl font-medium">
              Job discovery and manual import
            </h2>
            <p className="supporting-text mt-3">
              Search restricted job platforms in your browser and save listings you want to review.
            </p>
          </article>
        </section>

        <BriefingSection backendUrl={backendUrl} />
        <JobDiscoverySection backendUrl={backendUrl} />
        <ResumeTemplateSection backendUrl={backendUrl} />
        <ResumeTailoringSection backendUrl={backendUrl} />
        <ApplicationSection backendUrl={backendUrl} />
        <WorkflowsSection backendUrl={backendUrl} />
        <AISettingsSection backendUrl={backendUrl} />
        <OnboardingSection backendUrl={backendUrl} />
        <ProfileSection backendUrl={backendUrl} />
        <DocumentsSection backendUrl={backendUrl} />
        <KnowledgeSection backendUrl={backendUrl} />

        <footer className="supporting-text mt-10 border-t pt-5">
          Local development · Profile data stays on this device
        </footer>
      </div>
    </main>
  );
}
