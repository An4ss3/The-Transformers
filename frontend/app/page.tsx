import { Dashboard } from "@/components/dashboard";
import { loadWorkspace } from "@/lib/backend";
import type { Evaluation } from "@/lib/contracts";
import report from "../../results/m5/evaluation.json";

export const dynamic = "force-dynamic";

export default async function Home() {
  const workspace = await loadWorkspace();
  const timing = report.local_performance.modes;
  const evaluation: Evaluation = {
    commit: report.source.commit,
    total: report.raw_synthetic.metrics.complete_match.total,
    conforming: report.raw_synthetic.metrics.complete_match.count,
    accepted: report.trustgate_ablation.valid_controls_accepted_l123,
    rejected12: report.trustgate_ablation.invalid_rejected_l12,
    rejected123: report.trustgate_ablation.invalid_rejected_l123,
    invalid: report.trustgate_ablation.invalid_candidates,
    timings: ([
      ["Déterministe", timing.deterministic.total_ms],
      ["Simulation", timing.simulation.total_ms],
    ] as const).map(([label, values]) => ({
      label,
      count: values.count,
      median: values.median_ms,
      p95: values.p95_ms,
    })),
  };
  return <Dashboard initial={workspace} evaluation={evaluation} />;
}
