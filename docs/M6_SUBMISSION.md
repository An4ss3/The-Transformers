# M6 - Dossier de rendu VeriClaim

- **Équipe** The Transformers (@An4ss3, @Yahya-tlemcani)
- **Dépôt** https://github.com/An4ss3/The-Transformers
- **Branche** `BRANCH_The-Transformers` (fork de l'équipe ; `main` inchangé)
- **Révision d'implémentation évaluée** `fd42df63f6bb072bb3f09171c8ace8acff2d7349` (fusion des deux
  implémentations M5, vérifiée sur clone propre). La révision de rendu est le commit qui contient ce
  fichier ; les changements M6 ne touchent que la documentation et le rapport.
- **Échéance indiquée** (courriel de clarification des organisateurs, rapporté par l'équipe) :
  11 décembre 2026 à minuit, dépôt sur la branche de l'équipe dans son fork. Fuseau horaire non précisé
  dans le dépôt : à confirmer.

## Pièces du rendu

| Pièce | Chemin |
| --- | --- |
| Rapport technique (PDF, 19 pages, version publique) | [VeriClaim_Rapport_Technique.pdf](VeriClaim_Rapport_Technique.pdf) |
| Source reproductible du rapport | [report/build_report.py](report/build_report.py) (`uv run python docs/report/build_report.py`) |
| Captures réelles de l'application | [report/screenshots/](report/screenshots/) (`docs/report/capture_screenshots.py`) |
| Rapport préliminaire de Yahya (aa02230), conservé | [archive/VeriClaim_Rapport_Technique_preliminaire_aa02230.pdf](archive/VeriClaim_Rapport_Technique_preliminaire_aa02230.pdf) |
| README (installation, lancement, résultats) | [../README.md](../README.md) |
| Décision exemple officielle | [../results/example-decision.json](../results/example-decision.json) |
| Schéma EvidenceStore | [../contracts/evidence-store.schema.json](../contracts/evidence-store.schema.json) |
| Benchmark M5 complet (44 scénarios, acceptation, sécurité, ablations, figures) | [../results/m5/](../results/m5/), [M5_EVALUATION.md](M5_EVALUATION.md) |
| Porte de publication sur la révision unifiée | [../results/m5/evaluation-merged.json](../results/m5/evaluation-merged.json) |
| Porte de publication historique (aa02230, Ubuntu) | [../results/m5/evaluation.json](../results/m5/evaluation.json) |
| Vérification sur clone propre (fd42df6, Windows) | [../results/m5/clean-checkout-merged.json](../results/m5/clean-checkout-merged.json) |
| Essai Gemini réel et analyse | [../results/m5/live-baseline/run-01/](../results/m5/live-baseline/run-01/), [M5_LIVE_BENCHMARK.md](M5_LIVE_BENCHMARK.md) |
| Protocoles et sécurité | [M5_EXPERIMENT_PROTOCOL.md](M5_EXPERIMENT_PROTOCOL.md), [M5_HANDOFF.md](M5_HANDOFF.md), [M5_SECURITY.md](M5_SECURITY.md) |
| Conformité aux exigences | [../results/m5/submission-compliance.json](../results/m5/submission-compliance.json) |

## Reproduction (sans clé API)

```powershell
uv sync --locked
uv run streamlit run app/main.py
uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch
uv run pytest -p no:cacheprovider -m acceptance
uv run python scripts/m5_evaluate.py --out results/m5/new-release-evaluation.json
uv run python scripts/m5_benchmark.py --out-dir results/m5/new-benchmark
uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/new-live-replay
uv run python scripts/m5_fresh_checkout.py --ref HEAD --out results/m5/new-clean-checkout.json
```

## Checklist officielle (`SUBMISSION.md`)

| Exigence | Statut | Preuve |
| --- | --- | --- |
| Dépôt lisible avec instructions d'installation | fait | README, `docs/QUICKSTART.md`, clone propre vérifié |
| Prototype exécutable sur au moins un dossier complet | fait | 5 dossiers officiels, Streamlit et API |
| Schéma ou contrat de l'EvidenceStore | fait | `contracts/evidence-store.schema.json`, exports validés |
| Au moins une décision avec citations vérifiables | fait | `results/example-decision.json`, L2/L3 |
| Score de fraude et explication des signaux | fait | FraudDNA, onglet FraudDNA, rapport §5 |
| Cas d'erreur ou de revue humaine | fait | SYN-002, SYN-003, scénarios M3 RB-29 à 31 |
| Évaluation avec protocole et chiffres | fait | rapport §8 à §11, `results/m5/` |
| Limites, coût, latence et risques | fait (partiel sur le coût) | rapport §12 et §14 ; offre gratuite, jetons mesurés, aucun coût par dossier estimé |
| Présentation de 5 à 8 minutes | **à confirmer** | pas de soutenance à ce tour selon l'équipe ; script ci-dessous ; pas de diaporama ni de vidéo |
| Aucune donnée personnelle ni secret dans le dépôt | fait | `.env` ignoré, scans de secrets, version publique du PDF sans coordonnées |

Matrice détaillée (32 exigences, 25 PASS, 7 PARTIAL, 0 FAIL) : `results/m5/submission-compliance.json`.

## Démonstration guidée (5:30, hors ligne)

| Temps | Action | Observation attendue |
| --- | --- | --- |
| 0:00-0:30 | Problème et solution (README, figure d'architecture) | Preuve d'abord, arbitre aveugle, TrustGate |
| 0:30-1:30 | Claims Workspace, mode **Deterministic**, analyser CLM-SYN-001 | Couvert, automatique, 1 550 EUR, C-01 et C-05, validé L1/L2/L3 |
| 1:30-2:15 | Evidence Explorer et EvidenceGraph | Chaque citation est un identifiant réel ; relations SUPPORTS / GOVERNED_BY |
| 2:15-3:00 | Analyser CLM-SYN-002 | Devis manquant : risque inconnu, revue humaine, Resolution Advisor |
| 3:00-4:00 | Analyser CLM-SYN-003, onglet FraudDNA, puis What-If (montant déclaré 1 850) | Indice 0,65 → 0,30, revue fraude → revue humaine ; original inchangé |
| 4:00-4:40 | Audit and Replay, Contract Intelligence | Rejeu identique ; pertinence BM25 distincte de l'applicabilité |
| 4:40-5:30 | Evaluation Center, onglet Live ; CLM-SYN-001 en **Simulation** | Benchmarks séparés ; observations marquées SIMULATED ; essai réel : 5 × HTTP 503 et SYN-001 en revue humaine |

Aucun appel Gemini n'est nécessaire. Les observations simulées sont toujours annoncées comme telles.

## Points restant à traiter par l'équipe

1. Coordonnées d'inscription confirmées pour la version transmise aux organisateurs :
   `uv run python docs/report/build_report.py --team team.local.json --out <copie hors dépôt>.pdf`
   (`team.local.json` local, jamais versionné ; le script refuse d'écraser la version publique).
2. Confirmer l'échéance, son fuseau horaire et le canal de dépôt, et si une présentation ou une vidéo est
   requise à ce tour.
3. Vérification Ubuntu de la révision unifiée : optionnelle, non réalisée.
