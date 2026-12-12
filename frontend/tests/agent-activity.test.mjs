import assert from "node:assert/strict";
import test from "node:test";
import { executionEvents, specialistActivity } from "../app/activity-model.ts";

const record = (event, fields = {}) => ({
  event, at: "2026-12-12T14:30:00Z", status: null, agent: null, tool: null, tool_status: null,
  stage: null, issue: null, ...fields,
});
const discovery = { agent: "job_discovery", tool: "job_catalogue" };
const started = record("tool_started", discovery);
const completed = record("tool_finished", { ...discovery, tool_status: "succeeded" });
const failed = record("tool_finished", { ...discovery, tool_status: "failed" });
const state = (events, status, planned = true, pending = false) =>
  specialistActivity("job_discovery", events, status, planned, pending).state;

test("only attributed current attempts show running, and pending approvals do not imply dispatch", () => {
  assert.equal(state([], undefined, false), "idle");
  assert.equal(state([], "awaiting_approval", true, true), "approval");
  assert.equal(state([], "awaiting_approval", true), "waiting");
  assert.equal(state([started], "running"), "running");
  assert.equal(specialistActivity("application", [started], "running", false, false).state, "idle");
  assert.equal(state([started], "interrupted"), "waiting");
  assert.equal(state([record("resumed"), started], "running"), "waiting");
  assert.equal(state([record("lease_recovered"), started], "running"), "waiting");
  assert.equal(state([started], "cancelled"), "idle");
});

test("observed tool outcomes survive recovery and a fresh attempt takes precedence", () => {
  assert.equal(state([completed, started], "completed"), "completed");
  assert.equal(state([failed, started], "completed"), "failed");
  assert.equal(state([record("resumed"), completed, started], "running"), "completed");
  assert.equal(state([started, record("resumed"), failed, started], "running"), "running");
  const semantic = record("tool_started", { agent: "job_evaluation", tool: "review_job_evidence" });
  assert.equal(specialistActivity("job_evaluation", [semantic], "completed", true, false,
    [{ task: "semantic", status: "completed" }]).state, "completed");
});

test("timeline compacts duplicate checkpoints and preserves recovery, approval and tool events", () => {
  const checkpoint = record("checkpoint", { stage: "execution", status: "running" });
  const recovered = record("lease_recovered", { status: "interrupted", issue: "interrupted" });
  const approval = record("approval", { approval: "pending" });
  assert.deepEqual(executionEvents([completed, checkpoint, recovered, checkpoint, started, checkpoint, approval]),
    [approval, checkpoint, started, recovered, checkpoint, completed]);
});
