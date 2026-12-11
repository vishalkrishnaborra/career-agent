"use client";

import { useEffect, useState } from "react";
import Mascot from "./mascot";
import { useDashboardSession } from "./session";
import { presentation, webBrand } from "./web-brand";

export default function Startup() {
  const session = useDashboardSession();
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (!presentation.startup || finished) return;
    const remaining = Math.max(0, 3000 - performance.now());
    const deadline = window.setTimeout(() => setFinished(true), remaining);
    return () => window.clearTimeout(deadline);
  }, [finished]);
  useEffect(() => {
    if (session !== "checking") setFinished(true);
  }, [session]);

  if (!presentation.startup || finished || session !== "checking") return null;
  return <div className="startup">
    <div className="startup-content">
      <Mascot state="working" />
      <p className="startup-wordmark">{webBrand.name}</p>
      <div aria-hidden="true" className="startup-track"><span /></div>
      <p role="status" className="startup-label">Initializing workspace</p>
    </div>
  </div>;
}
