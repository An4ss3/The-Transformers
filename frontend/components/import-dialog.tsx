"use client";

import { useEffect, useRef, useState } from "react";
import { FileUp, LoaderCircle, X } from "lucide-react";
import type { Mode, Run } from "@/lib/contracts";
import { readableError, request } from "@/lib/http";
import { ErrorMessage } from "./ui";

const estimateLimit = 256 * 1024;
const attachmentLimit = 5 * 1024 * 1024;

export function ImportDialog({ close, onRun }: { close: () => void; onRun: (run: Run) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [claim, setClaim] = useState<File>();
  const [attachments, setAttachments] = useState<File[]>([]);
  const [mode, setMode] = useState<Mode>("deterministic");
  const [runId, setRunId] = useState("");
  const [cap, setCap] = useState("4");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempts = Number(cap);
  const canRun = Boolean(claim) && !busy && (mode !== "live" ||
    (confirm && cap !== "" && Number.isInteger(attempts) && attempts >= 0 && attempts <= 50));

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  async function analyze() {
    if (!claim || !canRun) return;
    setError("");
    if (claim.size > estimateLimit) {
      setError("Le dossier JSON dépasse 256 Kio.");
      return;
    }
    if (attachments.length > 8 || attachments.some((file) => file.size > attachmentLimit)) {
      setError("Huit pièces au maximum, chacune de 5 Mio ou moins.");
      return;
    }
    const data = new FormData();
    data.set("claim", claim);
    for (const file of attachments) data.append("attachments", file);
    data.set("mode", mode);
    if (runId.trim()) data.set("claim_id", runId.trim());
    if (mode === "live") {
      data.set("confirm_live_synthetic", "true");
      data.set("max_attempts", String(attempts));
    }
    setBusy(true);
    try {
      onRun(await request<Run>("claims/upload", { method: "POST", body: data }));
    } catch (reason) {
      setError(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="analysis-dialog" aria-labelledby="import-title"
    onCancel={(event) => { event.preventDefault(); if (!busy) close(); }}>
    <form onSubmit={(event) => { event.preventDefault(); void analyze(); }}>
      <div className="dialog-header"><div className="icon-block"><FileUp size={20} /></div>
        <button type="button" className="icon-button" aria-label="Fermer" onClick={close} disabled={busy}><X size={21} /></button></div>
      <h2 id="import-title">Importer un dossier</h2>
      <p className="muted import-hint">Joignez le JSON et les fichiers qu’il référence par leur nom. Utilisez des données synthétiques.</p>
      <label className="field-label" htmlFor="import-claim">Dossier JSON</label>
      <input id="import-claim" type="file" accept=".json" required disabled={busy}
        onChange={(event) => setClaim(event.target.files?.[0])} />
      <label className="field-label" htmlFor="import-attachments">Pièces jointes · 8 maximum</label>
      <input id="import-attachments" type="file" accept=".pdf,.txt,.png,.jpg,.jpeg,.svg" multiple disabled={busy}
        onChange={(event) => setAttachments(Array.from(event.target.files || []))} />
      <label className="field-label" htmlFor="import-id">Identifiant du dossier (facultatif)</label>
      <input id="import-id" value={runId} spellCheck={false} disabled={busy} maxLength={100}
        onChange={(event) => setRunId(event.target.value)} placeholder="Premier dossier si vide" />
      <label className="field-label" htmlFor="import-mode">Mode d’analyse</label>
      <select id="import-mode" value={mode} disabled={busy} onChange={(event) => {
        setMode(event.target.value as Mode); setConfirm(false);
      }}>
        <option value="deterministic">Déterministe</option><option value="simulation">Simulation</option>
        <option value="live">Gemini en direct</option>
      </select>
      {mode === "live" && <div className="live-budget">
        <label htmlFor="import-budget">Plafond de tentatives Gemini</label>
        <input type="number" id="import-budget" min={0} max={50} step={1} value={cap}
          onChange={(event) => setCap(event.target.value)} disabled={busy} />
        <label><input type="checkbox" checked={confirm} disabled={busy} onChange={(event) => setConfirm(event.target.checked)} />
          Je confirme l’envoi de pièces synthétiques à un projet Gemini gratuit.</label>
      </div>}
      {error && <ErrorMessage message={error} />}
      <div className="dialog-footer">
        <button type="button" className="button secondary" onClick={close} disabled={busy}>Annuler</button>
        <button type="submit" className="button primary" disabled={!canRun}>
          {busy ? <LoaderCircle size={16} className="spin" /> : <FileUp size={16} />}{busy ? "Analyse en cours…" : "Importer et analyser"}
        </button>
      </div>
    </form>
  </dialog>;
}
