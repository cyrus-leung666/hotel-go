import { STEP_ORDER, stepLabel, stepSortKey } from "@/lib/steps";
import type { JobStatus, SSEEvent, StepPayload } from "@/lib/types";

const TERMINAL: JobStatus[] = ["ready", "partial", "failed"];

const STATUS_LABEL: Record<string, string> = {
  ok: "完成",
  failed: "失败",
  skipped: "跳过",
  running: "进行中",
  waiting: "等待",
};

interface Row {
  step: string;
  status: string;
  latency_ms?: number;
  error?: string;
}

function buildRows(
  steps: StepPayload[],
  events: SSEEvent[],
  terminal: boolean,
): Row[] {
  const map = new Map<string, Row>();
  for (const event of events) {
    if (!event.step) continue;
    if (event.type === "step_started") {
      map.set(event.step, { step: event.step, status: "running" });
    }
    if (event.type === "step_finished") {
      map.set(event.step, {
        step: event.step,
        status: event.status ?? "ok",
        latency_ms: event.latency_ms,
        error: event.error,
      });
    }
  }
  for (const step of steps) {
    map.set(step.step, {
      step: step.step,
      status: step.status,
      latency_ms: step.latency_ms,
      error: step.error,
    });
  }

  const order = [...new Set([...STEP_ORDER, ...map.keys()])].sort(
    (a, b) => stepSortKey(a) - stepSortKey(b),
  );
  return order
    .filter((step) => map.has(step) || !terminal)
    .map((step) => map.get(step) ?? { step, status: "waiting" });
}

export default function StepProgress({
  steps,
  events,
  status,
}: {
  steps: StepPayload[];
  events: SSEEvent[];
  status: JobStatus;
}) {
  const terminal = TERMINAL.includes(status);
  const rows = buildRows(steps, events, terminal);

  return (
    <ol className="hg-step-list" aria-label="研究步骤">
      {rows.map((row) => (
        <li key={row.step} className={`hg-step-item hg-step-${row.status}`}>
          <span className="hg-step-dot" aria-hidden="true" />
          <span className="hg-step-name">{stepLabel(row.step)}</span>
          <span className="hg-step-status">
            {STATUS_LABEL[row.status] ?? row.status}
          </span>
          {typeof row.latency_ms === "number" && row.latency_ms > 0 ? (
            <span className="hg-step-time">{row.latency_ms} ms</span>
          ) : null}
          {row.error ? <span className="hg-step-error">{row.error}</span> : null}
        </li>
      ))}
    </ol>
  );
}
