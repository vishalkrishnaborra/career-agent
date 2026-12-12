"use client";

import { Fragment, useEffect, useId, useRef, useState, type ReactNode } from "react";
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

type Destination = {
  id: string;
  label: string;
  owner: string;
  anchors?: string[];
  opener?: string;
};

const groups: { label: string; workspaces: { label: string; pages: Destination[] }[] }[] = [
  { label: "Main", workspaces: [
    { label: "Home", pages: [{ id: "home", label: "Home", owner: "conversation" }] },
    { label: "Conversations", pages: [{ id: "conversations", label: "Conversations", owner: "conversation", anchors: ["conversation"] }] },
  ] },
  { label: "Career", workspaces: [
    { label: "Opportunities", pages: [
      { id: "explore", label: "Explore", owner: "jobs", anchors: ["opportunities", "job-discovery", "ranked-matches", "listing-details", "add-job-source"], opener: "job-discovery" },
      { id: "saved-opportunities", label: "Saved", owner: "jobs", opener: "job-discovery" },
      { id: "search-preferences", label: "Search Preferences", owner: "jobs", opener: "job-discovery" },
    ] },
    { label: "Resume Studio", pages: [
      { id: "master-resume", label: "Master Resume", owner: "templates", anchors: ["resume-templates"] },
      { id: "tailored-resumes", label: "Tailored Resumes", owner: "tailoring", anchors: ["resumes", "resume-tailoring", "resume-drafts", "resume-pdf-review", "career-profile-settings"], opener: "resume-tailoring" },
      { id: "resume-review", label: "Review Queue", owner: "approvals" },
    ] },
    { label: "Applications", pages: [
      { id: "tracker", label: "Tracker", owner: "applications", anchors: ["applications", "application-tracker", "application-preparation", "application-record", "application-preparation-progress"], opener: "applications" },
      { id: "application-review", label: "Review Queue", owner: "applications", anchors: ["application-batches", "application-answer-bank"], opener: "applications" },
      { id: "needs-attention", label: "Needs Attention", owner: "applications", anchors: ["application-intervention"], opener: "applications" },
      { id: "application-history", label: "History", owner: "applications", anchors: ["external-applications"], opener: "applications" },
    ] },
    { label: "Communications", pages: [
      { id: "inbox", label: "Inbox", owner: "applications", anchors: ["recruitment-email"], opener: "applications" },
      { id: "outreach", label: "Outreach", owner: "applications", anchors: ["recruiter-outreach"], opener: "applications" },
      { id: "follow-ups", label: "Follow-ups", owner: "applications", opener: "applications" },
      { id: "interviews", label: "Interviews", owner: "applications", anchors: ["interviews-and-deadlines"], opener: "applications" },
    ] },
    { label: "Career Intelligence", pages: [
      { id: "career-overview", label: "Overview", owner: "workflows", anchors: ["career-workflows", "career-practice"], opener: "workflows" },
      { id: "skill-gaps", label: "Skill Gaps", owner: "workflows", anchors: ["career-guidance"], opener: "workflows" },
      { id: "learning-roadmap", label: "Learning Roadmap", owner: "workflows", anchors: ["adaptive-learning"], opener: "workflows" },
      { id: "performance", label: "Performance", owner: "workflows", anchors: ["analytics"], opener: "workflows" },
    ] },
  ] },
  { label: "System", workspaces: [
    { label: "Agent Activity", pages: [
      { id: "live-activity", label: "Live Activity", owner: "workflows", anchors: ["workflow-executions"] },
      { id: "agent-workflows", label: "Workflows", owner: "workflows", anchors: ["automation", "workflows", "prepare-documents", "workflow-approvals"], opener: "workflows" },
      { id: "agent-history", label: "History", owner: "workflows", anchors: ["workflow-history"], opener: "workflows" },
      { id: "diagnostics", label: "Diagnostics", owner: "diagnostics" },
    ] },
    { label: "Knowledge", pages: [
      { id: "knowledge-profile", label: "Profile", owner: "profile", anchors: ["profile-library", "profile", "profile-private"] },
      { id: "knowledge-documents", label: "Documents", owner: "documents", anchors: ["documents"] },
      { id: "knowledge-skills", label: "Skills", owner: "knowledge", anchors: ["knowledge"] },
      { id: "knowledge-memory", label: "Memory", owner: "workflows", anchors: ["agent-memory"], opener: "workflows" },
    ] },
    { label: "Settings", pages: [
      { id: "general", label: "General", owner: "general", anchors: ["settings", "settings-directory", "onboarding", "activation-checklist"] },
      { id: "appearance", label: "Appearance", owner: "appearance" },
      { id: "providers", label: "AI Providers", owner: "providers", anchors: ["ai-settings"] },
      { id: "automation-settings", label: "Automation", owner: "workflows", anchors: ["scheduler"], opener: "workflows" },
      { id: "integrations", label: "Integrations", owner: "general", anchors: ["integration-readiness"] },
      { id: "security", label: "Security", owner: "workflows", anchors: ["workflow-permissions", "dashboard-session"], opener: "workflows" },
    ] },
  ] },
];

