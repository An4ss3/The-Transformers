"use client";

import { useState } from "react";
import { FlaskConical } from "lucide-react";
import type { Evidence, WhatIf, ScenarioOptions } from "@/lib/contracts";
import { post, readableError } from "@/lib/http";
import { euros, label, score } from "@/lib/presentation";
import { ErrorMessage, Tag } from "./ui";

type Scenario = "replace_value" | "add_repair_estimate" | "add_observation";
const fields = new Set(["declared_amount", "repair_amount", "incident_date", "estimate_date", "policy_deductible"]);
const observations = {
  damage_visible: "Dommage visible",
  no_damage_visible: "Aucun dommage visible",
  region_not_visible: "Zone hors champ",
  inconclusive: "Observation non concluante",
};

export function WhatIfPanel({ base, evidence, options }: {
  base: string; evidence: Evidence[]; options: ScenarioOptions;
}) {
  const editable = evidence.filter((item) => item.source_type !== "contract" && fields.has(item.field || "") &&
    (typeof item.value === "number" || typeof item.value === "string"));
  const first = editable.find((item) => item.source_type === "form" && item.field === "declared_amount") ?? editable[0];
  const [kind, setKind] = useState<Scenario>(first ? "replace_value" : "add_repair_estimate");
  const [selected, setSelected] = useState(first?.evidence_id || "");
  const [value, setValue] = useState("");
  const [estimateDate, setEstimateDate] = useState("");
  const [currency, setCurrency] = useState("");
  const [basis, setBasis] = useState("");
  const [parts, setParts] = useState<string[]>([]);
  const [part, setPart] = useState(options.parts[0] || "");
  const [status, setStatus] = useState("damage_visible");
  const [damage, setDamage] = useState("unknown");
  const [severity, setSeverity] = useState("unknown");
  const [quality, setQuality] = useState("good");
  const [result, setResult] = useState<WhatIf>();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const original = editable.find((item) => item.evidence_id === selected);
  const dateValue = Boolean(original?.field?.endsWith("_date"));
  const amount = Number(value);
  const validAmount = value.trim() !== "" && Number.isFinite(amount) && amount >= 0;
  const ready = kind === "add_observation" ? Boolean(part)
    : kind === "add_repair_estimate" ? validAmount
    : Boolean(original) && (dateValue ? value !== "" : validAmount);

  async function simulate() {
    if (!ready || busy) return;
    let change: Record<string, unknown>;
    if (kind === "add_repair_estimate") {
      change = { kind, amount, currency: currency || null, estimate_date: estimateDate || null,
        amount_basis: basis || null, parts };
    } else if (kind === "add_observation") {
      change = { kind, part, status, damage_type: damage, severity, image_quality: quality };
    } else {
      change = { kind, evidence_id: selected, value: dateValue ? value : amount };
    }
    setBusy(true);
    setProblem("");
    setResult(undefined);
    try {
      setResult(await post<WhatIf>(`${base}/what-if`, { changes: [change] }));
    } catch (reason) {
      setProblem(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <h2>Simuler une modification</h2>
    <p className="muted">Le moteur réévalue une copie des preuves. La décision publiée reste inchangée.</p>
    <form className="scenario-form" onSubmit={(event) => { event.preventDefault(); void simulate(); }}>
      <fieldset disabled={busy}>
        <label>Scénario<select value={kind} onChange={(event) => {
          setKind(event.target.value as Scenario); setValue(""); setResult(undefined); setProblem("");
        }}>
          <option value="replace_value" disabled={!editable.length}>Remplacer une valeur ou une date</option>
          <option value="add_repair_estimate">Ajouter un devis</option><option value="add_observation">Ajouter une observation</option>
        </select></label>
        {kind === "replace_value" && <div className="scenario-fields">
          <label>Preuve à remplacer<select value={selected} onChange={(event) => { setSelected(event.target.value); setValue(""); }}>
            {editable.map((item) => <option key={item.evidence_id} value={item.evidence_id}>{label(item.field)} · {String(item.value)}</option>)}
          </select></label>
          <label>{dateValue ? "Date hypothétique" : "Montant hypothétique"}
            <input type={dateValue ? "date" : "number"} min={dateValue ? undefined : "0"}
              step={dateValue ? undefined : "0.01"} required value={value} onChange={(event) => setValue(event.target.value)} />
          </label>
        </div>}
        {kind === "add_repair_estimate" && <div className="scenario-fields">
          <label>Montant du devis<input type="number" min="0" step="0.01" required value={value} onChange={(event) => setValue(event.target.value)} /></label>
          <label>Devise<select value={currency} onChange={(event) => setCurrency(event.target.value)}>
            <option value="">Non renseignée</option><option>EUR</option><option>USD</option>
          </select></label>
          <label>Base fiscale<select value={basis} onChange={(event) => setBasis(event.target.value)}>
            <option value="">Non renseignée</option><option>TTC</option><option>HT</option>
          </select></label>
          <label>Date du devis<input type="date" value={estimateDate} onChange={(event) => setEstimateDate(event.target.value)} /></label>
          <label>Pièces concernées<select multiple value={parts} onChange={(event) => setParts(Array.from(event.target.selectedOptions, (item) => item.value))}>
            {options.parts.map((item) => <option key={item} value={item}>{label(item)}</option>)}
          </select></label>
        </div>}
        {kind === "add_observation" && <div className="scenario-fields">
          <label>Élément observé<select value={part} onChange={(event) => setPart(event.target.value)}>
            {options.parts.map((item) => <option value={item} key={item}>{label(item)}</option>)}
          </select></label>
          <label>Visibilité<select value={status} onChange={(event) => setStatus(event.target.value)}>
            {Object.entries(observations).map(([key, value]) => <option value={key} key={key}>{value}</option>)}
          </select></label>
          <label>Type de dommage<select value={damage} onChange={(event) => setDamage(event.target.value)}>
            {options.damage_types.map((item) => <option value={item} key={item}>{label(item)}</option>)}
          </select></label>
          <label>Gravité<select value={severity} onChange={(event) => setSeverity(event.target.value)}>
            {options.severities.map((item) => <option value={item} key={item}>{label(item)}</option>)}
          </select></label>
          <label>Qualité de l’image<select value={quality} onChange={(event) => setQuality(event.target.value)}>
            {options.image_qualities.map((item) => <option value={item} key={item}>{label(item)}</option>)}
          </select></label>
        </div>}
      </fieldset>
      <button type="submit" className="button primary" disabled={!ready || busy}><FlaskConical size={17} />{busy ? "Calcul…" : "Simuler"}</button>
    </form>
    {problem && <ErrorMessage message={problem} />}
    {result && <ScenarioResult result={result} evidence={evidence} />}
  </>;
}

export function ScenarioResult({ result, evidence, declaredAmount }: { result: WhatIf; evidence?: Evidence[]; declaredAmount?: number }) {
  const change = result.changes.find(item => item.evidence_id && item.value != null);
  const original = change && (evidence?.find(row => row.evidence_id === change.evidence_id)?.value ?? declaredAmount);
  return <div className="scenario-result" role="status">
    <Tag>HYPOTHÉTIQUE</Tag><p>Scénario calculé sur une copie de l’analyse.</p>
    {change && <p>{change.evidence_id} · {original != null ? String(original) + " → " : ""}{String(change.value)}</p>}
    <div className="scenario-grid"><div><small>Analyse d’origine</small><strong>{score(result.original.fraud_score)}</strong>
      <Tag value={result.original.route} /><Tag value={result.original.coverage_decision} /><span>Montant éligible · {euros(result.original.eligible_amount_eur)}</span></div>
      <div><small>Résultat hypothétique</small><strong>{score(result.hypothetical_outcome.fraud_score)}</strong>
        <Tag value={result.hypothetical_outcome.route} /><Tag value={result.hypothetical_outcome.coverage_decision} /><span>Montant éligible · {euros(result.hypothetical_outcome.eligible_amount_eur)}</span></div></div>
    {!!result.removed_material_findings.length && <p>Constats levés · {result.removed_material_findings.join(", ")}</p>}
    {result.remaining_material_findings && <p>Constats matériels persistants · {result.remaining_material_findings.join(", ") || "Aucun"}</p>}
    {result.hypothetical_explanation && <p>{result.hypothetical_explanation}</p>}
  </div>;
}
