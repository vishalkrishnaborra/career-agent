"use client";

import { apiFetch } from "./session";

import { FormEvent, useState } from "react";

const stages = ["discovered", "shortlisted", "prepared", "submitted", "acknowledged", "interviewed", "rejected", "offered"] as const;
const dimensions = {
  career: "Career profile", role: "Role title", region: "Region or location", industry: "Industry",
  employer: "Employer", source: "Discovery source", resume: "Submitted resume version", strategy: "Tailoring strategy",
} as const;
type Dimension = keyof typeof dimensions;
type Activity = Record<typeof stages[number], number>;
type Metrics = {
  submitted: number; responded: number; interviewed: number; offered: number; rejected_without_offer: number;
  pending: number; no_response: number; response_rate: number | null; interview_rate: number | null;
  median_response_days: number | null; mature: number; interview_within_30_days: number;
};
type Report = {
  funnel: Activity; metrics: Metrics; as_of: string; trend: (Activity & { week: string })[];
  outcomes_without_submission_timing: number;
  groups: (Metrics & { key: string; label: string; activity: Activity })[]; group_count: number;
  options: Record<Dimension, Record<string, string>>;
  recommendations: { text: string; evidence: string; link: string }[];
  strategy_evidence: { career_id: string; dimension: "source" | "strategy"; value: string;
    interviews: number; sample: number; peer_interviews: number; peer_sample: number; recorded_outcomes: number;
    resume_versions: string[] }[];
};

const input = "profile-input block rounded-lg border p-2";
const button = "retry-button rounded-lg border px-3 py-2";
const percent = (value: number | null) => value === null ? "Unavailable" : new Intl.NumberFormat(undefined, {
  style: "percent", maximumFractionDigits: 1,
}).format(value);
const date = (offset: number) => new Date(Date.now() + offset * 86400000).toISOString().slice(0, 10);

