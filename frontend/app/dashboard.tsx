"use client";

import { useEffect, useRef, useState } from "react";

import AISettingsSection from "./ai-settings-section";
import ApplicationSection from "./application-section";
import BriefingSection from "./briefing-section";
import ConversationPanel from "./conversation-panel";
import DocumentsSection from "./documents-section";
import JobDiscoverySection from "./job-discovery-section";
import KnowledgeSection from "./knowledge-section";
import OnboardingSection from "./onboarding-section";
import ProfileSection from "./profile-section";
import ResumeTailoringSection from "./resume-tailoring-section";
import ResumeTemplateSection from "./resume-template-section";
import WorkflowsSection from "./workflows-section";
import { ApprovalCenter, SettingsDirectory } from "./setup-workspace";

const workspaces = [
  { id: "conversation", label: "Conversation", links: [["conversation", "Conversation"]],
    content: <ConversationPanel /> },
  { id: "overview", label: "Overview", links: [["briefings", "Briefings and notifications"]],
    content: <BriefingSection /> },
  { id: "opportunities", label: "Opportunities", links: [["job-discovery", "Job discovery"], ["ranked-matches", "Ranked matches"]],
    content: <JobDiscoverySection /> },
  { id: "resumes", label: "Resumes", links: [["resume-tailoring", "Resume preparation"], ["resume-templates", "Templates"]],
    content: <><ResumeTailoringSection /><ResumeTemplateSection /></> },
  { id: "application-tracker", label: "Application tracker",
    links: [["applications", "Applications"], ["application-batches", "Batch queue"], ["application-answer-bank", "Answer bank"],
      ["recruitment-email", "Recruitment email"], ["recruiter-outreach", "Outreach"], ["interviews-and-deadlines", "Interviews and deadlines"]],
    content: <ApplicationSection /> },
  { id: "automation", label: "Workflows and insights",
    links: [["workflows", "Workflows"], ["workflow-approvals", "Approvals"], ["workflow-history", "Execution history"], ["scheduler", "Scheduler"],
      ["analytics", "Outcome analytics"], ["career-guidance", "Skill gaps"], ["career-workflows", "Career reviews"],
      ["agent-memory", "Agent memory"], ["adaptive-learning", "Adaptive learning"]],
    content: <WorkflowsSection /> },
  { id: "reviews", label: "Approvals", links: [["approval-center", "Approval center"]],
    content: null },
  { id: "profile-library", label: "Profile and evidence",
    links: [["profile", "Profile"], ["documents", "Documents"], ["knowledge", "Knowledge base"]],
    content: <><ProfileSection /><DocumentsSection /><KnowledgeSection /></> },
  { id: "settings", label: "Settings", links: [["settings-directory", "Settings"], ["onboarding", "Guided onboarding"], ["ai-settings", "AI provider settings"]],
    content: <><OnboardingSection /><AISettingsSection /></> },
] as const;

const overviewActions = [
  ["ranked-matches", "Review job matches", "Filter listings and add suitable roles to your shortlist."],
  ["resume-tailoring", "Prepare a resume", "Tailor documents for a shortlisted job and review the exact version."],
  ["applications", "Review applications", "Open your records, unresolved questions, and submission status."],
  ["approval-center", "Review approvals", "Inspect the exact scope of pending actions."],
] as const;

const workspaceIcons: Record<string, string> = {
  conversation: "M3 4h18v13H9l-5 4v-4H3z M7 9h10M7 12h7",
  overview: "M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z",
  opportunities: "M3 7h18v13H3z M9 7V4h6v3 M3 12h18 M10 12v2h4v-2",
  resumes: "M6 3h8l4 4v14H6z M14 3v5h4 M9 12h6 M9 16h6",
  "application-tracker": "M4 4h16v16H4z M9 7v10 M15 7v7",
  automation: "M3 12h4l3-6 4 12 3-6h4",
  reviews: "M12 3l8 3v5c0 5-3 8-8 10-5-2-8-5-8-10V6z M8 12l3 3 5-5",
  "profile-library": "M5 4h14v16H5z M15 16c0-4-6-4-6 0 M14 9a2 2 0 1 0-4 0 2 2 0 0 0 4 0",
  settings: "M4 7h16M4 12h16M4 17h16 M9 5v4 M15 10v4 M11 15v4",
};

const parentAnchors = new Map([
  ["add-job-source", "job-discovery"],
  ["application-preparation", "applications"],
  ["application-preparation-progress", "applications"],
  ["application-intervention", "applications"],
  ["application-record", "applications"],
  ["resume-pdf-review", "resume-tailoring"],
  ["career-practice", "career-workflows"],
  ["listing-details", "ranked-matches"],
  ["prepare-documents", "workflows"],
  ["profile-private", "profile"],
  ["resume-drafts", "resume-tailoring"],
  ["workflow-executions", "workflows"],
  ["workflow-permissions", "workflows"],
  ["career-profile-settings", "resume-tailoring"],
  ["briefing-preferences", "briefings"],
  ["activation-checklist", "settings-directory"],
  ["integration-readiness", "settings-directory"],
]);

