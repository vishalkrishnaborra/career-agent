"use client";

import { useState, type CSSProperties } from "react";
import { activityLabels, agentLabels, executionEvents, specialistActivity, type Agent } from "./activity-model";
import { GoalPlan, type Audit, type GoalProgress, type GoalStep } from "./execution-controls";
import Mascot from "./mascot";
import { presentation, webBrand } from "./web-brand";

const placements = [
  ["job_discovery", 25, 16], ["job_evaluation", 75, 16],
  ["resume_tailoring", 17, 50], ["application", 83, 50],
  ["communication", 25, 84], ["career_intelligence", 75, 84],
] as const satisfies readonly (readonly [Agent, number, number])[];

const workflowStates: Record<string, string> = {
  running: "Running", interrupted: "Paused", awaiting_approval: "Awaiting approval",
  completed: "Completed", cancelled: "Cancelled", failed: "Failed", timed_out: "Timed out",
};
const eventNames: Record<string, string> = {
  started: "Workflow started", resumed: "Workflow resumed", checkpoint: "Checkpoint saved",
  lease_recovered: "Interrupted execution recovered", tool_started: "Tool started", tool_finished: "Tool finished",
  approval: "Approval updated", provider_dispatched: "Model request dispatched", provider_result: "Model response recorded",
};
const readable = (value: string) => value.replaceAll("_", " ");
const shortName = (agent: Agent) => agentLabels[agent].replace(/ Agent$/, "");
const atTime = (value: string) => new Date(value).toLocaleTimeString();

type Snapshot = {
  status: string;
  stage: string;
  completed_stages: string[];
  updated_at: string;
  retry_after: string | null;
  plan: { delegates: Agent[]; goal_steps?: GoalStep[] } | null;
  goal_progress?: GoalProgress[];
};

type Props = {
  run?: Snapshot;
  events: Audit[];
  pendingApproval: boolean;
  stale: boolean;
  loaded: boolean;
  describeTool: (id: string) => string;
  describeIssue: (id: string) => string;
};

function EventList({ events, describeTool, describeIssue }: Pick<Props, "events" | "describeTool" | "describeIssue">) {
  return <ol className="agent-event-list">
    {events.map((event, index) => <li key={event.at + index}>
      <time dateTime={event.at}>{atTime(event.at)}</time>
      <div>
        <p>{eventNames[event.event] ?? readable(event.event)}
          {event.tool && <> · {describeTool(event.tool)}</>}
          {event.tool_status && <> · {readable(event.tool_status)}</>}
          {event.approval && <> · {readable(event.approval)}</>}
        </p>
        {(event.agent || event.stage || event.status || event.issue) && <p className="supporting-text">
          {[event.agent && (agentLabels[event.agent as Agent] ?? readable(event.agent)), event.stage && readable(event.stage),
            event.status && (workflowStates[event.status] ?? readable(event.status)), event.issue && describeIssue(event.issue)].filter(Boolean).join(" · ")}
        </p>}
      </div>
    </li>)}
  </ol>;
}

