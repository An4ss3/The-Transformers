"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle, BrainCircuit, ChevronLeft, ClipboardCheck, Download, FileSearch,
  FlaskConical, Network, RotateCcw, Scale, ShieldCheck,
} from "lucide-react";
import type {
  AuditResponse, DecisionResponse, EvidenceResponse, GraphResponse, ReasoningResponse, Run, WhatIf,
} from "@/lib/contracts";
import { download, post, readableError, request } from "@/lib/http";
import { date, euros, label, score } from "@/lib/presentation";
import { Empty, ErrorMessage, Loading, Tag } from "./ui";

const tabs = [
  { key: "decision", name: "Décision", icon: Scale },
  { key: "evidence", name: "Preuves", icon: FileSearch },
  { key: "reasoning", name: "Raisonnement", icon: BrainCircuit },
  { key: "graph", name: "Relations", icon: Network },
  { key: "simulation", name: "What-If", icon: FlaskConical },
  { key: "audit", name: "Audit", icon: ClipboardCheck },
] as const;
type DetailTab = typeof tabs[number]["key"];

function useResource<T>(path: string) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  useEffect(() => {
    const instance = new AbortController();
    request<T>(path, { signal: instance.signal })
      .then((result) => { if (!instance.signal.aborted) setData(result); })
      .catch((reason) => { if (!instance.signal.aborted) setError(readableError(reason)); });
    return () => instance.abort();
  }, [path]);
  return { data, error };
}

export function RunPanel({ run, back }: { run: Run; back: () => void }) {
  const [tab, setTab] = useState<DetailTab>("decision");
  const [proof, setProof] = useState("");
  const base = `runs/${run.run_id}`;
  function inspect(id: string) {
    setProof(id);
    setTab("evidence");
  }

  return (
    <>
      <button type="button" className="text-button back-button" onClick={back}><ChevronLeft size={17} />Historique des analyses</button>
      <div className="page-heading run-heading">
        <div><div className="run-title"><h1>{run.claim_id}</h1><Tag value={run.marker} /></div>
          <p>{date(run.created_at)} · <span className="mono">{run.run_id}</span></p></div>
        {run.published && run.validation_status === "l3_validated" && <span className="verified"><ShieldCheck size={18} />TrustGate L3 validé</span>}
      </div>
      {!run.published && <div className="warning-banner" role="status"><AlertTriangle size={18} />
        <div><strong>Décision non publiée</strong><p>Consultez l’audit pour les détails de l’analyse.</p></div></div>}
      <div className="overview-grid" aria-label="Synthèse du dossier">
        <div className="card stat"><span>Couverture</span><Tag value={run.coverage_decision} /></div>
        <div className="card stat"><span>Orientation</span><Tag value={run.route} /></div>
        <div className="card stat"><span>Indice de risque</span><strong>{score(run.fraud_score)}</strong>
          {run.fraud_risk && <Tag value={run.fraud_risk} />}</div>
        <div className="card stat"><span>Montant éligible</span><strong>{euros(run.eligible_amount_eur)}</strong></div>
      </div>
      <div className="card detail-card">
        <nav className="detail-tabs" aria-label="Détails de l’analyse">
          {tabs.map(({ key, name, icon: Icon }) => <button type="button" key={key}
            aria-current={key === tab ? "page" : undefined} onClick={() => { setProof(""); setTab(key); }}>
            <Icon size={16} />{name}</button>)}
        </nav>
        <section className="detail-content" key={tab}>
          {tab === "decision" && (run.published ? <Decision base={base} run={run} inspect={inspect} /> :
            <Empty title="Pas de décision exportable">{run.errors?.[0] || "La validation du dossier n’a pas abouti."}</Empty>)}
          {tab === "evidence" && <EvidencePanel base={base} run={run} initialQuery={proof} />}
          {tab === "reasoning" && <Reasoning base={base} inspect={inspect} />}
          {tab === "graph" && <Graph base={base} inspect={inspect} />}
          {tab === "simulation" && <Simulator base={base} run={run} />}
          {tab === "audit" && <Audit base={base} run={run} />}
        </section>
      </div>
    </>
  );
}

function Decision({ base, run, inspect }: { base: string; run: Run; inspect: (id: string) => void }) {
  const { data, error } = useResource<DecisionResponse>(`${base}/decision`);
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  const d = data.decision;
  return <>
    <div className="section-head"><div><h2>Explication de la décision</h2><p>Résultat publié par le moteur VeriClaim.</p></div>
      <button type="button" className="button secondary" onClick={() => download(`${run.claim_id}-${run.marker}-decision.json`, run.simulated ? data : d)}>
        <Download size={16} />Exporter le JSON</button>
    </div>
    <div className="explanation">{d.explanation}</div>
    <h3>Références citées</h3>
    <div className="chip-list">{d.citations.map((id) => (
      id.startsWith("ev-") ? <button type="button" key={id} className="chip" onClick={() => inspect(id)}>{id}</button>
        : <span key={id} className="chip plain">{id}</span>
    ))}</div>
    {!!run.missing_evidence?.length && <><h3>Éléments manquants</h3><ul className="clean-list">
      {run.missing_evidence.map((item, i) => <li key={`${i}-${item}`}>{item}</li>)}</ul></>}
  </>;
}

