# M6 - Dossier de rendu VeriClaim

- **Équipe** The Transformers
- **Branche** `BRANCH_The-Transformers` dans le fork `An4ss3/The-Transformers`
- **Révision évaluée par le PDF préliminaire** `aa0223022a4e0d0982a8184192fa4bdaa9d98715`
- **Statut** préliminaire : la révision unifiée (fusion des deux M5) remplace ces chiffres ;
  le PDF final et ses chiffres seront produits en M6.

## Accès aux pièces

| Pièce | Contenu |
| --- | --- |
| [README](../README.md) | Installation, application, API et point d’entrée |
| [Rapport technique PDF](VeriClaim_Rapport_Technique.pdf) | Préliminaire (aa02230) ; ses 710 tests et chiffres ne décrivent pas la révision unifiée |
| [Rapport M5 historique](../results/m5/evaluation.json) | Clone propre de aa02230 sous Ubuntu : cas officiels, 16 cas gelés, latence et ablations |
| [Rapport M5 unifié](../results/m5/evaluation-merged.json) | Porte de publication exécutée sur le code fusionné, avec rejeu hors ligne de l’essai live |
| [Benchmark M5 complet](M5_EVALUATION.md) | 44 scénarios, AT-01 à AT-19, 38 menaces, contrôles visuels, ablations |
| [Essai Gemini réel](M5_LIVE_BENCHMARK.md) | Base live conservée, diagnostic des 503, analyse de SYN-001 |
| [Décision de référence](../results/example-decision.json) | SYN-001 et citations de preuve |
| [Protocole](M5_HANDOFF.md) | Reproduction hors ligne, dénominateurs et rejeu facultatif |
| [Schéma EvidenceStore](../contracts/evidence-store.schema.json) | Schéma officiel utilisé pour la validation |

La version nominative du PDF destinée aux organisateurs doit contenir les coordonnées
d’inscription confirmées. Le courriel de clarification demande le dépôt sur la branche de
l’équipe dans son fork. L’échéance indiquée est le 11 décembre 2026 à minuit.

## Démonstration guidée

| Temps | Action | Observation attendue |
| --- | --- | --- |
| 0:00-0:45 | Ouvrir Claims Workspace et sélectionner Déterministe | Les analyses démarrent sur action explicite |
| 0:45-2:00 | Analyser SYN-001, ouvrir les preuves et les clauses | Devis à 1 850 €, franchise à 300 €, montant à 1 550 € |
| 2:00-3:00 | Analyser SYN-002 | Devis manquant, risque inconnu et revue humaine expliquée |
| 3:00-4:30 | Analyser SYN-003 et modifier le montant dans What-If | Indice de 0,65 à 0,30, revue humaine liée à la date |
| 4:30-5:30 | Montrer les exports, L3 et les chiffres M5 | Décision et EvidenceStore consultables avec preuves et provenance |

Le parcours est reproductible sans clé API. La simulation sert à montrer les observations
visuelles scriptées. Le premier essai live est conservé dans `results/m5/live-baseline/run-01/`
et analysé dans `docs/M5_LIVE_BENCHMARK.md` (rejeu hors ligne, sans nouvel appel).
