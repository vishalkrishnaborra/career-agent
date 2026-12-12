"use client";

import { useState, useSyncExternalStore } from "react";

const compactQuery = "(max-width: 52rem)";
const isCompact = () => window.matchMedia(compactQuery).matches;
function watchLayout(notify: () => void) {
  const media = window.matchMedia(compactQuery);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
}
const desktopSnapshot = () => false;

export default function PdfPreview({ url, title, link }: { url: string; title: string; link: string }) {
  const compact = useSyncExternalStore(watchLayout, isCompact, desktopSnapshot);
  const [expanded, setExpanded] = useState(false);
  const frame = <iframe title={title} src={url} loading="lazy" className="pdf-frame rounded-lg border" />;

  return <div className="pdf-preview">
    <a className="pdf-open underline" href={url} target="_blank" rel="noreferrer">{link}</a>
    {compact ? <details onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>View inline</summary>
      {expanded && frame}
    </details> : frame}
  </div>;
}

export function ResumePdfComparison({ baseline, baselineLabel, tailored, version }: {
  baseline: string | null; baselineLabel: string; tailored: string; version: number;
}) {
  const compact = useSyncExternalStore(watchLayout, isCompact, desktopSnapshot);
  const [selected, setSelected] = useState("tailored");

  return <div className="pdf-comparison">
    {baseline && compact && <fieldset className="pdf-choice">
      <legend className="sr-only">Resume PDF to preview</legend>
      {[["tailored", "Tailored"], ["baseline", "Baseline"]].map(([value, name]) => <label key={value}>
        <input type="radio" className="sr-only" name="resume-pdf-choice" value={value} checked={selected === value}
          onChange={() => setSelected(value)} /><span>{name}</span>
      </label>)}
    </fieldset>}
    <div className="pdf-pair">
      {baseline && (!compact || selected === "baseline") && <section>
        <h5>{baselineLabel}</h5>
        <PdfPreview key={baseline} url={baseline} title="Baseline resume PDF" link="Open baseline PDF separately" />
      </section>}
      {(!baseline || !compact || selected === "tailored") && <section>
        {baseline && <h5>Tailored version {version}</h5>}
        <PdfPreview key={tailored} url={tailored} title="Rendered resume PDF" link="Open tailored PDF separately" />
      </section>}
    </div>
  </div>;
}
