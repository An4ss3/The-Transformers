"use client";

import { useMemo, useState } from "react";
import {
  Activity, ArrowUpRight, ChevronRight, CircleCheck, ClipboardList, ExternalLink,
  Bot, FileChartColumnIncreasing, FileUp, FolderOpen, Layers3, ListChecks, Plus, RefreshCw, Search,
  ShieldCheck, Workflow,
} from "lucide-react";
import type { Claim, Evaluation, Run, Workspace } from "@/lib/contracts";
import { readableError, request } from "@/lib/http";
import { date, euros, incidentLabels } from "@/lib/presentation";
import { AnalyzeDialog } from "./analyze-dialog";
import { ImportDialog } from "./import-dialog";
import { CopilotWorkspace } from "./copilot-workspace";
import { RunPanel } from "./run-panel";
import { Empty, ErrorMessage, Tag } from "./ui";

type View = "claims" | "runs" | "evaluation" | "assistant";
const navigation = [
  { key: "claims", label: "Dossiers", icon: FolderOpen },
  { key: "runs", label: "Analyses", icon: Activity },
  { key: "evaluation", label: "Évaluation", icon: FileChartColumnIncreasing },
  { key: "assistant", label: "Assistant", icon: Bot },
] as const;
const repo = "https://github.com/An4ss3/The-Transformers/tree/BRANCH_The-Transformers";

