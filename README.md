# VeriClaim | The Transformers

**Evidence-First Insurance Intelligence**: *Every decision has a proof. Every doubt has a reason.*

AXA HackShield Graduate Hackathon 2026 · Data & AI Challenge (AXA × SecDojo) · team **The Transformers**
(@An4ss3, @Yahya-tlemcani) · submission branch `BRANCH_The-Transformers`.

**Problem.** An auto claim arrives as a form, a repair estimate, photos and a policy. A claims handler must
check every piece against the contract and against each other, and explain the outcome. **Solution.**
VeriClaim turns that file into a traceable decision. Agents extract typed evidence into an EvidenceStore,
a deterministic engine checks it against the contract and across modalities, FraudDNA computes an
explainable risk index, and BlindJudge decides from a frozen evidence snapshot only. TrustGate L1/L2/L3
blocks any unjustified decision before publication. Uncertainty goes to human review with its exact reason.
VeriClaim helps investigate a claim; it does not prove fraud.

| Deliverable | Path |
|---|---|
| Technical report (French, PDF) | [docs/VeriClaim_Rapport_Technique.pdf](docs/VeriClaim_Rapport_Technique.pdf) (source: [docs/report/build_report.py](docs/report/build_report.py)) |
| Submission manifest | [docs/M6_SUBMISSION.md](docs/M6_SUBMISSION.md) |
| Official schema | [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json) |
| Example official output | [results/example-decision.json](results/example-decision.json) |
| Final release gate | [results/m5/review-m6/evaluation-final-release.json](results/m5/review-m6/evaluation-final-release.json) |
| Benchmark artifacts | [results/m5/benchmark-summary.json](results/m5/benchmark-summary.json), [results/m5/per-case-results.json](results/m5/per-case-results.json) |
| Evaluation protocol | [docs/M5_EVALUATION.md](docs/M5_EVALUATION.md), [docs/M5_LIVE_BENCHMARK.md](docs/M5_LIVE_BENCHMARK.md) |

![Architecture](docs/report/assets/architecture.png)

## Main innovations

Structured evidence intelligence (EvidenceStore with provenance and explicit gaps) · multimodal extraction
(form, document, vision) · Hierarchical Evidence Matching (orientation ambiguity is not a contradiction) ·
Contract Intelligence (relevance is not applicability) · CrossCheck · EvidenceGraph · FraudDNA (heuristic
index, not a probability) · BlindJudge · TrustGate L1/L2/L3 · Resolution Advisor · What-If (isolated copy,
marked HYPOTHETICAL) · Decision Replay · VeriClaim Copilot (optional conversational action assistant).

## Architecture

| Layer | Implementation | Role |
|---|---|---|
| Workspace (primary) | Next.js 16 / React / TypeScript in [frontend/](frontend/) | French UI; computes no decision, score or amount |
| Gateway | Next.js server route `/gateway/[...path]` | relays a closed list of routes to FastAPI; rejects cross-origin writes |
| API | FastAPI `vericlaim.api.main` (19 endpoints, OpenAPI at `/docs`) | validates input, calls the shared coordinator |
| Alternative UI | Streamlit [app/main.py](app/main.py) | calls the shared coordinator **directly**, not through FastAPI |
| Engine | [src/vericlaim/](src/vericlaim/): Form / Document / Vision agents, EvidenceStore, Contract Intelligence, CrossCheck, EvidenceGraph, FraudDNA, BlindJudge, TrustGate | sole source of official decisions |
| Extraction AI (optional) | Gemini vision | produces typed evidence, never a decision |
| Assistant AI (optional) | Gemini or Groq, off by default | produces a JSON action plan that FastAPI validates; no decision authority |

Execution markers: `DETERMINISTIC` (no model, no network; images not observed), `SIMULATED` (scripted
visual observations, always marked), `LIVE` / `LIVE-PARTIAL` (genuine Gemini inference), `LIVE-DEGRADED`
(inference needed but failed, never replaced by simulation), `LIVE-NO-CALL` (no piece needed the model).

## Quick start (offline, no API key)

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.9 with npm (tested with Node 24.15 / npm 11.12).

```powershell
# Windows PowerShell
git clone https://github.com/An4ss3/The-Transformers.git
cd The-Transformers
git checkout BRANCH_The-Transformers
uv sync --locked

# Terminal 1: API
uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8011

# Terminal 2: Next.js workspace
cd frontend
npm ci
npm run build
$env:VERICLAIM_API_URL = "http://127.0.0.1:8011"; $env:NEXT_TELEMETRY_DISABLED = "1"
npx next start --hostname 127.0.0.1 -p 3011
```

```bash
# Linux / macOS (terminal 2)
cd frontend && npm ci && npm run build
VERICLAIM_API_URL=http://127.0.0.1:8011 NEXT_TELEMETRY_DISABLED=1 npx next start --hostname 127.0.0.1 -p 3011
```

