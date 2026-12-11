# VeriClaim | The Transformers

**Evidence-First Insurance Intelligence** — *Every decision has a proof. Every doubt has a reason.*

HackShield Graduate Hackathon 2026 · Data & AI Challenge (AXA × SecDojo) · équipe **The Transformers**
(@An4ss3, @Yahya-tlemcani).

VeriClaim transforme un dossier de sinistre automobile (formulaire, devis, images, police) en dossier de
décision traçable : des agents extraient des preuves structurées, un moteur déterministe les confronte au
contrat et entre elles, un indice de risque explicable est calculé, puis un arbitre aveugle aux pièces
brutes décide sur un snapshot validé. TrustGate L1/L2/L3 bloque toute décision non justifiée ; l'incertitude
part en revue humaine avec sa raison. VeriClaim aide à instruire un sinistre ; il ne prouve pas une fraude.

**Rapport technique :** [docs/VeriClaim_Rapport_Technique.pdf](docs/VeriClaim_Rapport_Technique.pdf)
(source reproductible : [docs/report/build_report.py](docs/report/build_report.py)) ·
**Dossier de rendu :** [docs/M6_SUBMISSION.md](docs/M6_SUBMISSION.md)

![Architecture](docs/report/assets/architecture.png)

## Démarrage rapide (sans clé API)

```powershell
uv sync --locked
uv run streamlit run app/main.py                                     # http://127.0.0.1:8501
uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000   # API REST
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch       # 770 tests
```

Dans l'application, choisir **Deterministic** puis analyser `CLM-SYN-001` : couvert, automatique,
**1 550 EUR** après franchise. `CLM-SYN-002` montre la revue humaine faute de devis, `CLM-SYN-003` la revue
fraude. Détails : [docs/QUICKSTART.md](docs/QUICKSTART.md).

| Decision Overview | FraudDNA |
|---|---|
| ![SYN-001](docs/report/screenshots/02-syn001-decision-overview.png) | ![SYN-003](docs/report/screenshots/10-syn003-frauddna.png) |

## Innovations

EvidenceGraph · CrossCheck · Hierarchical Evidence Matching (ambiguïté d'orientation ≠ contradiction) ·
FraudDNA (indice heuristique explicable, pas une probabilité) · BlindJudge (décision sur snapshot figé) ·
TrustGate L1/L2/L3 · Resolution Advisor · What-If Lab (isolé, marqué HYPOTHETICAL) · Decision Replay ·
statuts d'exécution explicites.

| Marqueur | Signification |
|---|---|
| DETERMINISTIC | aucun modèle ni réseau ; images non observées |
| SIMULATED | observations visuelles scriptées, toujours marquées |
| LIVE / LIVE-PARTIAL | inférence Gemini réelle, complète / partielle |
| LIVE-DEGRADED | inférence nécessaire mais échouée (jamais remplacée par de la simulation) |
| LIVE-NO-CALL | mode réel demandé, aucune pièce ne nécessitait le modèle |

## Résultats (données synthétiques, jeux rapportés séparément)

| Benchmark | Résultat |
|---|---|
| Cas officiels, déterministe / simulation | 4/4 et 4/4 conformes ; 5/5 publiés et validés L3 |
| Généralisation, 44 scénarios rédigés par l'équipe | 42/44 conformes ; routage 43/44 ; fraude P 6/6, R 6/7, F1 0,923 (4 abstentions, jamais comptées comme vrais négatifs) |
| Porte de publication, 16 cas | 16/16 ; 80/80 champs |
| TrustGate L3 (mutations) | 163/163 et 38/38 décisions fausses rejetées (L1/L2 seuls : 41 et 30) |
| Contrôles visuels | 15/16 |
| Essai Gemini réel (1 exécution) | 3/4 ; 1 appel sur 6 réussi (5 × HTTP 503) ; SYN-001 envoyé en revue humaine suite à une erreur d'orientation du modèle |
| Sécurité | 38/38 menaces couvertes par des tests qui passent |

Ces chiffres ne mesurent pas une précision réelle : cas officiels connus pendant le développement,
scénarios écrits avec la connaissance des règles, aucune photographie réelle. Voir
[docs/M5_EVALUATION.md](docs/M5_EVALUATION.md) et [docs/M5_LIVE_BENCHMARK.md](docs/M5_LIVE_BENCHMARK.md).

Exemple de sortie officielle : [results/example-decision.json](results/example-decision.json) ·
schéma : [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json).

## Reproduire l'évaluation (hors ligne)

```powershell
uv run pytest -p no:cacheprovider -m acceptance
uv run python scripts/m5_evaluate.py --out results/m5/new-release-evaluation.json
uv run python scripts/m5_benchmark.py --out-dir results/m5/new-benchmark
uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/new-live-replay
uv run python scripts/m5_fresh_checkout.py --ref HEAD --out results/m5/new-clean-checkout.json
```

Les commandes écrivent dans de nouveaux chemins et ne réécrivent jamais les résultats historiques. Le mode
Gemini réel est optionnel (`.env` local, jamais versionné) : voir [docs/QUICKSTART.md](docs/QUICKSTART.md).

## Structure du code

```text
app/                 espace de travail Streamlit
src/vericlaim/       ingestion, agents, evidence, retrieval, consistency, fraud, decision, trust, pipeline, api
evaluation/          évaluations M3, M4 et M5 (seul endroit qui lit les labels, avec les tests)
scripts/             CLI de bout en bout et d'évaluation
results/             artefacts mesurés (example-decision, m3, m4, m5)
docs/                rapport, protocoles, sécurité, dossier de rendu
tests/               770 tests (pytest)
```

## Limites

Données synthétiques ; peu de cas positifs de fraude ; FraudDNA non calibré et seuil sensible ; vision
réelle mesurée sur un seul dessin (orientation erronée) ; disponibilité du fournisseur (5 × 503) ; prototype
local sans authentification ni persistance.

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