export function Dashboard({ initial, evaluation }: { initial: Workspace; evaluation: Evaluation }) {
  const [workspace, setWorkspace] = useState(initial);
  const [view, setView] = useState<View>("claims");
  const [active, setActive] = useState<Run>();
  const [dialog, setDialog] = useState<string>();
  const [importing, setImporting] = useState(false);
  const [query, setQuery] = useState("");
  const [criterion, setCriterion] = useState<"all" | "pending" | "review">("all");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [filterRuns, setFilterRuns] = useState<"all" | "review">("all");
  const latest = useMemo(() => {
    const index = new Map<string, Run>();
    for (const run of workspace.runs) {
      const previous = index.get(run.claim_id);
      if (!previous || run.created_at > previous.created_at) index.set(run.claim_id, run);
    }
    return index;
  }, [workspace.runs]);

  const filtered = workspace.claims.filter((item) => {
    const run = latest.get(item.claim_id);
    const incident = incidentLabels[item.incident_type ?? ""] ?? "";
    const matches = `${item.claim_id} ${incident}`.toLowerCase().includes(query.trim().toLowerCase());
    return matches && (criterion === "all" || (criterion === "pending" ? !run : review(run)));
  });

  function go(next: View) {
    setView(next);
    setActive(undefined);
    setError("");
  }

  async function refresh() {
    setError("");
    setBusy(true);
    try {
      const [claims, runs] = await Promise.all([request<Claim[]>("claims"), request<Run[]>("runs")]);
      setWorkspace({ claims, runs, online: true });
    } catch (reason) {
      setError(readableError(reason));
      setWorkspace((previous) => ({ ...previous, online: false }));
    } finally {
      setBusy(false);
    }
  }

  function showRun(run: Run) {
    setActive(run);
    setView("runs");
  }

  function remember(run: Run) {
    setWorkspace((previous) => ({
      ...previous, runs: [run, ...previous.runs.filter((item) => item.run_id !== run.run_id)],
    }));
  }

  function complete(run: Run) {
    remember(run);
    setDialog(undefined);
    setImporting(false);
    showRun(run);
  }

  const reviewCount = [...latest.values()].filter(review).length;
  const validated = workspace.runs.filter((run) => run.published && run.validation_status === "l3_validated").length;
  const title = active?.claim_id ?? (view === "claims" ? "Dossiers de sinistre" : view === "runs" ? "Historique des analyses" : view === "evaluation" ? "Évaluation du moteur" : "Assistant");

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-icon"><ShieldCheck size={23} strokeWidth={2.2} /></div><span>VeriClaim</span></div>
        <nav className="nav" aria-label="Espace de travail">
          {navigation.map(({ key, label, icon: Icon }) => (
            <button type="button" key={key} className={view === key ? "nav-item active" : "nav-item"}
              aria-current={view === key ? "page" : undefined} onClick={() => go(key)}>
              <Icon size={19} /><span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="side-footer">
          <a href={`${repo}/docs/QUICKSTART.md`.replace("/tree/", "/blob/")} target="_blank" rel="noreferrer" className="nav-item">
            <Layers3 size={18} /><span>Documentation</span><ExternalLink className="external" size={13} />
          </a>
          <div className="team"><span className="avatar">TT</span><div><strong>The Transformers</strong><small>VeriClaim</small></div></div>
        </div>
      </aside>
      <main className="main">
        <header className="topbar">
          <div className="breadcrumb"><span>Espace de travail</span><ChevronRight size={15} />
            {active ? <button type="button" onClick={() => setActive(undefined)}>Analyses</button> :
              <strong>{navigation.find((item) => item.key === view)?.label}</strong>}
            {active && <><ChevronRight size={15} /><strong>{active.claim_id}</strong></>}
          </div>
          <span className={workspace.online ? "connection online" : "connection offline"}>
            <span aria-hidden="true" />{workspace.online ? "API connectée" : "API indisponible"}
          </span>
        </header>
        <div className="container">
          {active ? <RunPanel key={active.run_id} run={active} back={() => setActive(undefined)} onOpen={showRun} onRemember={remember} /> : <>
            <div className={view === "claims" ? "page-heading claims-heading" : "page-heading"}>
              <div><h1>{title}</h1>
                <p>{view === "claims" ? "Analysez un dossier du catalogue, puis suivez les preuves et les clauses qui justifient sa décision."
                  : view === "runs" ? "Retrouvez les décisions et les preuves produites par les analyses de cette session API."
                  : view === "evaluation" ? "Résultats M5 sur les dossiers synthétiques et les décisions altérées."
                  : "Posez une question sur VeriClaim ou demandez une action sur un dossier du catalogue."}</p></div>
              {(view === "claims" || view === "runs") && <div className="button-row">
                <button type="button" className="button secondary" disabled={!workspace.online}
                  onClick={() => setImporting(true)}><FileUp size={18} />Importer un dossier</button>
                <button type="button" className="button primary" disabled={!workspace.online || !workspace.claims.length}
                  onClick={() => setDialog(workspace.claims[0]?.claim_id)}><Plus size={19} />Nouvelle analyse</button>
              </div>}
            </div>

            {view !== "evaluation" && !workspace.online && <div className="offline-banner">
              <ErrorMessage message={error || "Démarrez FastAPI en local pour charger les dossiers et lancer des analyses."} />
              <button type="button" className="button secondary" onClick={() => void refresh()} disabled={busy}>
                <RefreshCw className={busy ? "spin" : ""} size={16} />Réessayer
              </button>
            </div>}

            {view === "claims" && <>
              <section className="metrics" aria-label="Indicateurs">
                <Metric icon={ClipboardList} tone="blue" label="Dossiers disponibles" value={workspace.online ? workspace.claims.length : "—"} detail="Catalogue synthétique" />
                <Metric icon={Workflow} tone="amber" label="Dossiers à examiner" value={workspace.online ? reviewCount : "—"} detail="Dernière analyse de chaque dossier" />
                <Metric icon={CircleCheck} tone="mint" label="Décisions validées" value={workspace.online ? validated : "—"} detail="Analyses ayant passé TrustGate L3" />
              </section>
              <section className="card catalogue" aria-labelledby="catalogue-title">
                <div className="card-head">
                  <div><h2 id="catalogue-title">Catalogue des dossiers</h2><p>Sinistres synthétiques disponibles pour la démonstration.</p></div>
                  <button type="button" className="button secondary refresh-button" onClick={() => void refresh()} disabled={busy} aria-label="Actualiser les dossiers">
                    <RefreshCw className={busy ? "spin" : ""} size={16} />
                  </button>
                </div>
                <div className="table-controls">
                  <div className="segmented" role="group" aria-label="Filtrer par état">
                    {([["all", "Tous"], ["pending", "À analyser"], ["review", "À examiner"]] as const).map(([key, name]) => (
                      <button type="button" aria-pressed={criterion === key} key={key} onClick={() => setCriterion(key)}>{name}</button>
                    ))}
                  </div>
                  <label className="search"><Search size={17} /><input type="search" aria-label="Rechercher un dossier"
                    placeholder="Rechercher un dossier" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
                </div>
                {filtered.length ? <div className="table-scroll"><table>
                  <thead><tr><th>Dossier</th><th>Date du sinistre</th><th>Montant déclaré</th><th>Pièces</th><th>Orientation</th><th><span className="sr-only">Action</span></th></tr></thead>
                  <tbody>{filtered.map((item) => {
                    const prior = latest.get(item.claim_id);
                    return <tr key={item.claim_id}>
                      <td><div className="claim-cell"><span className="claim-icon"><ClipboardList size={18} /></span>
                        <span><strong>{item.claim_id}</strong><small>{incidentLabels[item.incident_type ?? ""] || "Sinistre automobile"}</small></span></div></td>
                      <td>{date(item.incident_date)}</td><td className="amount">{euros(item.declared_amount)}</td><td>{item.attachment_count}</td>
                      <td>{prior?.route ? <Tag value={prior.route} /> : <Tag>{prior ? "À vérifier" : "À analyser"}</Tag>}</td>
                      <td><button className="text-button" type="button" disabled={!workspace.online}
                        aria-label={`${prior ? "Ouvrir" : "Analyser"} ${item.claim_id}`}
                        onClick={() => prior ? showRun(prior) : setDialog(item.claim_id)}>{prior ? "Ouvrir" : "Analyser"}</button></td>
                    </tr>;
                  })}</tbody>
                </table></div> : <Empty title="Aucun dossier à afficher">{workspace.online ? "Modifiez la recherche ou le filtre." : "Le catalogue sera disponible une fois l’API connectée."}</Empty>}
                <footer className="table-footer">{filtered.length} dossier{filtered.length === 1 ? "" : "s"} affiché{filtered.length === 1 ? "" : "s"}</footer>
              </section>
            </>}

            {view === "runs" && <section className="card catalogue" aria-labelledby="runs-title">
              <div className="card-head"><div><h2 id="runs-title">Analyses de la session</h2><p>Historique conservé en mémoire par FastAPI.</p></div>
                <button type="button" className="button secondary refresh-button" onClick={() => void refresh()} disabled={busy} aria-label="Actualiser les analyses"><RefreshCw className={busy ? "spin" : ""} size={16} /></button>
              </div>
              <div className="table-controls"><div className="segmented" role="group" aria-label="Filtrer les analyses">
                <button type="button" aria-pressed={filterRuns === "all"} onClick={() => setFilterRuns("all")}>Toutes</button>
                <button type="button" aria-pressed={filterRuns === "review"} onClick={() => setFilterRuns("review")}>À examiner</button>
              </div></div>
              {workspace.runs.filter((item) => filterRuns === "all" || review(item)).length ? <div className="table-scroll"><table>
                <thead><tr><th>Dossier</th><th>Mode</th><th>Couverture</th><th>Orientation</th><th>Risque</th><th><span className="sr-only">Action</span></th></tr></thead>
                <tbody>{workspace.runs.filter((item) => filterRuns === "all" || review(item)).map((item) => <tr key={item.run_id}>
                  <td><div className="claim-cell"><span className="claim-icon"><Activity size={18} /></span><span><strong>{item.claim_id}</strong>
                    <small>{item.run_id}</small></span></div></td>
                  <td><Tag value={item.marker} /></td><td><Tag value={item.coverage_decision}>{item.coverage_decision ? undefined : "À vérifier"}</Tag></td>
                  <td><Tag value={item.route} /></td><td><Tag value={item.fraud_risk} /></td>
                  <td><button type="button" className="text-button" onClick={() => showRun(item)}>Ouvrir</button></td>
                </tr>)}</tbody>
              </table></div> : <Empty title="Aucune analyse dans cette vue">Lancez une analyse ou changez le filtre.</Empty>}
            </section>}

            {view === "evaluation" && <EvaluationView evaluation={evaluation} />}
            {view === "assistant" && <div className="card padded"><CopilotWorkspace workspace={workspace} onOpen={showRun} onRemember={remember} /></div>}
          </>}
          <footer className="main-footer"><span>VeriClaim · Prototype local</span><span>HackShield 2026 / Data & IA</span></footer>
        </div>
      </main>
      {importing && <ImportDialog close={() => setImporting(false)} onRun={complete} />}
      {dialog && <AnalyzeDialog claims={workspace.claims} initialId={dialog} close={() => setDialog(undefined)} onRun={complete} />}
    </div>
  );
}

function review(run?: Run) {
  return run?.route === "human_review" || run?.route === "fraud_review";
}

function Metric({ icon: Icon, tone, label, value, detail }: {
  icon: typeof ClipboardList; tone: string; label: string; value: string | number; detail: string;
}) {
  return <div className="card metric"><span className={`metric-icon icon-${tone}`}><Icon size={20} /></span>
    <div><p>{label}</p><strong>{value}</strong><small>{detail}</small></div></div>;
}

function EvaluationView({ evaluation }: { evaluation: Evaluation }) {
  const stages = [["Structure et références", evaluation.rejected12], ["Avec validation sémantique", evaluation.rejected123]] as const;
  return <>
    <section className="metrics" aria-label="Indicateurs de la recette">
      <Metric icon={ClipboardList} tone="blue" label="Cas conformes du contrôle de release" value={`${evaluation.conforming}/${evaluation.total}`} detail="Attentes fixées avant exécution" />
      <Metric icon={ShieldCheck} tone="mint" label="Décisions altérées rejetées" value={`${evaluation.rejected123}/${evaluation.invalid}`} detail="Validation TrustGate L1 à L3" />
      <Metric icon={ListChecks} tone="lavender" label="Contrôles valides acceptés" value={evaluation.accepted} detail={`Rapport de contrôle archivé · révision ${evaluation.commit.slice(0, 7)}`} />
    </section>
    <section className="card padded"><h2>Protocoles et résultats archivés</h2><table><thead><tr><th>Expérience</th><th>Résultat</th></tr></thead><tbody>
      {evaluation.experiments.map(row => <tr key={row.name}><td>{row.name}</td><td>{row.result}</td></tr>)}</tbody></table></section>
    <div className="evaluation-grid">
      <section className="card padded"><h2>Apport de TrustGate L3</h2><p className="muted">Rejets obtenus sur les mêmes décisions altérées.</p>
        {stages.map(([name, count]) => <div className="bar-row" key={name}>
          <span>{name}</span><strong>{count} / {evaluation.invalid}</strong>
          <progress max={evaluation.invalid} value={count} aria-label={name} />
        </div>)}
        <a className="text-button" href={`${repo}/results/m5/evaluation-merged.json`.replace("/tree/", "/blob/")} target="_blank" rel="noreferrer">Consulter le rapport JSON <ArrowUpRight size={15} /></a>
      </section>
      <section className="card padded"><h2>Temps de traitement local</h2><p className="muted">{`Mesures de bout en bout du rapport archivé (révision ${evaluation.commit.slice(0, 7)}, ${evaluation.system}).`}</p>
        <table className="timing-table"><thead><tr><th>Mode</th><th>Médiane</th><th>p95</th></tr></thead>
          <tbody>{evaluation.timings.map((item) => <tr key={item.label}><td>{item.label}<small>{item.count} exécutions</small></td>
            <td>{item.median?.toFixed(1).replace(".", ",") ?? "—"} ms</td><td>{item.p95?.toFixed(1).replace(".", ",") ?? "—"} ms</td></tr>)}</tbody>
        </table>
      </section>
    </div>
  </>;
}
