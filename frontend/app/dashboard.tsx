"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState, type ReactNode } from "react";
import WorkspaceShell, { useWorkspaceFragment, WorkspaceNotice } from "./workspace-shell";
import ApplicationSection from "./application-section";
import ConversationPanel from "./conversation-panel";
import JobDiscoverySection from "./job-discovery-section";
import ResumeTailoringSection from "./resume-tailoring-section";
import ResumeTemplateSection from "./resume-template-section";
import WorkflowsSection from "./workflows-section";
import { ApprovalCenter, SettingsDirectory } from "./setup-workspace";

function openingSection() { return <WorkspaceNotice>Loading workspace…</WorkspaceNotice>; }
const AISettingsSection = dynamic(() => import("./ai-settings-section"), { loading: openingSection });
const BriefingSection = dynamic(() => import("./briefing-section"), { loading: openingSection });
const DocumentsSection = dynamic(() => import("./documents-section"), { loading: openingSection });
const KnowledgeSection = dynamic(() => import("./knowledge-section"), { loading: openingSection });
const OnboardingSection = dynamic(() => import("./onboarding-section"), { loading: openingSection });
const ProfileSection = dynamic(() => import("./profile-section"), { loading: openingSection });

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

export default function Dashboard({ appearance, diagnostics, session }: { appearance: ReactNode; diagnostics: ReactNode; session?: ReactNode }) {
  const fragment = useWorkspaceFragment();
  const [views, setViews] = useState<Record<string, string>>({});
  const active = routes.get(fragment) ?? pages[0];
  const content = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setViews((previous) => previous[active.owner] === active.id ? previous : { ...previous, [active.owner]: active.id, ...(active.id === "general" ? { onboarding: active.id } : {}) });
  }, [active]);

  function visited(owner: string) { return active.owner === owner || Boolean(views[owner]); }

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

  return <WorkspaceShell groups={groups} quickLink={approvals} current={active.id} context={workspaceNames.get(active.id)}
    title={active.label} hideTitle={active.owner === "conversation"} contentRef={content}>
      {activityPages.includes(active) && <nav className="activity-tabs" aria-label="Agent Activity views">
        {activityPages.map((page) => <a key={page.id} href={"#" + page.id} aria-current={active.id === page.id ? "page" : undefined}>{page.label}</a>)}
      </nav>}
      <div hidden={active.owner !== "conversation"}>
        <ConversationPanel activeWorkspace={active.owner === "conversation"} home={active.id === "home"} />
      </div>
      <div hidden={active.owner !== "briefings"}>{visited("briefings") && <BriefingSection />}</div>
      <div hidden={active.owner !== "jobs"}><JobDiscoverySection view={active.owner === "jobs" ? active.id : views.jobs ?? "explore"} /></div>
      <div hidden={active.owner !== "templates"}><ResumeTemplateSection /></div>
      <div hidden={active.owner !== "tailoring"}><ResumeTailoringSection /></div>
      <div hidden={active.owner !== "applications"}><ApplicationSection view={active.owner === "applications" ? active.id : views.applications ?? "tracker"} /></div>
      <div hidden={active.owner !== "workflows"}>
        <div hidden={active.id !== "security"}>{session}</div>
        <WorkflowsSection view={active.owner === "workflows" ? active.id : views.workflows ?? "agent-workflows"} active={active.owner === "workflows"} />
      </div>
      <div hidden={active.owner !== "approvals"}>
        <ApprovalCenter active={active.owner === "approvals"} resumeOnly={active.id === "resume-review"} />
      </div>
      <div hidden={active.owner !== "profile"}>{visited("profile") && <ProfileSection />}</div>
      <div hidden={active.owner !== "documents"}>{visited("documents") && <DocumentsSection />}</div>
      <div hidden={active.owner !== "knowledge"}>{visited("knowledge") && <KnowledgeSection />}</div>
      <div hidden={active.owner !== "general"}>
        <SettingsDirectory active={active.owner === "general"} integrationsOnly={active.id === "integrations"} />
        <div hidden={active.id === "integrations"}>{(active.id === "general" || visited("onboarding")) && <OnboardingSection />}</div>
      </div>
      <div hidden={active.owner !== "providers"}>{visited("providers") && <AISettingsSection />}</div>
      <div hidden={active.owner !== "appearance"}>{appearance}</div>
      <div hidden={active.owner !== "diagnostics"}>{diagnostics}</div>
  </WorkspaceShell>;
}