Open **http://127.0.0.1:3011** (API docs: http://127.0.0.1:8011/docs). In **Dossiers**, open or analyse
`CLM-SYN-001`: covered, automatic, **1 550 EUR** eligible after deductible. `CLM-SYN-002` shows human review
(no estimate), `CLM-SYN-003` fraud review (index 0.65) and its What-If tab.

Simpler alternative (Streamlit, English UI, no Node.js needed):

```powershell
uv run streamlit run app/main.py --server.port 8512 --server.address 127.0.0.1   # http://127.0.0.1:8512
```

Analysis history is held in memory and disappears when the backend restarts. This is a local single-user
prototype without authentication or per-customer authorization.

| Next.js: SYN-001 decision | Next.js: SYN-003 What-If |
|---|---|
| ![SYN-001](docs/report/screenshots-next/02-syn001-decision.png) | ![What-If](docs/report/screenshots-next/16-syn003-whatif-result.png) |

## VeriClaim Copilot (optional assistant)

Natural-language request → Gemini or Groq → strict JSON plan → server-side validation → controlled
backend action → existing VeriClaim pipeline → validated result. The model interprets; it never decides
coverage, routing or amount. Supported actions: `answer`, `analyze`, `open`, `replay`, `export_decision`,
`export_evidence`, `what_if_amount`.

Disabled by default. No key is needed for the core application. To enable, put placeholders in a local
`.env` (never committed; see [.env.example](.env.example)) and restart the API:

```dotenv
VERICLAIM_ASSISTANT_ENABLED=true
VERICLAIM_ASSISTANT_PROVIDER=groq        # or gemini
GROQ_API_KEY=<your-groq-key>             # Groq only
GEMINI_API_KEY=<your-gemini-key>         # Gemini only (also used for live vision)
GEMINI_MODEL=<gemini-model-id>
VERICLAIM_ASSISTANT_MODEL=               # default for Groq: openai/gpt-oss-120b
```

Safeguards enforced server-side and covered by tests: explicit consent per request; synthetic catalogue
claims only (imported claims are refused before any model call); keys stay on the server; one request at a
time; no silent provider fallback; strict plan fields (no `live` mode, no cross-claim export); every
citation must belong to the selected analysis; **a dossier answer without a selected analysis is refused**;
a general answer cannot name a specific claim; client-supplied chat history authorizes nothing. AI
explanations are advisory: official decisions are produced by VeriClaim and validated by TrustGate. Use
synthetic claims only; never enter personal or confidential data. These checks cover structure,
identifiers and scope, not the meaning of every sentence.

Verification status: the Groq and Gemini adapters and all actions are verified locally with **mocked
providers** only. Genuine Groq runs (SYN-001 analysis, replay, exports, SYN-003 What-If 0.65 → 0.30) are
**teammate-reported** and have no recorded trace in this repository.

## Evaluation (synthetic data, each experiment reported separately)

| Experiment | Result |
|---|---|
| Official claims, deterministic / simulation | 4/4 and 4/4; all validated by TrustGate L3 |
| Generalization, 44 team-written scenarios | 42/44 full match; coverage 44/44; routing 43/44; 22/22 automatic decisions correct |
| Fraud review on the 44 scenarios | precision 6/6 (100 %), recall 6/7 (85.71 %), F1 92.31 %; assessed 40/44 (4 abstentions, never counted as true negatives) |
| Human-review rate on the 44 scenarios | automatic 22/44 (50 %), human review 16/44 (36.4 %), fraud review 6/44 (13.6 %), manual total 22/44 (50 %) |
| Release gate, 16 cases | 16/16 |
| TrustGate mutations (two separate experiments) | 163/163 and 38/38 invalid decisions rejected |
| Scripted visual controls | 15/16 |
| Genuine Gemini run (historical, 1 run) | 3/4; 1 of 6 calls succeeded (5 × HTTP 503); SYN-001 sent to human review after a model orientation error |
| Security | 38/38 tested threats covered by passing tests |
| Final release tree | 783 tests passed, 0 failed, 0 skipped; 94 % branch coverage; 30/30 acceptance; release gate PASS |

These figures do not measure real-world accuracy: the official cases were known during development, the
scenarios were written with knowledge of the rules, and no real photograph was evaluated. Latency, cost
and per-experiment provenance (OS, revision) are in the technical report.

## Reproducibility

```powershell
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch            # full suite
uv run pytest -p no:cacheprovider -m acceptance                            # acceptance
uv run python scripts/m5_evaluate.py --out results/m5/new-release-evaluation.json
uv run python scripts/m5_benchmark.py --out-dir results/m5/new-benchmark
uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/new-live-replay
cd frontend; npm run lint; npm run typecheck; npm run build
```

All commands run offline and write to new paths; they never overwrite historical records. The historical
live run is replayed offline from saved evidence. A new genuine Gemini run needs a key: see
[docs/QUICKSTART.md](docs/QUICKSTART.md).