const pages = groups.flatMap((group) => group.workspaces.flatMap((workspace) => workspace.pages));
const activityPages = groups.flatMap((group) => group.workspaces).find((workspace) => workspace.label === "Agent Activity")!.pages;
const workspaceNames = new Map(groups.flatMap((group) => group.workspaces.flatMap((workspace) =>
  workspace.pages.length > 1 ? workspace.pages.map((page) => [page.id, workspace.label] as const) : [])));
const approvals: Destination = { id: "approval-center", label: "Approval center", owner: "approvals", anchors: ["reviews"] };
const briefings: Destination = { id: "briefing-details", label: "Briefings and notifications", owner: "briefings",
  anchors: ["overview", "briefings", "briefing-preferences"] };
const routes = new Map([...pages, approvals, briefings].flatMap((page) =>
  [page.id, ...page.anchors ?? []].map((id) => [id, page] as const)));

function Navigation({ current, onNavigate }: { current: string; onNavigate?: (event: React.MouseEvent<HTMLAnchorElement>) => void }) {
  const nav = useRef<HTMLElement>(null);
  const accordion = useId();
  useEffect(() => {
    for (let node = nav.current?.querySelector('[aria-current="page"]')?.parentElement; node && node !== nav.current; node = node.parentElement) {
      if (node instanceof HTMLDetailsElement) node.open = true;
    }
  }, [current]);
  function link(page: Destination) {
    return <a key={page.id} href={"#" + page.id} aria-current={current === page.id ? "page" : undefined} onClick={onNavigate}>{page.label}</a>;
  }
  return <nav ref={nav} className="dashboard-nav" aria-label="Workspaces">
    {groups.map(({ label, workspaces }) => <Fragment key={label}><details className="nav-group" open>
      <summary>{label}</summary>
      {workspaces.map(({ label: name, pages: entries }) => entries.length === 1 ? link(entries[0]) :
        <details key={name} className="nav-workspace" name={accordion}>
          <summary>{name}</summary>
          <div>{entries.map(link)}</div>
        </details>)}
    </details>{label === "Main" && <div className="nav-approvals">{link(approvals)}</div>}</Fragment>)}
  </nav>;
}

