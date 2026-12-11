# VeriClaim | The Transformers

VeriClaim analyse un dossier de sinistre automobile, relie ses observations aux clauses
du contrat et restitue une décision traçable. La couverture, l’orientation vers une revue
et le risque sont présentés séparément.

## Exécuter le prototype

Les modes déterministe et simulation fonctionnent avec Python 3.12 et uv, sans clé Gemini.

```powershell
uv sync --locked
uv run streamlit run app/main.py
```

Ouvrir [l’application locale](http://127.0.0.1:8501), choisir **Déterministe** et lancer
`CLM-SYN-001`. Le dossier est couvert à **1 550 €** après franchise. Essayer ensuite
`CLM-SYN-002` pour voir le comportement en l’absence de devis.

L’API est disponible avec
`uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000`.
Les commandes de test, les autres modes et les exports sont décrits dans le
[guide de démarrage](docs/QUICKSTART.md).

## Résultats vérifiés pour le HackShield 2026

- [Évaluation M5 de la révision unifiée (porte de publication)](results/m5/evaluation-merged.json)
- [Benchmark M5 complet : 44 scénarios, acceptation, sécurité, live](docs/M5_EVALUATION.md)
- [Analyse de l’essai Gemini réel](docs/M5_LIVE_BENCHMARK.md)
- [Évaluation M5 préliminaire de aa02230, Ubuntu](results/m5/evaluation.json)
- [Décision JSON de référence](results/example-decision.json)
- [Protocole et reproduction depuis un clone propre](docs/M5_HANDOFF.md)
- [Rapport technique PDF préliminaire (révision aa02230, à mettre à jour en M6)](docs/VeriClaim_Rapport_Technique.pdf)
- [Guide de démonstration et dossier de rendu](docs/M6_SUBMISSION.md)

Le dépôt conserve le sujet, la grille d’évaluation et les contrats d’échange du kit de départ.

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