"use client";

import { useState } from "react";
import type { Run, Workspace } from "@/lib/contracts";
import { post, readableError } from "@/lib/http";
import { EvidencePanel } from "./run-panel";
import { ChatPanel } from "./chat-panel";
import { ErrorMessage, Tag } from "./ui";

type Props = { workspace: Workspace; onOpen: (run: Run) => void; onRemember: (run: Run) => void };

export function CopilotWorkspace({ workspace, onOpen, onRemember }: Props) {
  const [claimId, select] = useState("");
  const [citation, setCitation] = useState<{runId: string; id: string}>();
  const [mode, setMode] = useState("deterministic");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = workspace.runs.filter(item => item.claim_id === claimId && item.input_origin === "catalogue"
    && item.published && item.validation_status === "l3_validated").sort((a, b) => b.created_at.localeCompare(a.created_at))[0];

  async function analyze() {
    if (!claimId || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await post<Run>("claims/analyze", { claim_id: claimId, mode });
      onRemember(result);
      if (!result.published) setError("Analyse terminée sans décision publiée. Consultez son audit dans Analyses.");
    } catch (reason) {
      setError(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <h2>VeriClaim Copilot</h2>
    <p>Sélectionnez un dossier pour explorer sa décision et ses preuves. La sélection et l’analyse locale fonctionnent sans appel au fournisseur IA.</p>
    <section className="copilot-context" aria-label="Contexte de l’assistant">
      <label>Dossier du catalogue<select disabled={busy} value={claimId} onChange={event => {
        select(event.target.value); setCitation(undefined); setError("");
      }}><option value="">Choisir un dossier</option>
        {workspace.claims.map(claim => <option key={claim.claim_id}>{claim.claim_id}</option>)}</select></label>
      {run ? <><Tag value={run.marker} /><span>{run.run_id}</span><Tag value="L3" />
        <button type="button" className="button secondary" onClick={() => onOpen(run)}>Ouvrir l’analyse validée</button></> :
        claimId && <><label>Mode demandé<select value={mode} disabled={busy} onChange={event => setMode(event.target.value)}>
          <option value="deterministic">Déterministe</option><option value="simulation">Simulation</option></select></label>
          <button type="button" className="button primary" disabled={busy} onClick={() => void analyze()}>{busy ? "Analyse en cours…" : "Analyser ce dossier"}</button></>}
    </section>
    {error && <ErrorMessage message={error} />}
    {(!claimId || run) && <ChatPanel key={run?.run_id ?? "general"} run={run} onOpen={onOpen} onInspect={run ? id => setCitation({runId: run.run_id, id}) : undefined}
      onRemember={item => { onRemember(item); select(item.claim_id); }} />}
    {run && citation?.runId === run.run_id && <section aria-label="Preuve citée">
      <button className="text-button" onClick={() => setCitation(undefined)}>Fermer la preuve</button>
      <EvidencePanel key={citation.id} base={`runs/${run.run_id}`} run={run} initialQuery={citation.id} />
    </section>}
  </>;
}