export default function AnalyticsPanel() {
  const [start, setStart] = useState(() => date(-89));
  const [end, setEnd] = useState(() => date(0));
  const [group, setGroup] = useState<Dimension>("career");
  const [filter, setFilter] = useState<Dimension>("career");
  const [choice, setChoice] = useState<string | null>(null);
  const [options, setOptions] = useState<Report["options"]>();
  const [report, setReport] = useState<Report>();
  const [displayGroup, setDisplayGroup] = useState<Dimension>("career");
  const [selectedStage, setSelectedStage] = useState<typeof stages[number]>("submitted");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setReport(undefined);
    setStatus("");
    try {
      const response = await apiFetch("/api/analytics", {
        method: "POST", cache: "no-store", headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ start, end, group, filters: choice === null ? {} : { [filter]: choice } }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Outcome analytics are unavailable.");
      setReport(data);
      setOptions(data.options);
      setDisplayGroup(group);
      setStatus("Report updated.");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Outcome analytics are unavailable.");
    } finally {
      setBusy(false);
    }
  }

  const maxStage = report ? Math.max(1, ...Object.values(report.funnel)) : 1;
  const maxWeek = report ? Math.max(1, ...report.trend.map((week) => week[selectedStage])) : 1;

  return <section id="analytics" className="space-y-4 rounded-lg border p-4">
    <h3 className="text-lg font-semibold">Application outcome analytics</h3>
    <form onSubmit={load} className="flex flex-wrap items-end gap-3">
      <label>Start date (UTC)<input required className={input} type="date" value={start} onChange={(event) => {
        setStart(event.target.value); setChoice(null); setOptions(undefined);
      }} /></label>
      <label>End date (UTC)<input required className={input} type="date" min={start} value={end} onChange={(event) => {
        setEnd(event.target.value); setChoice(null); setOptions(undefined);
      }} /></label>
      <label>Compare by<select className={input} value={group} onChange={(event) => setGroup(event.target.value as Dimension)}>
        {Object.entries(dimensions).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      {options && <>
        <label>Filter by<select className={input} value={filter} onChange={(event) => {
          setFilter(event.target.value as Dimension); setChoice(null);
        }}>{Object.entries(dimensions).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>Value<select className={input} value={choice === null ? "all" : "value:" + choice}
          onChange={(event) => setChoice(event.target.value === "all" ? null : event.target.value.slice(6))}>
          <option value="all">All values</option>
          {Object.entries(options[filter]).sort((a, b) => a[1].localeCompare(b[1])).map(([key, label]) =>
            <option key={key} value={"value:" + key}>{label}</option>)}
        </select></label>
      </>}
      <button className={button} disabled={busy} type="submit">{busy ? "Loading" : "Run report"}</button>
    </form>
    {status && <p role="status">{status}</p>}
    {report && <>
      <div className="space-y-2">
        <h4 className="font-semibold">Funnel activity in the selected period</h4>
        <p className="text-sm">Each stage counts distinct listings with recorded activity. A listing can appear in several stages.</p>
        {report.outcomes_without_submission_timing > 0 && <p className="text-sm">{report.outcomes_without_submission_timing} listings have recorded recruitment activity that cannot be timed against a confirmed submission.</p>}
        <ul className="space-y-1">{stages.map((stage) => <li key={stage} className="grid grid-cols-[8rem_1fr_4rem] items-center gap-2">
          <span className="capitalize">{stage}</span><meter className="w-full" min={0} max={maxStage} value={report.funnel[stage]} aria-label={stage} />
          <span>{report.funnel[stage]}</span>
        </li>)}</ul>
      </div>
      <div className="space-y-2">
        <h4 className="font-semibold">Outcomes for submissions in the selected period</h4>
        <p className="text-sm">Includes matched outcomes through {new Date(report.as_of).toLocaleString()}. Automated acknowledgments are counted separately from substantive replies.</p>
        <p>{report.metrics.submitted} submissions · {report.metrics.responded} responses ({percent(report.metrics.response_rate)}) · {report.metrics.interviewed} interview invitations ({percent(report.metrics.interview_rate)})</p>
        <p>{report.metrics.pending} pending · {report.metrics.rejected_without_offer} rejected without a recorded offer · {report.metrics.offered} with offers</p>
        <p>Median time to first substantive reply: {report.metrics.median_response_days === null ? "unavailable" : `${report.metrics.median_response_days} days`}</p>
      </div>
      <div className="space-y-2">
        <h4 className="font-semibold">Weekly activity</h4>
        <label>Stage<select className={input} value={selectedStage} onChange={(event) => setSelectedStage(event.target.value as typeof stages[number])}>
          {stages.map((stage) => <option key={stage} value={stage}>{stage}</option>)}
        </select></label>
        {report.trend.length === 0 ? <p>No recorded activity in this period.</p> :
          <ul className="space-y-1">{report.trend.map((week) => <li key={week.week} className="grid grid-cols-[8rem_1fr_4rem] items-center gap-2">
            <span>{week.week}</span><meter className="w-full" min={0} max={maxWeek} value={week[selectedStage]} aria-label={`Week of ${week.week}`} />
            <span>{week[selectedStage]}</span>
          </li>)}</ul>}
      </div>
      <div className="space-y-2 overflow-x-auto">
        <h4 className="font-semibold">{dimensions[displayGroup]} comparison</h4>
        <p className="text-sm">Small groups and missing outcomes limit comparisons. Interview patterns need at least ten submissions with 30 days of observation in each group. Interview activity represents invitations or scheduling messages.</p>
        <table className="w-full text-left text-sm">
          <thead><tr>{["Group", "Discovered", "Prepared", "Submitted", "Response rate", "Interview rate", "Median reply", "Pending", "Rejected", "Offered"]
            .map((label) => <th scope="col" key={label} className="p-2">{label}</th>)}</tr></thead>
          <tbody>{report.groups.map((item) => <tr className="border-t" key={item.key}>
            <th scope="row" className="break-all p-2">{item.label}</th>
            {[item.activity.discovered, item.activity.prepared, item.submitted, percent(item.response_rate), percent(item.interview_rate),
              item.median_response_days === null ? "Unavailable" : `${item.median_response_days} d`,
              item.pending, item.rejected_without_offer, item.offered].map((value, index) => <td className="p-2" key={index}>{value}</td>)}
          </tr>)}</tbody>
        </table>
        {report.group_count > report.groups.length && <p>Showing {report.groups.length} of {report.group_count} groups. Filter the report to narrow the comparison.</p>}
      </div>
      <div className="space-y-2">
        <h4 className="font-semibold">Recommendations for review</h4>
        {!!report.strategy_evidence?.length && <details>
          <summary>Comparable strategy evidence</summary>
          <p className="supporting-text">Recorded associations may reflect roles, timing, employers or incomplete tracking.</p>
          <ul>{report.strategy_evidence.map((item) =>
            <li key={`${item.career_id}/${item.dimension}/${item.value}`}>
              <strong>{report.options.career[item.career_id]} · {item.value}</strong>
              <p>{item.interviews}/{item.sample} recorded interviews within 30 days versus {item.peer_interviews}/{item.peer_sample} in comparable groups. {item.recorded_outcomes} recorded responses or outcomes.</p>
              {!!item.resume_versions.length && <p>Submitted resume versions · {item.resume_versions.join(", ")}</p>}
            </li>)}</ul>
        </details>}
        {report.recommendations.length === 0 ? <p>No recommendation supported by the selected records.</p> :
          <ul className="list-disc space-y-2 pl-6">{report.recommendations.map((item) =>
            <li key={item.text + item.evidence}><a className="underline" href={item.link}>{item.text}</a><p>{item.evidence}</p></li>)}</ul>}
        <p className="text-sm">Use the <a href="#adaptive-learning" className="underline">learning panel</a> to record and approve any preference you decide to change.</p>
      </div>
    </>}
  </section>;
}