type Workspace = (typeof workspaces)[number];

export default function Dashboard() {
  const [fragment, setFragment] = useState("");
  const active = workspaces.find(({ id, links }) => id === fragment ||
    links.some(([anchor]) => anchor === fragment || anchor === parentAnchors.get(fragment))) ?? workspaces[0];
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const sync = () => setFragment(window.location.hash.slice(1));
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  useEffect(() => {
    if (!fragment || !container.current) return;
    const panel = container.current;
    const direct = active.links.some(([target]) => target === fragment);
    const nested = direct ? fragment : parentAnchors.get(fragment);
    const root = active.links[0][0];

    function focusTarget(target: HTMLElement) {
      for (let node: HTMLElement | null = target; node && node !== panel; node = node.parentElement) {
        if (node instanceof HTMLDetailsElement) node.open = true;
      }
      if (!target.hasAttribute("tabindex")) target.tabIndex = -1;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    }

    function findTarget() {
      const target = document.getElementById(fragment);
      return target && panel.contains(target) ? target : null;
    }

    const initialTarget = findTarget();
    if (initialTarget) {
      focusTarget(initialTarget);
      return;
    }

    if (!nested) return;
    const opener = panel.querySelector<HTMLButtonElement>(`#${root} [data-open-workspace]`);
    if (!opener) {
      const fallback = document.getElementById(nested) ?? document.getElementById(root);
      if (fallback && panel.contains(fallback)) focusTarget(fallback);
      return;
    }

    // Deep links can open a workspace's existing read-only view. Leave action buttons to the user.
    const observer = new MutationObserver(() => {
      const target = findTarget();
      if (target) {
        observer.disconnect();
        focusTarget(target);
      }
    });
    observer.observe(panel, { childList: true, subtree: true });
    if (!opener.disabled) opener.click();
    const limit = window.setTimeout(() => {
      observer.disconnect();
      const fallback = document.getElementById(nested) ?? document.getElementById(root);
      if (fallback && panel.contains(fallback) && !panel.contains(document.activeElement)) focusTarget(fallback);
    }, 5000);
    return () => {
      observer.disconnect();
      window.clearTimeout(limit);
    };
  }, [active, fragment]);

  return (
    <div className="dashboard-grid">
      <div className="mobile-workspace-nav">
        <label htmlFor="mobile-workspace">Workspace</label>
        <select id="mobile-workspace" className="profile-input" value={active.id} onChange={(event) => {
          window.location.hash = event.target.value;
        }}>
          {workspaces.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.label}</option>)}
        </select>
      </div>
      <nav className="dashboard-nav" aria-label="Dashboard workspaces">
        {workspaces.map((workspace) => (
          <a key={workspace.id} href={`#${workspace.id}`}
            aria-current={active.id === workspace.id ? "page" : undefined}>
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
              <path d={workspaceIcons[workspace.id]} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {workspace.label}
          </a>
        ))}
      </nav>
      <div className="dashboard-content" ref={container}>
        {workspaces.map((workspace) => (
          <WorkspacePanel key={workspace.id} workspace={workspace}
            active={workspace.id === active.id} fragment={fragment} />
        ))}
      </div>
    </div>
  );
}

function WorkspacePanel({ workspace, active, fragment }: { workspace: Workspace; active: boolean; fragment: string }) {
  return (
    <section id={workspace.id} hidden={!active} className="dashboard-workspace" aria-labelledby={`${workspace.id}-heading`}>
      <h2 id={`${workspace.id}-heading`} className={workspace.id === "reviews" || workspace.id === "settings" ? "sr-only" : "workspace-title"}>
        {workspace.label}
      </h2>
      {workspace.links.length > 1 && (
        <nav className="dashboard-section-nav" aria-label={`${workspace.label} sections`}>
          {workspace.links.map(([target, label]) => (
            <a href={`#${target}`} key={target}
              aria-current={fragment === target || parentAnchors.get(fragment) === target ? "location" : undefined}>{label}</a>
          ))}
        </nav>
      )}
      {workspace.id === "overview" && (
        <ul className="dashboard-actions" aria-label="Common tasks">
          {overviewActions.map(([target, label, description]) => (
            <li key={target}><a href={`#${target}`}>
              <span>{label}</span>
              <p>{description}</p>
            </a></li>
          ))}
        </ul>
      )}
      {workspace.id === "settings" && active && <SettingsDirectory />}
      {workspace.id === "reviews" && active && <ApprovalCenter />}
      {workspace.content}
    </section>
  );
}
