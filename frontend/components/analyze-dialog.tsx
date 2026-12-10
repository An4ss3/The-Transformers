"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, FlaskConical, Image, LoaderCircle, Play, ShieldCheck, X, Zap } from "lucide-react";
import type { Claim, LivePlan, Mode, Run } from "@/lib/contracts";
import { post, readableError, request } from "@/lib/http";
import { ErrorMessage } from "./ui";

const options = [
  { value: "deterministic", label: "Déterministe", detail: "Formulaire et documents, hors ligne", icon: ShieldCheck },
  { value: "simulation", label: "Simulation", detail: "Observations visuelles scriptées", icon: FlaskConical },
  { value: "live", label: "Gemini en direct", detail: "Inférence sur les pièces nécessaires", icon: Image },
] as const;

export function AnalyzeDialog({ claims, initialId, close, onRun }: {
  claims: Claim[]; initialId: string; close: () => void; onRun: (run: Run) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [claimId, setClaimId] = useState(initialId);
  const [mode, setMode] = useState<Mode>("deterministic");
  const [plan, setPlan] = useState<LivePlan>();
  const [planError, setPlanError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  useEffect(() => {
    if (mode !== "live" || !claimId) return;
    const controller = new AbortController();
    request<LivePlan>(`claims/${encodeURIComponent(claimId)}/live-plan`, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setPlan(result); })
      .catch((reason) => { if (!controller.signal.aborted) setPlanError(readableError(reason)); });
    return () => controller.abort();
  }, [claimId, mode]);

  function resetPlan() {
    setPlan(undefined);
    setPlanError("");
    setConfirmed(false);
  }

  async function analyze() {
    if (!claimId || busy || (mode === "live" && (!confirmed || !plan?.gemini_configured))) return;
    setBusy(true);
    setError("");
    try {
      const run = await post<Run>("claims/analyze", {
        claim_id: claimId, mode,
        ...(mode === "live" && plan ? { confirm_live_synthetic: confirmed, max_attempts: plan.max_attempts } : {}),
      });
      onRun(run);
    } catch (reason) {
      setError(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="analysis-dialog" aria-labelledby="analysis-title"
      onCancel={(event) => { event.preventDefault(); if (!busy) close(); }}>
      <form onSubmit={(event) => { event.preventDefault(); void analyze(); }}>
        <div className="dialog-header">
          <div className="icon-block"><Zap size={20} /></div>
          <button type="button" className="icon-button" aria-label="Fermer" onClick={close} disabled={busy}><X size={21} /></button>
        </div>
        <h2 id="analysis-title">Nouvelle analyse</h2>
        <label className="field-label" htmlFor="analysis-claim">Dossier de sinistre</label>
        <div className="select-wrap">
          <select id="analysis-claim" value={claimId} disabled={busy} onChange={(event) => {
            setClaimId(event.target.value); resetPlan();
          }}>
            {claims.map((item) => <option key={item.claim_id} value={item.claim_id}>{item.claim_id}</option>)}
          </select><ChevronDown size={16} />
        </div>
        <fieldset disabled={busy} className="mode-list">
          <legend className="field-label">Mode d’exécution</legend>
          {options.map(({ value, label, detail, icon: Icon }) => (
            <label className="mode-option" key={value}>
              <input type="radio" name="analysis-mode" checked={mode === value} onChange={() => { setMode(value); resetPlan(); }} />
              <Icon size={17} /><span><strong>{label}</strong><small>{detail}</small></span>
            </label>
          ))}
        </fieldset>
        {mode === "live" && <div className="live-budget">
          {planError ? <ErrorMessage message={planError} /> : plan ? (
            plan.gemini_configured ? <>
              <p>{plan.model || "Gemini"} · plafond de {plan.max_attempts} tentative(s).</p>
              <label><input type="checkbox" checked={confirmed} disabled={busy}
                onChange={(event) => setConfirmed(event.target.checked)} /> Je confirme l’usage de données synthétiques et d’un projet Gemini gratuit.</label>
            </> : <p>Gemini doit être configuré dans l’API avant une exécution en direct.</p>
          ) : <p>Calcul du budget…</p>}
        </div>}
        {error && <ErrorMessage message={error} />}
        <div className="dialog-footer">
          <button type="button" className="button secondary" onClick={close} disabled={busy}>Annuler</button>
          <button type="submit" className="button primary" disabled={!claimId || busy || (mode === "live" && (!confirmed || !plan?.gemini_configured))}>
            {busy ? <LoaderCircle size={16} className="spin" /> : <Play size={16} />}
            {busy ? "Analyse en cours…" : "Lancer l’analyse"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