export default function AgentActivityView({ run, events, pendingApproval, stale, loaded, describeTool, describeIssue }: Props) {
  const [selection, setSelection] = useState<Agent | "supervisor">("supervisor");
  const graph = placements.map(([id, x, y]) => ({
    id, x, y, ...specialistActivity(id, events, run?.status, run?.plan?.delegates.includes(id) ?? false, pendingApproval, run?.goal_progress),
  }));
  const chosen = graph.find((node) => node.id === selection);
  const timeline = executionEvents(events).reverse();
  const supervisorStatus = run ? (workflowStates[run.status] ?? readable(run.status)) : loaded ? "Idle" : "Loading";
  const ended = run && ["completed", "failed", "timed_out", "cancelled"].includes(run.status);
  const mascot = run?.status === "running" && !stale ? "working" : run?.status === "completed" ? "ready" : "idle";

  return <div className="agent-activity">
    {stale && <p className="agent-stale" role="status">Live updates are unavailable. Showing the last recorded state.</p>}
    <div className="agent-activity-layout">
      <div className="agent-network" role="group" aria-label="Supervisor and six specialists"
        data-agent-motion={presentation.agentAnimation && !stale ? "on" : "off"}>
        <svg className="agent-connections" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          {graph.map(({ id, x, y, state }) => <line key={id} x1="50" y1="50" x2={x} y2={y}
            vectorEffect="non-scaling-stroke" data-state={state} />)}
        </svg>
        <button type="button" className="agent-node agent-supervisor" aria-pressed={selection === "supervisor"} onClick={() => setSelection("supervisor")}>
          <Mascot state={mascot} />
          <strong>{webBrand.shortName}</strong>
          <span>{supervisorStatus}</span>
        </button>
        {graph.map(({ id, x, y, state }) => <button key={id} type="button" className="agent-node"
          style={{ "--agent-x": x + "%", "--agent-y": y + "%" } as CSSProperties} data-state={state}
          aria-pressed={selection === id} onClick={() => setSelection(id)}>
          <strong>{shortName(id)}</strong><span>{!run && !loaded ? "Loading" : activityLabels[state]}</span>
        </button>)}
      </div>
      <section className="agent-selection" aria-labelledby="agent-selection-title">
        <h3 id="agent-selection-title">{chosen ? agentLabels[chosen.id] : "Supervisor"}</h3>
        <p className="supporting-text">{chosen ? (run || loaded ? activityLabels[chosen.state] : "Loading") : supervisorStatus}</p>
        {chosen ? chosen.tools.length ? <ul className="agent-tool-list">{chosen.tools.map((task) => <li key={task.tool}>
          <p>{describeTool(task.tool)}</p>
          <p className="supporting-text">{task.status ? readable(task.status === "succeeded" ? "completed" : task.status)
            : run?.status === "running" ? "Started" : "No outcome recorded"} · <time dateTime={task.at}>{atTime(task.at)}</time></p>
        </li>)}</ul> : <p className="supporting-text">{chosen.state === "approval" ? "Waiting for approval of the workflow scope."
          : chosen.state === "waiting" ? "Delegated in the workflow plan. No tool start is recorded for this attempt."
          : "No tool activity is recorded for this specialist in the selected workflow."}</p>
        : run ? <p>Current stage · {readable(run.stage)}</p> : <p>{loaded ? "Select a workflow when one is available." : "Reading execution records."}</p>}
        {pendingApproval && !chosen && <a className="underline" href="#workflow-approvals">Review approval scope</a>}
      </section>
    </div>
    <section className="agent-timeline" aria-labelledby="agent-timeline-title">
      <h3 id="agent-timeline-title">Execution timeline</h3>
      {run ? <>
        <ol className="agent-stages" aria-label="Execution stages">
          {["planning", "execution", "validation", "completion"].map((stage) => <li key={stage} aria-current={stage === run.stage ? "step" : undefined}>
            <strong>{stage}</strong>
            <span>{run.completed_stages.includes(stage) ? "Completed" : stage === run.stage
              ? supervisorStatus : ended ? "Not reached" : "Pending"}</span>
          </li>)}
        </ol>
        {(run.retry_after || run.status === "interrupted") && <p className="supporting-text">
          {run.status === "interrupted" && "A saved checkpoint is available for review. "}
          {run.retry_after && <>Retry after <time dateTime={run.retry_after}>{new Date(run.retry_after).toLocaleString()}</time>.</>}
        </p>}
        <GoalPlan steps={run.plan?.goal_steps} progress={run.goal_progress} status={run.status} />
        {timeline.length ? <>
          <EventList events={timeline.slice(0, 8)} describeTool={describeTool} describeIssue={describeIssue} />
          {timeline.length > 8 && <details>
            <summary>Earlier events</summary>
            <EventList events={timeline.slice(8)} describeTool={describeTool} describeIssue={describeIssue} />
          </details>}
        </> : <p className="supporting-text">{loaded ? "No recent events are available for the selected workflow." : "Loading workflow events."}</p>}
      </> : <p className="supporting-text">{loaded ? "No workflow executions yet." : "Loading workflow status."}</p>}
    </section>
  </div>;
}
