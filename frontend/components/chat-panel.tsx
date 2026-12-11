"use client";

import { Bot, Download, LoaderCircle, Send } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { AssistantReply, ReasoningResponse, Run } from "@/lib/contracts";
import { download, post, readableError } from "@/lib/http";
import { useResource } from "@/lib/use-resource";
import { euros, label, missingText } from "@/lib/presentation";
import { Empty, ErrorMessage, Loading, Tag } from "./ui";
import { ScenarioResult } from "./what-if-panel";

type ChatTurn = { role: "user"; text: string } | { role: "assistant"; text: string; reply: AssistantReply };

const general = ["Comment fonctionne TrustGate ?", "Analyse CLM-SYN-001 en mode déterministe"];
const selected = ["Pourquoi cette couverture ?", "Comment le montant éligible est-il calculé ?", "Quelles preuves soutiennent la décision ?", "Prépare l’export de la décision", "Rejoue cette analyse"];

function ClaimFacts({run, inspect}: {run: Run; inspect?: (id: string) => void}) {
  const { data, error } = useResource<ReasoningResponse>(`runs/${run.run_id}/reasoning`);
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Loading />;
  return <details className="rule-card"><summary>Repères du moteur · {run.claim_id}</summary>
    {data.fraud && !!data.fraud.contributions.length && <><h3>Contributions FraudDNA</h3>
      {data.fraud.contributions.map(row => <div key={row.rule_id}><strong>{row.rule_id}</strong> · {label(row.category)} · +{row.weight}
        <div className="chip-list">{row.evidence_ids.map(id => <button type="button" key={id} className="chip" disabled={!inspect} onClick={() => inspect?.(id)}>{id}</button>)}</div></div>)}</>}
    <h3>Informations à compléter</h3>
    {run.missing_evidence.map(item => <p key={item}>{missingText(item)}</p>)}
    {data.recommended_actions.map(item => <p key={item.requested_information}><strong>{item.requested_information}</strong> · {item.reason}</p>)}
    {!run.missing_evidence.length && !data.recommended_actions.length && <p>Aucune demande complémentaire enregistrée.</p>}
  </details>;
}

