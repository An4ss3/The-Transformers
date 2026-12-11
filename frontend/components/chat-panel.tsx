"use client";

import { Bot, Download, LoaderCircle, Send } from "lucide-react";
import { useState } from "react";
import type { AssistantReply, Run } from "@/lib/contracts";
import { download, post, readableError } from "@/lib/http";
import { useResource } from "@/lib/use-resource";
import { euros } from "@/lib/presentation";
import { Empty, ErrorMessage, Loading, Tag } from "./ui";
import { ScenarioResult } from "./what-if-panel";

type ChatTurn = { role: "user"; text: string } | { role: "assistant"; text: string; reply: AssistantReply };

const general = ["Comment fonctionne TrustGate ?", "Analyse CLM-SYN-001 en mode déterministe"];
const selected = ["Pourquoi cette orientation ?", "Prépare l’export de la décision", "Rejoue cette analyse"];

export function ChatPanel({ run, onOpen, onRemember }: {
  run?: Run; onOpen: (run: Run) => void; onRemember: (run: Run) => void;
}) {
  const { data: config, error: availabilityError } = useResource<{ configured: boolean; model: string | null; provider: "gemini" | "groq" }>("assistant");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState("");
  const [consent, setConsent] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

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
    <div className="section-head"><div><h2><Bot size={21} /> Assistant VeriClaim</h2>
      <p>{run ? `Contexte du dossier ${run.claim_id}` : "Expliquez le pipeline ou lancez une analyse du catalogue."}</p></div>
      <Tag value="LIVE">{provider} · {config.model || ""}</Tag></div>
    {!turns.length && <div className="chat-suggestions">
      {(run ? selected : general).map((item) => <button type="button" className="chip" key={item}
        onClick={() => setQuestion(item)}>{item}</button>)}
    </div>}
    {turns.length > 0 && <div className="chat-thread" role="log" aria-live="polite">
      {turns.map((turn, index) => <article key={index} className={`chat-turn ${turn.role}`}>
        <strong>{turn.role === "user" ? "Vous" : "VeriClaim"}</strong><p>{turn.text}</p>
        {turn.role === "assistant" && <>
          {!!turn.reply.citations.length && <div className="chip-list">
            {turn.reply.citations.map((id) => <span key={id} className="chip plain">{id}</span>)}
          </div>}
          {turn.reply.result?.kind === "run" && <div className="chat-result">
            <Tag value={turn.reply.result.run.route} />
            {turn.reply.result.run.eligible_amount_eur !== null && <strong>{euros(turn.reply.result.run.eligible_amount_eur)}</strong>}
            <button type="button" className="text-button" onClick={() => {
              if (turn.reply.result?.kind === "run") onOpen(turn.reply.result.run);
            }}>Ouvrir l’analyse</button>
          </div>}
          {turn.reply.result?.kind === "download" && <button type="button" className="button secondary" onClick={() => {
            if (turn.reply.result?.kind === "download") download(turn.reply.result.name, turn.reply.result.payload);
          }}><Download size={16} /> Télécharger le JSON</button>}
          {turn.reply.result?.kind === "what_if" && <ScenarioResult result={turn.reply.result.outcome} />}
        </>}
      </article>)}
    </div>}
    {problem && <ErrorMessage message={problem} />}
    <form className="chat-form" onSubmit={(event) => { event.preventDefault(); void send(); }}>
      <label className="chat-consent"><input type="checkbox" checked={consent} disabled={busy}
        onChange={(event) => setConsent(event.target.checked)} />
        J’autorise l’envoi de ma question, des derniers messages et du contexte synthétique à {provider}. N’ajoutez aucune donnée personnelle.</label>
      <label className="sr-only" htmlFor="assistant-question">Question ou action</label>
      <div><textarea id="assistant-question" maxLength={600} rows={2} disabled={busy} value={question}
        onChange={(event) => setQuestion(event.target.value)} placeholder="Que voulez-vous expliquer ou exécuter ?" />
        <button type="submit" className="button primary" disabled={busy || !consent || !question.trim()}>
          {busy ? <LoaderCircle size={17} className="spin" /> : <Send size={17} />}<span>{busy ? "En cours…" : "Envoyer"}</span></button></div>
    </form>
  </section>;
}
