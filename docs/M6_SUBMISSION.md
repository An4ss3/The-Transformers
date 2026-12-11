# M6 - Dossier de rendu VeriClaim (version finale)

- **Équipe** The Transformers (@An4ss3, @Yahya-tlemcani)
- **Produit** VeriClaim — Evidence-First Insurance Intelligence. *Every decision has a proof. Every doubt has a reason.*
- **Concours** AXA HackShield Graduate Hackathon 2026 — Data & AI Challenge
- **Dépôt** https://github.com/An4ss3/The-Transformers
- **Branche de rendu** `BRANCH_The-Transformers` (fork de l'équipe ; `main` inchangé)
- **Révision de rendu** : le commit de publication qui contient ce fichier. Il intègre les contributions
  des deux développeurs (fusion `cef05aa` de `471ca2c` et `be36069`) et les corrections finales.
- **Provenance des vérifications**
  - Vérification finale (arbre de publication) : 783 tests, 30/30 acceptation, porte de publication PASS
    ([../results/m5/review-m6/evaluation-final-release.json](../results/m5/review-m6/evaluation-final-release.json)).
  - Revue indépendante avant corrections (`cef05aa`) : [../results/m5/review-m6/evaluation-cef05aa.json](../results/m5/review-m6/evaluation-cef05aa.json).
  - Historique : clone propre `fd42df6` (Windows, 770 tests) ; porte de publication `861b3c3` (Windows) ;
    porte `aa02230` (Ubuntu). Ces artefacts ne sont pas réétiquetés.

## Interfaces

| Interface | Lancement | URL |
| --- | --- | --- |
| API FastAPI | `uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8011` | http://127.0.0.1:8011/docs |
| Espace Next.js (principal) | `cd frontend; npm ci; npm run build; $env:VERICLAIM_API_URL="http://127.0.0.1:8011"; npx next start --hostname 127.0.0.1 -p 3011` | http://127.0.0.1:3011 |
| Streamlit (alternative) | `uv run streamlit run app/main.py --server.port 8512 --server.address 127.0.0.1` | http://127.0.0.1:8512 |

Streamlit appelle directement le coordinateur partagé ; Next.js passe par sa passerelle serveur puis FastAPI.

## Fournisseurs d'IA

| Usage | Fournisseur | Configuration | État |
| --- | --- | --- | --- |
| Extraction visuelle | Gemini (optionnel) | `GEMINI_API_KEY`, `GEMINI_MODEL` | essai réel historique (1 exécution, 3/4) |
| Assistant VeriClaim Copilot | Gemini ou Groq (optionnel, désactivé) | `VERICLAIM_ASSISTANT_ENABLED`, `VERICLAIM_ASSISTANT_PROVIDER`, `GROQ_API_KEY`, `VERICLAIM_ASSISTANT_MODEL` (Groq : `openai/gpt-oss-120b` par défaut) | vérifié avec fournisseur simulé ; essais Groq réels rapportés par l'équipe, sans trace dans le dépôt |

Aucune clé n'est nécessaire pour le produit. Les clés restent dans un `.env` local jamais versionné.

## Pièces du rendu

| Pièce | Chemin |
| --- | --- |
| Rapport technique (PDF, 26 pages, version publique) | [VeriClaim_Rapport_Technique.pdf](VeriClaim_Rapport_Technique.pdf) |
| Source reproductible du rapport | [report/build_report.py](report/build_report.py) (`uv run python docs/report/build_report.py`) |
| Captures réelles Streamlit / Next.js | [report/screenshots/](report/screenshots/), [report/screenshots-next/](report/screenshots-next/), [review/screenshots/](review/screenshots/) |
| Rapports préliminaires de Yahya, conservés | [archive/](archive/) |
| README (installation, lancement, assistant, résultats) | [../README.md](../README.md) |
| Code Next.js / assistant | [../frontend/](../frontend/), [../src/vericlaim/assistant/](../src/vericlaim/assistant/) |
| Décision exemple officielle | [../results/example-decision.json](../results/example-decision.json) |
| Schéma EvidenceStore | [../contracts/evidence-store.schema.json](../contracts/evidence-store.schema.json) |
| Benchmark M5 (44 scénarios, acceptation, sécurité, ablations, figures) | [../results/m5/](../results/m5/), [M5_EVALUATION.md](M5_EVALUATION.md) |
| Essai Gemini réel et analyse | [../results/m5/live-baseline/run-01/](../results/m5/live-baseline/run-01/), [M5_LIVE_BENCHMARK.md](M5_LIVE_BENCHMARK.md) |
| Protocoles et sécurité | [M5_EXPERIMENT_PROTOCOL.md](M5_EXPERIMENT_PROTOCOL.md), [M5_HANDOFF.md](M5_HANDOFF.md), [M5_SECURITY.md](M5_SECURITY.md) |
| Conformité aux exigences | [../results/m5/submission-compliance.json](../results/m5/submission-compliance.json) |

## Vérification finale (arbre de publication)

| Contrôle | Résultat |
| --- | --- |
| `uv lock --check`, `uv sync --locked`, ruff check / format, `git diff --check` | OK |
| Suite complète `pytest --cov=vericlaim --cov-branch` | 783 réussis, 0 échec, 0 ignoré, 0 erreur ; couverture de branches 94 % ; 95 s |
| Acceptation `-m acceptance` | 30/30 |
| Porte de publication `scripts/m5_evaluate.py` | PASS (official_modes, frozen_synthetic_cases, extraction, trustgate, latency_runs) |
| Empreintes de l'essai réel `results/m5/live-baseline/run-01` | 16/16 intactes |
| Next.js `npm run lint`, `npm run typecheck`, `npm run build` | OK (Next 16.5.1) |
| 4 cas officiels via la passerelle Next.js | conformes, tous validés L3 ; What-If SYN-003 0,65 → 0,30, décision publiée inchangée ; rejeu SYN-001 identique |
| Assistant : réponse « dossier » sans analyse sélectionnée | refusée (test `tests/m4/test_assistant_context_guard.py`) |

## Corrections finales

- Assistant : refus côté serveur d'une réponse de portée dossier sans analyse sélectionnée ; une réponse
  générale ne peut pas nommer un dossier ; tests de l'historique client et de la concurrence (429).
- Évaluation Next.js : système d'exploitation lu dans l'artefact (Windows) au lieu de « Ubuntu » codé en
  dur ; la révision `861b3c3` est présentée comme celle du rapport archivé.
- Interface : codes d'éléments manquants affichés en français, infobulle sur le texte complet des
  relations, favicon, navigation mobile défilante.

## Limites connues

Données synthétiques uniquement ; FraudDNA non calibré ; vision réelle mesurée sur un seul dessin ;
disponibilité du fournisseur (5 × HTTP 503) ; assistant vérifié uniquement avec fournisseur simulé ;
explications du moteur en partie en anglais ; texte des relations tronqué côté API (texte complet en
infobulle) ; prototype local sans authentification, autorisation par client ni persistance.

## Points restant à traiter par le propriétaire

1. Coordonnées d'inscription (noms, courriels) pour une version transmise aux organisateurs :
   `uv run python docs/report/build_report.py --team team.local.json --out <copie hors dépôt>.pdf`
   (`team.local.json` local, jamais versionné ; le script refuse d'écraser la version publique). Cette
   version n'a pas été générée : aucune information d'inscription confirmée n'est disponible dans le dépôt.
2. Toute démarche de rendu hors GitHub demandée par les organisateurs.