export function ChatPanel({ run, onOpen, onRemember, onInspect }: {
  onInspect?: (id: string) => void; run?: Run; onOpen: (run: Run) => void; onRemember: (run: Run) => void;
}) {
  const { data: config, error: availabilityError } = useResource<{ configured: boolean; model: string | null; provider: "gemini" | "groq" }>("assistant");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState("");
  const [consent, setConsent] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function send() {
    const text = question.trim();
    if (!text || !consent || busy || !config?.configured) return;
    const user: ChatTurn = { role: "user", text };
    const history = turns.slice(-6).map(({ role, text }) => ({ role, text }));
    setQuestion("");
    setProblem("");
    setBusy(true);
    setTurns((previous) => [...previous, user]);
    try {
      const reply = await post<AssistantReply>("assistant", {
        question: text, history, confirm_synthetic: consent, ...(run ? { run_id: run.run_id } : {}),
      });
      if (!active.current) return;
      if (reply.result?.kind === "run") onRemember(reply.result.run);
      setTurns((previous) => [...previous, { role: "assistant", text: reply.answer, reply }]);
    } catch (reason) {
      setProblem(readableError(reason));
    } finally {
      setBusy(false);
    }
  }

  if (run && (run.input_origin !== "catalogue" || !run.published)) {
    return <Empty title="Assistant indisponible pour cette analyse">
      Le contexte transmis au fournisseur se limite aux décisions validées du catalogue synthétique.
    </Empty>;
  }
  if (availabilityError) return <ErrorMessage message={availabilityError} />;
  if (!config) return <Loading />;
  if (!config.configured) return <Empty title="Assistant non configuré">
    Activez VERICLAIM_ASSISTANT_ENABLED dans l’environnement de FastAPI et configurez la clé du fournisseur dans le même fichier.
  </Empty>;

  const provider = config.provider === "groq" ? "Groq" : "Gemini";
  return <section className="chat" aria-label="Assistant VeriClaim">
    <div className="section-head"><div><h2><Bot size={21} /> VeriClaim Copilot</h2>
      <p>{run ? `Contexte du dossier ${run.claim_id}` : "Expliquez le pipeline ou lancez une analyse du catalogue."}</p></div>
      <Tag>{busy ? "Traitement" : "Prêt"} · {provider} · {config.model || ""}</Tag></div>
    <p className="muted">Les explications de l’IA sont consultatives. Le moteur VeriClaim produit les décisions officielles et TrustGate les valide.</p>
    {run && <ClaimFacts key={run.run_id} run={run} inspect={onInspect} />}
    {!turns.length && <div className="chat-suggestions">
      {(run?.route === "fraud_review" ? ["Explique les incohérences et cite leurs preuves", "Décompose l’indice FraudDNA", "Rejoue cette analyse"] : run?.coverage_decision === "undetermined" ? ["Quelles informations manquent ?", "Pourquoi cette orientation ?"] : run?.coverage_decision === "not_covered" ? ["Pourquoi la couverture est-elle exclue ?", "Quelles clauses sont applicables ?", "Prépare l’export de la décision"] : run ? selected : general).map((item) => <button type="button" className="chip" key={item}
        onClick={() => setQuestion(item)}>{item}</button>)}
    </div>}
    {turns.length > 0 && <div className="chat-thread" role="log" aria-live="polite">
      {turns.map((turn, index) => <article key={index} className={`chat-turn ${turn.role}`}>
        <strong>{turn.role === "user" ? "Vous" : "VeriClaim"}</strong><p>{turn.text}</p>
        {turn.role === "assistant" && <>
          {!!turn.reply.citations.length && <div className="chip-list">
            {turn.reply.citations.map((id) => <button key={id} type="button" className="chip" disabled={!onInspect} onClick={() => onInspect?.(id)}>{id}</button>)}
          </div>}
          {turn.reply.result?.kind === "run" && <div className="chat-result">
            <strong>{turn.reply.result.run.claim_id}</strong><Tag value={turn.reply.result.run.marker} /><span>{label(turn.reply.result.run.status)}</span><Tag value={turn.reply.result.run.fraud_risk} /><Tag value={turn.reply.result.run.validation_status === "l3_validated" ? "L3" : turn.reply.result.run.validation_status} /><Tag value={turn.reply.result.run.route} />
            {turn.reply.result.run.eligible_amount_eur !== null && <strong>{euros(turn.reply.result.run.eligible_amount_eur)}</strong>}
            <button type="button" className="text-button" onClick={() => {
              if (turn.reply.result?.kind === "run") onOpen(turn.reply.result.run);
            }}>Ouvrir l’analyse</button>
          </div>}
          {turn.reply.result?.kind === "replay" && <div className="chat-result"><strong>Rejeu du moteur</strong>
            <Tag>{turn.reply.result.identical ? "Identique à l’original" : "Écart détecté"}</Tag></div>}
          {turn.reply.result?.kind === "download" && <button type="button" className="button secondary" onClick={() => {
            if (turn.reply.result?.kind === "download") download(turn.reply.result.name, turn.reply.result.payload);
          }}><Download size={16} /> Télécharger le JSON</button>}
          {turn.reply.result?.kind === "what_if" && <ScenarioResult declaredAmount={run?.facts.declared_amount} result={turn.reply.result.outcome} />}
        </>}
      </article>)}
    </div>}
    {problem && <ErrorMessage message={problem} />}
    <form className="chat-form" onSubmit={(event) => { event.preventDefault(); void send(); }}>
      <label className="chat-consent"><input type="checkbox" checked={consent} disabled={busy}
        onChange={(event) => setConsent(event.target.checked)} />
        Données synthétiques uniquement. J’autorise l’envoi de ma question, des derniers messages et du contexte synthétique à {provider}. N’ajoutez aucune donnée personnelle.</label>
      <label className="sr-only" htmlFor="assistant-question">Question ou action</label>
      <div><textarea id="assistant-question" maxLength={600} rows={2} disabled={busy} value={question}
        onChange={(event) => setQuestion(event.target.value)} placeholder="Que voulez-vous expliquer ou exécuter ?" />
        <button type="submit" className="button primary" disabled={busy || !consent || !question.trim()}>
          {busy ? <LoaderCircle size={17} className="spin" /> : <Send size={17} />}<span>{busy ? "En cours…" : "Envoyer"}</span></button></div>
    </form>
  </section>;
}