## Code layout

```text
frontend/            Next.js workspace and server-side gateway
app/                 Streamlit alternative workspace
src/vericlaim/       ingestion, agents, evidence, retrieval, consistency, fraud, decision, trust, pipeline, api, assistant
evaluation/          M3, M4, M5 evaluations (only place that reads labels, with the tests)
scripts/             end-to-end and evaluation CLIs
results/             measured artifacts (example-decision, m3, m4, m5)
docs/                report, protocols, security, submission manifest
tests/               783 tests (pytest)
```

## Limitations

Synthetic data only; few positive fraud cases; FraudDNA uncalibrated with a sensitive threshold; genuine
vision measured on one drawing (orientation error); provider availability (5 × 503); assistant verified
with mocked providers only; part of the engine's explanation text remains English in the French UI; local
prototype without authentication or persistence.

---

# Kit officiel du hackathon

Le contenu ci-dessous est celui du kit de départ fourni par les organisateurs.

## Demarrage rapide

1. Lire [BRIEF.md](BRIEF.md), puis choisir un niveau d'ambition.
2. Prendre connaissance du contrat [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json).
3. Executer la chaine sur [data/sample-claim](data/sample-claim/).
4. Mesurer le resultat avec [EVALUATION.md](EVALUATION.md).
5. Pour noter les equipes, suivre [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md).
6. Completer [SUBMISSION.md](SUBMISSION.md) avant la soutenance.
7. Pour le workflow des branches et les acces directs, suivre [COLLABORATION.md](COLLABORATION.md).
8. Pour les resultats et metriques a fournir, suivre [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md).

## Travail demande aux equipes

Construire un prototype qui transforme un dossier de sinistre automobile en decision exploitable et verifiable.

Le prototype doit au minimum :

- recevoir et valider un dossier de sinistre ;
- analyser au moins deux modalites, par exemple formulaire + image ou formulaire + document ;
- produire des conclusions structurees dans l'EvidenceStore ;
- rechercher les clauses pertinentes du contrat et citer les preuves utilisees ;
- calculer un score de risque de fraude avec des signaux explicables ;
- prendre une decision ou orienter le dossier vers une revue humaine ;
- gerer au moins un fichier manquant, une information contradictoire ou une sortie invalide ;
- fournir une demonstration, des tests et des mesures ;
- documenter les choix techniques, les limites, la latence et le cout estime.

Les equipes peuvent choisir le niveau de base, intermediaire ou avance decrit dans [BRIEF.md](BRIEF.md). Elles doivent privilegier une chaine complete et mesuree plutot qu'une couverture superficielle de toutes les modalites.

## Dataset principal recommande

Le projet recommande **VehiDE** pour l'analyse des dommages automobiles. Il contient environ 13 945 photos haute resolution et plus de 32 000 instances annotees. La page du dataset indique une licence Apache 2.0. Les instructions de telechargement reproductibles sont dans [data/vehide/README.md](data/vehide/README.md).

Les images ne sont pas incluses dans GitHub en raison de leur taille ; chaque equipe les telecharge localement.

Le pack de cas synthetiques inclut aussi des declarations, polices, clauses de contrat et resultats attendus pour tester le flux complet : [data/synthetic-dataset/README.md](data/synthetic-dataset/README.md).



## Principes non negociables

- Les donnees de demonstration sont synthetiques : ne jamais deposer de donnees personnelles reelles.
- L'arbitre ne lit que l'EvidenceStore, jamais les pieces brutes.
- Toute affirmation de decision doit citer un `evidence_id` existant.
- Une sortie invalide doit etre rejetee explicitement et rester observable.
- Les secrets restent dans un fichier `.env` local et ne sont jamais commites.

## Structure

```text
BRIEF.md                 Sujet et objectifs
ARCHITECTURE.md          Architecture cible et flux de demo
DATASETS.md              Donnees autorisees et regles de confidentialite
EVALUATION.md            Mesures et grille de notation
SUBMISSION.md            Checklist de rendu des equipes
EVALUATOR_GUIDE.md       Procedure de notation commune
contracts/               Contrats JSON de l'interface entre agents
data/sample-claim/       Dossier synthetique de demonstration
data/synthetic-dataset/  Cas, polices et contrat synthetiques
data/vehide/             Instructions pour le dataset image principal
```

## Services optionnels

Une implementation locale est acceptable. Les services suivants sont facultatifs : un fournisseur LLM, Supabase pour la persistance et Langfuse pour la tracabilite. Les equipes doivent documenter leurs choix et les limites de leur prototype.

## Licence des donnees

Chaque equipe doit verifier la licence des jeux de donnees externes utilises et l'indiquer dans sa presentation. Le dossier `data/sample-claim` est synthetique et fourni uniquement pour la demonstration.