function EvidencePanel({ base, run, initialQuery }: { base: string; run: Run; initialQuery: string }) {
  const { data, error } = useResource<EvidenceResponse>(`${base}/evidence`);
  const [query, setQuery] = useState(initialQuery);
  const [source, setSource] = useState("all");
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  const sources = [...new Set(data.evidence.map((item) => item.source_type))];
  const queryLower = query.trim().toLowerCase();
  const matches = data.evidence.filter((item) => (source === "all" || item.source_type === source) &&
    `${item.evidence_id} ${item.claim} ${item.field ?? ""}`.toLowerCase().includes(queryLower));
  return <>
    <div className="section-head"><div><h2>Preuves et provenance</h2><p>{data.evidence.length} preuves dans le dossier.</p></div>
      <button type="button" className="button secondary"
        onClick={() => download(`${run.claim_id}-${run.marker}-evidence.json`, data.official_evidence_store)}>
        <Download size={16} />EvidenceStore</button>
    </div>
    <div className="evidence-controls"><label>Source <select value={source} onChange={(event) => setSource(event.target.value)}>
      <option value="all">Toutes</option>{sources.map((item) => <option key={item} value={item}>{label(item)}</option>)}
    </select></label><input aria-label="Rechercher une preuve" type="search" placeholder="Rechercher une preuve" value={query}
      onChange={(event) => setQuery(event.target.value)} /></div>
    {matches.length ? <div className="proof-list">{matches.map((item) => <article className="proof" key={item.evidence_id}>
      <div><span className="mono">{item.evidence_id}</span><p>{item.claim}</p>
        <small>{item.source_ref || item.extraction_method || "Source non renseignée"}</small></div>
      <div className="proof-tags"><Tag>{label(item.source_type)}</Tag>
        {item.cited_by_decision && <Tag value="L3">Citée</Tag>}
        {item.simulated && <Tag value="SIMULATED" />}</div>
    </article>)}</div> : <Empty title="Aucune preuve correspondante">Essayez un autre terme ou une autre source.</Empty>}
  </>;
}

function Reasoning({ base, inspect }: { base: string; inspect: (id: string) => void }) {
  const { data, error } = useResource<ReasoningResponse>(`${base}/reasoning`);
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  return <>
    <h2>Règles et clauses</h2>
    <div className="reasoning-columns">
      <div><h3>Étapes de la décision</h3>
        {data.reasoning.length ? data.reasoning.map((item, i) => <article className="rule-card" key={`${item.rule_id}-${i}`}>
          <strong className="mono">{item.rule_id}</strong><p>{item.statement}</p>
          <div className="chip-list">{item.evidence_ids.map((id) => <button className="chip" type="button" key={id} onClick={() => inspect(id)}>{id}</button>)}</div>
        </article>) : <Empty title="Raisonnement indisponible">La décision de cette analyse n’a pas été publiée.</Empty>}
      </div>
      <div>{!!data.fraud?.contributions.length && <><h3>Contributions à l’indice</h3>
        <ul className="clean-list">{data.fraud.contributions.map((item) => <li key={item.rule_id}>
          <strong className="mono">{item.rule_id}</strong> · {label(item.category)} · +{score(item.weight)}
        </li>)}</ul></>}
        <h3>Applicabilité contractuelle</h3>{data.clauses.map((item) => <article key={item.clause_id} className="rule-card">
        <div className="clause-title"><strong>{item.clause_id} · {item.title || "Clause"}</strong>
          {item.cited_by_decision && <Tag value="L3">Citée</Tag>}</div>
        <small className="muted">{label(item.applicability)}</small><p>{item.explanation}</p>
      </article>)}
      {!!data.recommended_actions.length && <><h3>Actions recommandées</h3>
        {data.recommended_actions.map((item, i) => <article className="rule-card" key={i}><strong>{item.requested_information}</strong><p>{item.reason}</p></article>)}</>}
      </div>
    </div>
  </>;
}

function Graph({ base, inspect }: { base: string; inspect: (id: string) => void }) {
  const { data, error } = useResource<GraphResponse>(`${base}/graph`);
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  const nodes = new Map(data.nodes.map((item) => [item.id, item]));
  return <>
    <div className="section-head"><div><h2>Relations entre les preuves</h2><p>{data.nodes.length} preuves reliées · {data.edges.length} relations</p></div></div>
    {data.edges.length ? <div className="relation-list">{data.edges.map((item) => <article key={item.relation_id}>
      <button type="button" className="node" onClick={() => inspect(item.source)}>
        <strong>{item.source}</strong><small>{nodes.get(item.source)?.label}</small></button>
      <Tag value={item.type} />
      <button type="button" className="node" onClick={() => inspect(item.target)}>
        <strong>{item.target}</strong><small>{nodes.get(item.target)?.label}</small></button>
    </article>)}</div> : <Empty title="Aucune relation disponible">Les relations apparaissent après le raisonnement sur les preuves.</Empty>}
  </>;
}

