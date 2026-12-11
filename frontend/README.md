# Dashboard VeriClaim (Next.js)

Interface locale sur l’API FastAPI du même dépôt. Node.js 20.9 minimum et Python 3.12
avec uv sont nécessaires.

Depuis la racine, dans un premier terminal :

```sh
uv sync --locked
uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000
```

Dans un deuxième terminal :

```sh
cd frontend
npm ci
npm run dev
```

Ouvrir [http://127.0.0.1:3000](http://127.0.0.1:3000). Le premier parcours part du
catalogue, passe par **Analyser CLM-SYN-001**, puis permet de retrouver les **1 550 €**,
les clauses citées et la validation L3. Pour SYN-003, ouvrir **What-If** puis saisir
1 850 € pour comparer les indices et les orientations.

L’API utilise `127.0.0.1:8000` par défaut. `VERICLAIM_API_URL` permet de changer son port
via une URL locale. Les variables et clés Gemini sont configurées côté FastAPI. Le
mode déterministe et le mode simulation fonctionnent sans clé. Le mode Gemini affiche
son plafond de tentatives et exige une confirmation avant l’analyse.

La page Évaluation lit le rapport M5 versionné. Les décisions, preuves, clauses,
relations et audits sont chargés depuis les endpoints FastAPI. L’historique dépend
de la session du serveur et disparaît au redémarrage de FastAPI.

```sh
npm run typecheck
npm run lint
npm run build
npm start
```

## Import, aperçus et scénarios

**Importer un dossier** accepte un fichier JSON UTF-8 de 256 Kio maximum et jusqu’à
huit pièces de 5 Mio chacune. Le JSON doit référencer les pièces par leur nom simple.
La zone “Images” présente les versions rasterisées par le pipeline, avec les cadres
rapportés sur la version préparée. Les données binaires restent hors des exports JSON.

What-If permet de remplacer un montant ou une date, d’ajouter un devis hypothétique
ou d’ajouter une observation. Les résultats continuent à provenir du moteur M3.

## Assistant facultatif avec Gemini ou Groq

Dans le fichier `.env` à la racine du dépôt, activer l’assistant et définir une clé
privée côté API :

```dotenv
VERICLAIM_ASSISTANT_ENABLED=true
VERICLAIM_ASSISTANT_PROVIDER=gemini
GEMINI_API_KEY=
VERICLAIM_ASSISTANT_MODEL=gemini-4-hydrogen
```

Pour utiliser Groq pour le chat, définir `VERICLAIM_ASSISTANT_PROVIDER=groq` et
renseigner `GROQ_API_KEY`. Le modèle par défaut de ce fournisseur est
`openai/gpt-oss-120b`. Ce réglage laisse la vision configurée sur Gemini.
En mode Gemini, `VERICLAIM_ASSISTANT_MODEL` utilise `GEMINI_MODEL` par défaut.
Le service charge [le prompt système](../src/vericlaim/assistant/SYSTEM_PROMPT.md)
et [le guide de capacités](../src/vericlaim/assistant/SKILLS.md) côté serveur.
Le modèle choisit une action structurée. FastAPI valide les paramètres et exécute
une action autorisée via le pipeline existant.

Exemples de demandes :

- « Analyse CLM-SYN-001 en mode déterministe » depuis la page Assistant.
- « Explique cette orientation » depuis l’onglet Assistant d’une décision validée.
- « Rejoue cette analyse », « exporte la décision » ou « simule une déclaration à
  1 850 € » dans le contexte d’une analyse du catalogue.

L’assistant requiert l’autorisation affichée avant de transmettre la question au fournisseur sélectionné.
Il reçoit seulement un contexte synthétique borné provenant du catalogue. Les
dossiers importés ne servent pas de contexte à l’assistant. Les analyses et
simulations lancées par le chat utilisent les modes hors ligne.

Depuis **Assistant**, sélectionnez le dossier du catalogue. Sa dernière décision validée devient le contexte actif. Si nécessaire, lancez une analyse locale depuis le sélecteur. Changer de dossier réinitialise les messages et le consentement. Les références du chat ouvrent les preuves de l’analyse active.

L’écran Évaluation lit les résultats archivés dans `results/m5/evaluation-merged.json` et `results/m5/benchmark-summary.json`. Les métriques correspondent aux révisions et jeux synthétiques évalués.
