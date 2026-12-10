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