function Simulator({ base, run }: { base: string; run: Run }) {
  const { data, error } = useResource<EvidenceResponse>(`${base}/evidence`);
  const [amount, setAmount] = useState("");
  const [scenario, setScenario] = useState<WhatIf>();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const declared = data?.evidence.find((item) => item.field === "declared_amount" && item.source_type === "form");
  const parsed = Number(amount);
  const valid = amount.trim() !== "" && Number.isFinite(parsed) && parsed >= 0;

  async function simulate() {
    if (!declared || !valid || busy) return;
    setBusy(true);
    setProblem("");
    setScenario(undefined);
    try {
      setScenario(await post<WhatIf>(`${base}/what-if`, {
        changes: [{ kind: "replace_value", evidence_id: declared.evidence_id, value: parsed }],
      }));
    } catch (reason) {
      setProblem(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <h2>Simuler une modification</h2><p className="muted">Remplacez le montant déclaré dans un scénario hypothétique. La décision publiée reste inchangée.</p>
    {error && <ErrorMessage message={error} />}
    {!error && !data && <Loading />}
    {data && !declared && <Empty title="Montant déclaré introuvable">Aucune preuve de formulaire modifiable dans cette analyse.</Empty>}
    {declared && <form className="simulation-form" onSubmit={(event) => { event.preventDefault(); void simulate(); }}>
      <label className="field-label" htmlFor="scenario-amount">Montant hypothétique{run.facts.declared_currency ? ` (${run.facts.declared_currency})` : ""}</label>
      <div><input id="scenario-amount" type="number" min="0" step="0.01" required value={amount}
        placeholder={typeof declared.value === "number" ? String(declared.value) : undefined}
        disabled={busy} onChange={(event) => setAmount(event.target.value)} />
        <button type="submit" className="button primary" disabled={!valid || busy}><FlaskConical size={17} />{busy ? "Calcul…" : "Simuler"}</button>
      </div>
    </form>}
    {problem && <ErrorMessage message={problem} />}
    {scenario && <div className="scenario-result">
      <Tag value="SIMULATED">Hypothèse</Tag>
      <div className="scenario-grid"><div><small>Analyse d’origine</small><strong>{score(scenario.original.fraud_score)}</strong><Tag value={scenario.original.route} /></div>
        <div><small>Résultat hypothétique</small><strong>{score(scenario.hypothetical_outcome.fraud_score)}</strong><Tag value={scenario.hypothetical_outcome.route} /></div></div>
      {scenario.hypothetical_explanation && <p>{scenario.hypothetical_explanation}</p>}
    </div>}
  </>;
}

function Audit({ base, run }: { base: string; run: Run }) {
  const { data, error } = useResource<AuditResponse>(`${base}/audit`);
  const [result, setResult] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  async function replay() {
    setBusy(true); setProblem(""); setResult("");
    try {
      const response = await post<{ identical: boolean; kind: string }>(`${base}/replay`, {});
      setResult(response.identical ? "Rejeu identique à l’analyse originale." : "Le rejeu diffère de l’analyse originale.");
    } catch (reason) {
      setProblem(readableError(reason));
    } finally {
      setBusy(false);
    }
  }
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  return <>
    <div className="section-head"><div><h2>Journal d’exécution</h2><p>Étapes enregistrées et signature du snapshot.</p></div>
      <div className="button-row">
        <button type="button" className="button secondary" onClick={() => download(`${run.claim_id}-audit.json`, data)}><Download size={16} />Audit JSON</button>
        {data.snapshot_digest && <button type="button" className="button primary" disabled={busy} onClick={() => void replay()}><RotateCcw size={16} />{busy ? "Rejeu…" : "Rejouer"}</button>}
      </div>
    </div>
    {result && <p className="success-message" role="status">{result}</p>}
    {problem && <ErrorMessage message={problem} />}
    {data.snapshot_digest && <div className="digest"><strong>SHA-256</strong><code>{data.snapshot_digest}</code></div>}
    <div className="table-scroll"><table><thead><tr><th>Étape</th><th>État</th><th>Durée</th><th>Détail</th></tr></thead><tbody>
      {data.stages.map((stage) => <tr key={stage.stage}>
        <td>{label(stage.stage)}</td><td><Tag value={stage.status} /></td>
        <td>{stage.duration_ms == null ? "—" : `${stage.duration_ms.toFixed(1)} ms`}</td><td>{stage.detail || "—"}</td>
      </tr>)}
    </tbody></table></div>
  </>;
}