export default function Dashboard({ appearance, diagnostics, session }: { appearance: ReactNode; diagnostics: ReactNode; session?: ReactNode }) {
  const [fragment, setFragment] = useState("");
  const [views, setViews] = useState<Record<string, string>>({});
  const active = routes.get(fragment) ?? pages[0];
  const content = useRef<HTMLDivElement>(null);
  const drawer = useRef<HTMLDialogElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    const sync = () => {
      const hash = window.location.hash.slice(1);
      const destination = routes.get(hash);
      setFragment(hash);
      if (destination) setViews((previous) => ({ ...previous, [destination.owner]: destination.id }));
    };
    sync();
    window.addEventListener("hashchange", sync);
    const desktop = window.matchMedia("(min-width: 52rem)");
    const resize = () => { if (desktop.matches) drawer.current?.close(); };
    desktop.addEventListener("change", resize);
    return () => {
      window.removeEventListener("hashchange", sync);
      desktop.removeEventListener("change", resize);
    };
  }, []);

  useEffect(() => {
    const panel = content.current;
    if (!panel || !fragment || !routes.has(fragment)) return;

    function focusTarget(target: HTMLElement) {
      for (let node: HTMLElement | null = target; node && node !== panel; node = node.parentElement) {
        if (node instanceof HTMLDetailsElement) node.open = true;
      }
      if (!target.hasAttribute("tabindex")) target.tabIndex = -1;
      target.focus({ preventScroll: true });
      if (target.id === "destination-heading") window.scrollTo(0, 0);
      else target.scrollIntoView({ block: "start" });
    }

    function findTarget(id: string) {
      const target = document.getElementById(id);
      return target && panel?.contains(target) && !target.closest("[hidden]") ? target : null;
    }

    const heading = findTarget("destination-heading");
    const target = fragment === active.id ? heading : findTarget(fragment);
    if (target) focusTarget(target);
    else if (heading) focusTarget(heading);

    // Only activate the existing read-only opener for this destination.
    const opener = active.opener && findTarget(active.opener)?.querySelector<HTMLButtonElement>("[data-open-workspace]");
    if (opener && !opener.disabled) opener.click();
    if (target || fragment === active.id) return;
    const observer = new MutationObserver(() => {
      const next = findTarget(fragment);
      if (next) { observer.disconnect(); focusTarget(next); }
    });
    observer.observe(panel, { childList: true, subtree: true });
    const limit = window.setTimeout(() => observer.disconnect(), 5000);
    return () => { observer.disconnect(); window.clearTimeout(limit); };
  }, [active, fragment]);

  return <div className="dashboard-grid">
    <div className="desktop-navigation"><Navigation current={active.id} /></div>
    <div className="mobile-navigation">
      <button type="button" className="retry-button nav-toggle" aria-haspopup="dialog" aria-expanded={drawerOpen} onClick={() => {
        drawer.current?.showModal();
        setDrawerOpen(true);
      }}>Menu</button>
      <dialog className="workspace-drawer" ref={drawer} aria-label="Workspace navigation" onClose={() => setDrawerOpen(false)}
        onClick={(event) => { if (event.target === event.currentTarget) drawer.current?.close(); }}>
        <div className="drawer-content">
          <button type="button" className="retry-button nav-toggle" onClick={() => drawer.current?.close()} autoFocus>Close menu</button>
          <Navigation current={active.id} onNavigate={(event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            drawer.current?.close();
            if (event.currentTarget.hash === window.location.hash) document.getElementById("destination-heading")?.focus();
          }} />
        </div>
      </dialog>
    </div>
    <div className="dashboard-content" ref={content}>
      {workspaceNames.has(active.id) && <p className="destination-workspace">{workspaceNames.get(active.id)}</p>}
      <h2 tabIndex={-1} id="destination-heading" className={active.owner === "conversation" ? "sr-only" : "workspace-title"}>{active.label}</h2>
      {activityPages.includes(active) && <nav className="activity-tabs" aria-label="Agent Activity views">
        {activityPages.map((page) => <a key={page.id} href={"#" + page.id} aria-current={active.id === page.id ? "page" : undefined}>{page.label}</a>)}
      </nav>}
      <div hidden={active.owner !== "conversation"}>
        <ConversationPanel activeWorkspace={active.owner === "conversation"} home={active.id === "home"} />
      </div>
      <div hidden={active.owner !== "briefings"}><BriefingSection /></div>
      <div hidden={active.owner !== "jobs"}><JobDiscoverySection view={views.jobs ?? "explore"} /></div>
      <div hidden={active.owner !== "templates"}><ResumeTemplateSection /></div>
      <div hidden={active.owner !== "tailoring"}><ResumeTailoringSection /></div>
      <div hidden={active.owner !== "applications"}><ApplicationSection view={views.applications ?? "tracker"} /></div>
      <div hidden={active.owner !== "workflows"}>
        <div hidden={active.id !== "security"}>{session}</div>
        <WorkflowsSection view={views.workflows ?? "agent-workflows"} active={active.owner === "workflows"} />
      </div>
      <div hidden={active.owner !== "approvals"}>
        <ApprovalCenter active={active.owner === "approvals"} resumeOnly={active.id === "resume-review"} />
      </div>
      <div hidden={active.owner !== "profile"}><ProfileSection /></div>
      <div hidden={active.owner !== "documents"}><DocumentsSection /></div>
      <div hidden={active.owner !== "knowledge"}><KnowledgeSection /></div>
      <div hidden={active.owner !== "general"}>
        <SettingsDirectory active={active.owner === "general"} integrationsOnly={active.id === "integrations"} />
        <div hidden={active.id === "integrations"}><OnboardingSection /></div>
      </div>
      <div hidden={active.owner !== "providers"}><AISettingsSection /></div>
      <div hidden={active.owner !== "appearance"}>{appearance}</div>
      <div hidden={active.owner !== "diagnostics"}>{diagnostics}</div>
    </div>
  </div>;
}
