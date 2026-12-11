import { Dashboard } from "@/components/dashboard";
import { loadWorkspace } from "@/lib/backend";
import type { Evaluation } from "@/lib/contracts";
import report from "../../results/m5/evaluation-merged.json";

import manifest from "../../results/m5/experiment-manifest.json";
import benchmarks from "../../results/m5/benchmark-summary.json";

export const dynamic = "force-dynamic";

export default async function Home() {
  const workspace = await loadWorkspace();
  const timing = report.local_performance.modes;
  const evaluation: Evaluation = {
    experiments: [
      {name: "Dossiers officiels · déterministe", result: report.official.deterministic.summary.correct + "/" + report.official.deterministic.summary.labelled},
      {name: "Dossiers officiels · simulation", result: report.official.simulation.summary.correct + "/" + report.official.simulation.summary.labelled},
      {name: "Généralisation · scénarios synthétiques", result: benchmarks.generalization_all.full_success.num + "/" + benchmarks.generalization_all.full_success.den},
      {name: "Expérience Gemini archivée · conformité", result: benchmarks.live.official_decision_conformity.num + "/" + benchmarks.live.official_decision_conformity.den},
      {name: `Mutations TrustGate · benchmark M5 (${manifest.source_commit.slice(0, 7)}, ${manifest.timestamp_utc.slice(0,10)}) · rejets L1–L3`, result: benchmarks.trustgate_l3.rejected_by_l1_l2_l3.num + "/" + benchmarks.trustgate_l3.candidates},
      {name: `Mutations TrustGate · contrôle de release (${report.source.commit.slice(0, 7)}) · rejets L1–L3`, result: report.trustgate_ablation.invalid_rejected_l123 + "/" + report.trustgate_ablation.invalid_candidates},
      {name: "Contrôles visuels scriptés", result: benchmarks.visual_controls.correct.num + "/" + benchmarks.visual_controls.correct.den},
      {name: "Scénarios de sécurité testés", result: benchmarks.security.passed + "/" + benchmarks.security.threats},
    ],
    commit: report.source.commit,
    system: report.runtime.system,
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
