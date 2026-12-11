import { presentation } from "./web-brand";

export type MascotState = "idle" | "working" | "ready" | "offline";

export default function Mascot({ state = "idle" }: { state?: MascotState }) {
  if (!presentation.mascot) return null;
  return <span className="mascot" data-mascot-state={state} aria-hidden="true">
    <span className="mascot-antenna" />
    <span className="mascot-ear mascot-ear-left" />
    <span className="mascot-ear mascot-ear-right" />
    <span className="mascot-head">
      <span className="mascot-face">
        <span className="mascot-eye" />
        <span className="mascot-eye" />
      </span>
    </span>
  </span>;
}
