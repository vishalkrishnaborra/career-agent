import type { Audit, GoalProgress } from "./execution-controls";

export const agentLabels = {
  job_discovery: "Job Discovery Agent",
  job_evaluation: "Job Evaluation Agent",
  resume_tailoring: "Resume Tailoring Agent",
  application: "Application Agent",
  communication: "Communication Agent",
  career_intelligence: "Career Intelligence Agent",
};

export type Agent = keyof typeof agentLabels;
export type ActivityState = "idle" | "running" | "waiting" | "approval" | "completed" | "failed";
type ToolRecord = { tool: string; status: string | null; at: string };
export type AgentActivity = { state: ActivityState; tools: ToolRecord[] };

export const activityLabels: Record<ActivityState, string> = {
  idle: "Idle", running: "Running", waiting: "Waiting", approval: "Approval required",
  completed: "Completed", failed: "Failed",
};

// The journal comes newest-first. Clear open tool calls at an attempt boundary.
export function specialistActivity(
  agent: Agent, events: Audit[], status: string | undefined, planned: boolean, pendingApproval: boolean,
  progress: GoalProgress[] = [],
): AgentActivity {
  const tools = new Map<string, ToolRecord>();
  for (const event of [...events].reverse()) {
    if (["started", "resumed", "lease_recovered"].includes(event.event)) {
      for (const [name, record] of tools) {
        if (record.status === null) tools.delete(name);
      }
    }
    if (event.agent !== agent || !event.tool) continue;
    if (event.event === "tool_started") tools.set(event.tool, { tool: event.tool, status: null, at: event.at });
    if (event.event === "tool_finished") {
      tools.set(event.tool, { tool: event.tool, status: event.tool_status ?? "unreported", at: event.at });
    }
  }

  // The local AI goal records its outcome in the task checkpoint.
  const semantic = tools.get("review_job_evidence");
  const semanticStatus = progress.find((step) => step.task === "semantic")?.status;
  if (semantic && semantic.status === null && semanticStatus && semanticStatus !== "running") {
    semantic.status = semanticStatus === "completed" ? "succeeded" : semanticStatus;
  }

  const records = [...tools.values()].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  const open = records.some((tool) => tool.status === null);
  const failed = records.some((tool) => tool.status !== null && !["succeeded", "skipped", "unreported"].includes(tool.status));
  const succeeded = records.some((tool) => tool.status === "succeeded");
  let state: ActivityState = "idle";

  if (status === "running" && open) state = "running";
  else if (status === "awaiting_approval" && pendingApproval && planned) state = "approval";
  else if (failed) state = "failed";
  else if (!open && succeeded) state = "completed";
  else if (planned && ["running", "interrupted", "awaiting_approval"].includes(status ?? "")) state = "waiting";
  return { state, tools: records };
}

export function executionEvents(events: Audit[]) {
  const timeline: Audit[] = [];
  let previousCheckpoint: string | undefined;
  for (const event of [...events].reverse()) {
    if (event.event === "checkpoint" && !event.issue) {
      const checkpoint = JSON.stringify([event.stage, event.status, event.agents ?? []]);
      if (checkpoint === previousCheckpoint) continue;
      previousCheckpoint = checkpoint;
    } else if (event.event === "started" || event.event === "resumed" || event.event === "lease_recovered" || event.issue) {
      previousCheckpoint = undefined;
    }
    timeline.push(event);
  }
  return timeline;
}
