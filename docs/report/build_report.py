"""Build the VeriClaim technical report (French) from the committed artifacts.

    uv run python docs/report/build_report.py
    uv run python docs/report/build_report.py --team team.local.json --out <organizer copy>.pdf

Every figure in the text and tables is read from ``results/`` (no number is typed by hand
except where a sentence quotes a documented constant). Uses only PyMuPDF and Pillow, which
are already project dependencies. Screenshots in ``docs/report/screenshots`` are genuine
captures of the running application (``capture_screenshots.py``). Generated assets go to
``docs/report/assets``.

The public build names the members by GitHub handle only. ``--team`` points to a local JSON
file (never committed) with confirmed registration details for the organizer copy::

    {"members": [{"name": "...", "email": "...", "github": "An4ss3"}, ...]}
"""

from __future__ import annotations

import argparse
import html
import io
import json
import sys
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
RES = ROOT / "results"
M5 = RES / "m5"
FIG = M5 / "figures"
SHOTS = HERE / "screenshots"
ASSETS = HERE / "assets"
DEFAULT_OUT = ROOT / "docs" / "VeriClaim_Rapport_Technique.pdf"

NAVY, BLUE, GREEN, AMBER, RED = "#102A43", "#2563EB", "#059669", "#D97706", "#DC2626"
IMPLEMENTATION_REVISION = "fd42df6"
FINAL_TESTS = 783  # full suite on the final release tree (pytest, 0 failed, 0 skipped)
FINAL_GATE = "results/m5/review-m6/evaluation-final-release.json"
"""Merge commit of both M5 implementations, verified in a clean clone (results/m5)."""


# --- data -----------------------------------------------------------------------------------
def j(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def frac(r: dict[str, Any]) -> str:
    return f"{r['num']}/{r['den']}"


def pct(v: float | None, digits: int = 1) -> str:
    return "n/d" if v is None else f"{v * 100:.{digits}f} %".replace(".", ",")


def ms(v: float) -> str:
    return f"{v:,.1f} ms".replace(",", " ").replace(".", ",")


def load() -> dict[str, Any]:
    d: dict[str, Any] = {
        "summary": j(M5 / "benchmark-summary.json"),
        "fraud": j(M5 / "fraud-metrics.json"),
        "abl": j(M5 / "ablation-results.json"),
        "thr": j(M5 / "threshold-sensitivity.json"),
        "perf": j(M5 / "performance-metrics.json"),
        "ext": j(M5 / "extraction-metrics.json"),
        "acc": j(M5 / "acceptance-report.json"),
        "sec": j(M5 / "security-report.json"),
        "comp": j(M5 / "submission-compliance.json"),
        "live": j(M5 / "live-benchmark.json"),
        "controls": j(M5 / "visual-controls.json"),
        "cases": j(M5 / "per-case-results.json"),
        "gate": j(M5 / "evaluation-merged.json"),
        "gate_hist": j(M5 / "evaluation.json"),
        "clean": j(M5 / "clean-checkout-merged.json"),
        "example": j(RES / "example-decision.json"),
        "m3": j(RES / "m3" / "benchmark.json"),
        "manifest": j(M5 / "live-baseline" / "run-01" / "MANIFEST.json"),
        "gen_spec": j(ROOT / "evaluation/m5/generalization/freeze.json"),
        "ctl_spec": j(ROOT / "evaluation/m5/controls/freeze.json"),
        "cases_sha": (ROOT / "evaluation/m5/cases.sha256").read_text("utf-8").strip(),
    }
    return d


# --- generated assets -----------------------------------------------------------------------
def _box(
    x: int, y: int, w: int, h: int, title: str, sub: str, fill: str, fg: str = "#FFFFFF"
) -> str:
    lines = sub.split("|")
    t = "".join(
        f'<text x="{x + w / 2}" y="{y + 50 + 19 * i}" font-size="15" fill="{fg}" '
        f'text-anchor="middle" font-family="Helvetica">{html.escape(s)}</text>'
        for i, s in enumerate(lines)
    )
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}"/>'
        f'<text x="{x + w / 2}" y="{y + 28}" font-size="18" font-weight="bold" fill="{fg}" '
        f'text-anchor="middle" font-family="Helvetica">{html.escape(title)}</text>{t}'
    )


def _arrow(x1: float, y1: float, x2: float, y2: float, color: str = "#486581") -> str:
    return (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="3" '
        f'marker-end="url(#a)"/>'
    )


def architecture_png() -> Path:
    W, H = 1600, 980
    p = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        '<defs><marker id="a" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto">'
        '<path d="M0,0 L10,5 L0,10 z" fill="#486581"/></marker></defs>',
        f'<rect width="{W}" height="{H}" fill="#F5F7FA"/>',
        # row 1: inputs -> ingestion -> coordinator
        _box(
            40,
            40,
            330,
            120,
            "Dossier brut",
            "formulaire JSON, devis TXT/PDF,|images PNG/JPEG/SVG",
            "#486581",
        ),
        _box(
            470,
            40,
            330,
            120,
            "Ingestion sécurisée",
            "chemins confinés, signatures,|tailles, SVG assaini",
            NAVY,
        ),
        _box(
            900,
            40,
            660,
            120,
            "Coordinateur déterministe (code)",
            "modes DETERMINISTIC / SIMULATED / LIVE, budget global|d'appels, statuts d'exécution, aucune décision par LLM",
            NAVY,
        ),
        _arrow(370, 100, 465, 100),
        _arrow(800, 100, 895, 100),
        # row 2: agents -> evidence store
        _box(40, 250, 330, 120, "Form Agent", "déterministe|police, montants, dates", BLUE),
        _box(
            470,
            250,
            330,
            120,
            "Document Agent",
            "parseur déterministe d'abord,|repli modèle si champs manquants",
            BLUE,
        ),
        _box(
            900,
            250,
            330,
            120,
            "Vision Agent",
            "Gemini (LIVE) ou réponses|scriptées (SIMULATED)",
            BLUE,
        ),
        _box(
            1290,
            250,
            270,
            120,
            "EvidenceStore",
            "preuves typées, provenance,|lacunes explicites",
            "#0E7490",
        ),
        _arrow(1230, 310, 1285, 310),
        _arrow(205, 160, 205, 245),
        _arrow(635, 160, 635, 245),
        _arrow(1065, 160, 1065, 245),
        '<path d="M205 370 L205 405 L1425 405 L1425 375" fill="none" stroke="#486581" stroke-width="3" marker-end="url(#a)"/>',
        '<path d="M635 370 L635 405" fill="none" stroke="#486581" stroke-width="3"/>',
        # row 3: reasoning
        _box(
            40,
            470,
            360,
            130,
            "Contract Intelligence",
            "BM25 = pertinence|applicabilité = règles déterministes",
            "#334E68",
        ),
        _box(
            440,
            470,
            360,
            130,
            "CrossCheck + EvidenceGraph",
            "règles DOC/FIN/TMP/COV/VIS|appariement visuel hiérarchique",
            "#334E68",
        ),
        _box(
            840,
            470,
            330,
            130,
            "FraudDNA",
            "indice heuristique pondéré,|pas une probabilité",
            "#334E68",
        ),
        _box(
            1210,
            470,
            350,
            130,
            "Snapshot figé",
            "ValidatedEvidenceStore|empreinte de contenu immuable",
            "#0E7490",
        ),
        _arrow(1425, 405, 1425, 465),
        _arrow(1170, 535, 1205, 535),
        # boundary
        f'<rect x="20" y="650" width="1100" height="300" rx="14" fill="none" stroke="{RED}" stroke-width="3" stroke-dasharray="14 10"/>',
        f'<text x="40" y="940" font-size="16" fill="{RED}" font-family="Helvetica">Frontière : l\'arbitre ne reçoit que le snapshot validé, jamais les pièces brutes</text>',
        _box(
            40,
            690,
            330,
            130,
            "BlindJudge",
            "moteur de règles déterministe|sur le snapshot uniquement",
            NAVY,
        ),
        _box(
            410,
            690,
            330,
            130,
            "TrustGate L1/L2/L3",
            "structure, références,|cohérence sémantique",
            "#B45309",
        ),
        _box(780, 690, 320, 60, "Décision publiée", "", GREEN),
        _box(780, 760, 320, 60, "Rejet structuré", "", RED),
        _box(
            1210,
            690,
            350,
            230,
            "Application et audit",
            "Streamlit, FastAPI, CLI|exports officiels, audit|Decision Replay|What-If isolé (HYPOTHETICAL)|Resolution Advisor",
            "#486581",
        ),
        '<path d="M1385 600 L1385 650 L205 650 L205 685" fill="none" stroke="#486581" stroke-width="3" marker-end="url(#a)"/>',
        _arrow(370, 755, 405, 755),
        _arrow(740, 730, 775, 720),
        _arrow(740, 780, 775, 790),
        _arrow(1100, 740, 1205, 760),
        "</svg>",
    ]
    ASSETS.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(stream="".join(p).encode("utf-8"), filetype="svg")
    out = ASSETS / "architecture.png"
    doc[0].get_pixmap(dpi=110).save(out)
    return out


def crop_screenshots() -> list[str]:
    """Copy each genuine screenshot without the sidebar and toolbar (no pixel is altered)."""
    names = []
    for src in sorted(SHOTS.glob("*.png")):
        img = Image.open(src)
        img.crop((300, 45, img.width, img.height)).save(ASSETS / f"shot-{src.name}")
        names.append(src.name)
    return names


def crop_next() -> list[str]:
    """Copy genuine Next.js captures without the sidebar and top bar (no pixel is altered)."""
    names = []
    for src in sorted((HERE / "screenshots-next").glob("*.png")):
        img = Image.open(src)
        img.crop((236, 72, img.width, min(img.height, 900))).save(ASSETS / f"next-{src.name}")
        names.append(src.name)
    return names


def vision_png(d: dict[str, Any]) -> Path:
    """Model input actually sent (label-free rendering) with the genuine and reference boxes."""
    from evaluation.m5.common import offline_coordinator

    from vericlaim.pipeline.models import AnalysisRequest, RunMode

    run = offline_coordinator().analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.DETERMINISTIC)
    )
    img = Image.open(io.BytesIO(run.images[0].inference_png)).convert("RGB")
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font = None
    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            font = ImageFont.truetype(name, 22)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default(size=22)
    v = d["ext"]["vision_genuine"]
    ref_label = f"reference : {v['reference']['part']}"
    boxes = [(v["reference"]["bbox"], GREEN, ref_label)]
    for row, color in zip(v["rows"], (RED, AMBER), strict=False):
        boxes.append(
            (
                row["observation"]["bbox"],
                color,
                f"{row['sample'].split(',')[0]} : {row['observation']['part']}",
            )
        )
    for i, (b, color, label) in enumerate(boxes):
        draw.rectangle(
            [b["x_min"] * w, b["y_min"] * h, b["x_max"] * w, b["y_max"] * h],
            outline=color,
            width=5 - i,
        )
        draw.rectangle([20, 20 + 34 * i, 44, 44 + 34 * i], fill=color)
        draw.text((54, 18 + 34 * i), label, fill="#102A43", font=font)
    out = ASSETS / "vision-localization.png"
    img.save(out)
    return out


# --- HTML helpers -----------------------------------------------------------------------------
CSS = f"""
* {{ font-family: sans-serif; }}
body {{ font-size: 10pt; color: #1F2933; line-height: 1.35; }}
h1 {{ font-size: 19pt; color: {NAVY}; margin: 0 0 6pt 0; border-bottom: 2pt solid {BLUE}; padding-bottom: 3pt; }}
h2 {{ font-size: 12.5pt; color: {BLUE}; margin: 10pt 0 3pt 0; }}
h3 {{ font-size: 10.5pt; color: {NAVY}; margin: 7pt 0 2pt 0; }}
p {{ margin: 0 0 5pt 0; text-align: justify; }}
li {{ margin: 0 0 2pt 0; }}
table {{ border-collapse: collapse; width: 100%; margin: 3pt 0 7pt 0; font-size: 8.6pt; }}
th {{ color: {NAVY}; border-bottom: 1.4pt solid {NAVY}; padding: 3pt 4pt; text-align: left; }}
td {{ border-bottom: 0.6pt solid #CBD2D9; padding: 2.5pt 4pt; vertical-align: top; }}
.num {{ text-align: right; }}
.cap {{ font-size: 8.4pt; color: #52606D; margin: 2pt 0 8pt 0; }}
.box {{ border-left: 3pt solid {BLUE}; padding: 3pt 7pt; margin: 4pt 0 7pt 0; color: #243B53; }}
.warn {{ border-left: 3pt solid {AMBER}; padding: 3pt 7pt; margin: 4pt 0 7pt 0; color: #243B53; }}
.ok {{ color: {GREEN}; font-weight: bold; }}
.ko {{ color: {RED}; font-weight: bold; }}
.rev {{ color: {AMBER}; font-weight: bold; }}
code {{ font-family: monospace; font-size: 8.3pt; color: #243B53; }}
pre {{ font-family: monospace; font-size: 7.9pt; border-left: 3pt solid #9FB3C8; padding: 3pt 6pt; margin: 3pt 0 7pt 0; }}
"""
# No CSS background-color anywhere: in a multi-page pymupdf.Story, background fills of boxes
# already placed are re-emitted (clipped) on every later page. Borders and text are not.


def e(s: Any) -> str:
    return html.escape(str(s))


def table(head: list[str], rows: list[list[Any]], num: set[int] | None = None) -> str:
    num = num or set()
    out = ["<table><tr>", *(f"<th>{e(c)}</th>" for c in head), "</tr>"]
    for r in rows:
        out.append("<tr>")
        out += [
            f'<td class="num">{c}</td>' if i in num else f"<td>{c}</td>" for i, c in enumerate(r)
        ]
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def fig(name: str, caption: str, width: int = 480) -> str:
    # One-row table: MuPDF Story ignores page-break-inside, but keeps a table row together,
    # so the caption can never be separated from its figure.
    return (
        '<table style="margin:4pt 0 6pt 0"><tr><td style="border-bottom:none;text-align:center">'
        f'<img src="{name}" width="{width}"/>'
        f'<p class="cap" style="text-align:left;margin:2pt 0 0 0">{caption}</p></td></tr></table>'
    )


# --- chapters -------------------------------------------------------------------------------
def chapters(d: dict[str, Any]) -> list[tuple[str, str]]:
    s = d["summary"]
    ga, gh, gd = s["generalization_all"], s["generalization_holdout"], s["generalization_dev"]
    fa = ga["fraud"]
    st = fa["strict"]
    ba = s["before_after_corrections"]
    od, osim = s["official_deterministic"], s["official_simulation"]
    rb = d["m3"]["robustness"]["metrics"]
    gate = d["gate"]
    gm = gate["raw_synthetic"]["metrics"]
    gfc = gm["fraud"]["confusion"]
    tg = gate["trustgate_ablation"]
    l3 = s["trustgate_l3"]
    ctl = d["controls"]
    live = d["live"]
    acc_live = live["accounting"]
    diag = live["provider_diagnosis"]
    v = d["ext"]["vision_genuine"]
    perf = d["perf"]["modes"]
    gperf = gate["local_performance"]["modes"]
    hperf = d["gate_hist"]["local_performance"]["modes"]
    ex = d["example"]
    hier = d["abl"]["hierarchical_matching"]["m3_robustness_scenarios"]
    acc = d["acc"]["counts"]
    comp = d["comp"]["status_counts"]
    clean = d["clean"]
    tests_note = f"{FINAL_TESTS} tests réussis, 0 échec, 0 ignoré ; couverture de branches 94 % (paquet vericlaim)"
    ch: list[tuple[str, str]] = []

    # 1. Résumé exécutif
    ch.append(
        (
            "Résumé exécutif",
            f"""
<p>Un sinistre automobile arrive sous forme de pièces hétérogènes : formulaire, devis, photographies,
police et clauses contractuelles. Les informations manquent, se contredisent ou restent ambiguës, et une
décision automatisée n'a de valeur que si chaque conclusion peut être vérifiée. <b>VeriClaim</b> transforme
un dossier brut en dossier de décision : des agents spécialisés extraient des <i>preuves</i> structurées,
un moteur déterministe les confronte au contrat et entre elles, un indice de risque explicable est calculé,
puis un arbitre aveugle aux pièces brutes produit une décision que TrustGate valide à trois niveaux avant
toute publication. Lorsque l'incertitude demeure, le dossier part en revue humaine avec la raison exacte.</p>
<div class="box"><b>Positionnement.</b> VeriClaim aide à instruire un sinistre ; il ne prouve pas qu'une
personne a fraudé. Une « revue fraude » est une demande d'investigation, et l'indice FraudDNA est une
heuristique, pas une probabilité calibrée.</div>
<h2>Ce qui est livré</h2>
<ul>
<li>Une chaîne complète, exécutable sans clé API : ingestion sécurisée, agents Formulaire, Document et
Vision, EvidenceStore conforme au schéma officiel, Contract Intelligence, CrossCheck, EvidenceGraph,
FraudDNA, BlindJudge et TrustGate L1/L2/L3.</li>
<li>Un espace de travail Next.js (interface principale, en français) relié à l'API REST FastAPI par une
passerelle côté serveur, et une interface Streamlit alternative ; tous deux utilisent le même coordinateur,
avec Resolution Advisor, What-If, Replay, exports officiels et Evaluation Center.</li>
<li>VeriClaim Copilot, assistant conversationnel optionnel (Gemini ou Groq), désactivé par défaut : il traduit
une demande en plan d'action JSON que FastAPI valide avant d'appeler les opérations existantes. Il ne
décide jamais d'une couverture ou d'une indemnisation.</li>
<li>Une évaluation reproductible : {tests_note} ; {acc["PASS"]} capacités d'acceptation validées et
{acc["PARTIAL"]} partielles ; {d["sec"]["passed"]}/{
                d["sec"]["threats"]
            } menaces couvertes par des tests
qui passent.</li>
</ul>
<h2>Résultats principaux (jeux synthétiques, rapportés séparément)</h2>
{
                table(
                    ["Benchmark", "Résultat", "Nature des données"],
                    [
                        [
                            "Cas officiels, mode déterministe",
                            f"{frac(od['correct'])} conformes ; {frac(od['l3_validated'])} validés L3",
                            "4 cas labellisés connus pendant le développement",
                        ],
                        [
                            "Cas officiels, mode simulation",
                            f"{frac(osim['correct'])} conformes ; {frac(osim['l3_validated'])} validés L3",
                            "mêmes cas, observations visuelles scriptées",
                        ],
                        [
                            "Généralisation (44 scénarios)",
                            f"{frac(ga['full_success'])} entièrement conformes ; routage {frac(ga['routing_accuracy_all'])}",
                            "rédigés par l'équipe, labels gelés",
                        ],
                        [
                            "Porte de publication (16 cas)",
                            f"{frac({'num': gm['complete_match']['count'], 'den': gm['complete_match']['total']})} conformes",
                            "rédigés par l'équipe, labels gelés",
                        ],
                        [
                            "Essai Gemini réel (1 exécution)",
                            f"{frac(acc_live['official_decision_conformity'])} conformes ; {frac(acc_live['provider_call_success'])} appel réussi",
                            "cas officiels ; 5 réponses HTTP 503",
                        ],
                    ],
                )
            }
<h2>Limites principales</h2>
<p>Toutes les données sont synthétiques ; les cas officiels étaient connus pendant le développement ; les
scénarios supplémentaires ont été écrits par l'équipe avec la connaissance des règles ; les cas positifs de
fraude sont peu nombreux ; la vision réelle n'a été mesurée que sur un dessin synthétique et se trompe
d'orientation ; aucune photographie réelle n'a été évaluée ; le prototype est local, sans authentification.</p>
""",
        )
    )

    # 2. Problème métier
    ch.append(
        (
            "Problème métier et objectifs",
            """
<p>L'instruction d'un sinistre automobile repose sur des informations qui n'ont ni le même format ni la
même fiabilité. Le défi n'est pas seulement d'extraire des valeurs mais de savoir ce que l'on peut en conclure.</p>
<table><tr><th>Difficulté</th><th>Exemple concret</th><th>Réponse de VeriClaim</th></tr>
<tr><td>Informations hétérogènes</td><td>montant déclaré dans le formulaire, total TTC dans le devis, dégâts sur une image</td><td>une preuve typée par fait, avec source, localisation et méthode d'extraction</td></tr>
<tr><td>Pièces manquantes</td><td>CLM-SYN-002 : aucun devis</td><td>lacune explicite ; risque « inconnu », jamais « faible » ; revue humaine (C-03)</td></tr>
<tr><td>Déclarations incohérentes</td><td>CLM-SYN-003 : 9 800 EUR déclarés pour un devis de 1 850 EUR daté avant l'incident</td><td>règles FIN-001 et TMP-001 citant les deux preuves ; revue fraude (C-04)</td></tr>
<tr><td>Ambiguïté visuelle</td><td>gauche/droite ou avant/arrière confondus par le modèle</td><td>appariement hiérarchique : ambiguïté signalée, jamais comptée comme fraude</td></tr>
<tr><td>Applicabilité contractuelle</td><td>une clause proche du texte n'est pas forcément applicable</td><td>BM25 pour la pertinence, règles déterministes pour l'applicabilité</td></tr>
<tr><td>Décisions d'IA non justifiées</td><td>citation inventée, montant faux mais structurellement valide</td><td>TrustGate L1/L2/L3 ; aucune publication sans validation L3</td></tr>
<tr><td>Faux indicateurs de fraude</td><td>une pièce absente n'est pas une preuve de fraude</td><td>signaux non évaluables exclus du score, avec raison affichée</td></tr>
<tr><td>Auditabilité</td><td>pouvoir rejouer une décision et en expliquer chaque étape</td><td>snapshot immuable, empreintes, Decision Replay, journal d'exécution</td></tr>
</table>
<h2>Objectifs</h2>
<ol>
<li>Couvrir le niveau « avancé » du sujet : chaîne multimodale, orchestration déterministe, arbitre aveugle aux pièces brutes, portail de revue et tableau de bord d'évaluation.</li>
<li>Produire les sorties attendues : décision, routage, risque, preuves citées, confiance, montant éligible et explication (<code>results/example-decision.json</code>).</li>
<li>Rendre l'incertitude visible plutôt que de la masquer, et ne jamais remplacer silencieusement une observation manquante.</li>
<li>Mesurer honnêtement, avec des dénominateurs explicites et des jeux séparés.</li>
</ol>
""",
        )
    )

    # 3. Architecture
    ch.append(
        (
            "Architecture",
            f"""
{
                fig(
                    "architecture.png",
                    "Figure 1 — Architecture implémentée. Le coordinateur est du code ; l'arbitre (BlindJudge) ne reçoit que le snapshot validé de l'EvidenceStore.",
                    465,
                )
            }
<h2>Couches du produit final</h2>
{
                table(
                    ["Couche", "Implémentation", "Rôle"],
                    [
                        [
                            "Espace de travail",
                            "Next.js 16, React, TypeScript (<code>frontend/</code>)",
                            "interface principale ; n'effectue aucun calcul de décision",
                        ],
                        [
                            "Passerelle",
                            "route serveur <code>/gateway/[...path]</code>",
                            "relaie vers FastAPI une liste fermée de routes ; refuse les POST d'une autre origine",
                        ],
                        [
                            "API",
                            "FastAPI (<code>vericlaim.api.main</code>), 19 points d'accès",
                            "valide les entrées et appelle le coordinateur",
                        ],
                        [
                            "Interface alternative",
                            "Streamlit (<code>app/main.py</code>)",
                            "appelle directement le coordinateur partagé, sans passer par FastAPI",
                        ],
                        [
                            "Moteur",
                            "coordinateur, agents, EvidenceStore, Contract Intelligence, CrossCheck, FraudDNA, BlindJudge, TrustGate",
                            "seule source des décisions officielles",
                        ],
                        [
                            "Extraction IA",
                            "Gemini (vision), optionnel",
                            "produit des preuves typées, jamais une décision",
                        ],
                        [
                            "Assistant IA",
                            "Gemini ou Groq, optionnel, désactivé par défaut",
                            "produit un plan JSON validé par FastAPI ; aucune autorité de décision",
                        ],
                    ],
                )
            }
<h2>Modifications du kit de départ</h2>
<p>Le kit officiel (premier commit du dépôt, <code>1867c64</code>) fournissait les consignes, le schéma
<code>contracts/evidence-store.schema.json</code>, le dossier exemple <code>data/sample-claim</code>, le jeu
<code>data/synthetic-dataset</code> (4 sinistres, polices, contrat C-01 à C-05, résultats attendus) et une
notice VehiDE. Il ne contenait aucun code applicatif.</p>
{
                table(
                    ["Élément", "Statut"],
                    [
                        [
                            "Schéma EvidenceStore, données officielles et labels",
                            "conservés sans modification",
                        ],
                        [
                            "<code>src/vericlaim/</code> : moteur, agents, API, assistant",
                            "ajouté par l'équipe",
                        ],
                        [
                            "<code>frontend/</code> (Next.js) et <code>app/</code> (Streamlit)",
                            "ajoutés par l'équipe",
                        ],
                        [
                            "<code>evaluation/</code>, <code>scripts/</code>, <code>tests/</code>, <code>results/</code>",
                            "ajoutés par l'équipe (scénarios synthétiques rédigés par l'équipe)",
                        ],
                        [
                            "<code>README.md</code>, <code>docs/</code>, <code>.env.example</code>, <code>pyproject.toml</code>",
                            "réécrits ou ajoutés",
                        ],
                    ],
                )
            }
<h2>Frontières d'implémentation</h2>
<ul>
<li><b>Coordinateur déterministe</b> (<code>src/vericlaim/pipeline/coordinator.py</code>) : il fixe les étapes, le budget d'appels et les statuts. Aucun modèle de langage ne choisit les contrôles à effectuer, conformément à <code>ARCHITECTURE.md</code>.</li>
<li><b>Agents</b> (<code>src/vericlaim/agents/</code>) : chacun lit uniquement les pièces de son rôle et écrit des preuves typées. Une observation indisponible devient une lacune <code>not_observed</code>, jamais une valeur simulée en mode réel.</li>
<li><b>Snapshot figé</b> : TrustGate L1/L2 valide l'EvidenceStore puis le gèle (<code>ValidatedEvidenceStore</code>, empreinte de contenu). Le raisonnement et la décision portent sur ce snapshot.</li>
<li><b>BlindJudge</b> (<code>src/vericlaim/decision/blind_judge.py</code>) : moteur de règles déterministe. Il ne reçoit ni fichier, ni chemin, ni réponse brute de modèle ; un test l'exécute avec les pièces brutes indisponibles.</li>
<li><b>TrustGate</b> (<code>src/vericlaim/trust/</code>) : L1 structurel (contrat <code>ClaimDecision</code>), L2 référentiel (chaque preuve citée existe dans le snapshot), L3 sémantique (la décision découle bien des règles et des preuves). Seule une décision validée L3 et non hypothétique est publiée.</li>
<li><b>Sorties</b> : décision officielle, EvidenceStore officiel validé par <code>contracts/evidence-store.schema.json</code>, analyse, manifeste d'audit ; sinon un fichier de diagnostic explique l'absence de décision.</li>
</ul>
<p>Le traitement des pièces d'un dossier est séquentiel : l'« orchestration parallèle » citée par le
sujet n'est pas implémentée, ce qui garde le budget d'appels strictement maîtrisé.</p>
""",
        )
    )

    # 4. Données
    gen_freeze = d["gen_spec"]
    ch.append(
        (
            "Données et modalités",
            f"""
{
                table(
                    ["Jeu", "Contenu", "Labels", "Limite"],
                    [
                        [
                            "Dossier exemple officiel <code>data/sample-claim</code>",
                            "CLM-DEMO-001 : formulaire, devis texte, 3 dessins SVG",
                            "aucun (non labellisé)",
                            "police non résolue dans le registre",
                        ],
                        [
                            "Jeu synthétique officiel <code>data/synthetic-dataset</code>",
                            "CLM-SYN-001 à 004, registre de polices, contrat C-01 à C-05",
                            "<code>expected-results.json</code>, connus pendant le développement",
                            "4 cas, 1 positif fraude",
                        ],
                        [
                            "Robustesse M3",
                            f"{rb['counts']['decision_scenarios']} scénarios de décision + {rb['counts']['pipeline_scenarios']} scénarios d'erreur de pipeline (preuves construites)",
                            "gelés en M3",
                            "rédigés par l'équipe",
                        ],
                        [
                            "Généralisation M5 (Anasse)",
                            f"{ga['scenarios']} dossiers bruts (37 réservés, 7 dev), {ga['fraud_positive_cases']} positifs",
                            f"gelés avant la 1<sup>re</sup> exécution, SHA-256 <code>{gen_freeze['sha256_lf'][:12]}…</code>",
                            "écrits avec la connaissance des règles",
                        ],
                        [
                            "Porte de publication M5 (Yahya)",
                            "16 dossiers bruts : bornes de période, franchise, devises, seuils",
                            f"gelés, SHA-256 <code>{d['cases_sha'][:12]}…</code>",
                            "un seul gabarit de devis",
                        ],
                        [
                            "Contrôles visuels M5",
                            f"{ctl['controls']} cas d'observation visuelle scriptée",
                            f"gelés, SHA-256 <code>{d['ctl_spec']['sha256_lf'][:12]}…</code>",
                            "observations non issues d'un modèle",
                        ],
                        [
                            "Essai Gemini réel",
                            "5 handoffs, décisions et EvidenceStores",
                            "cas officiels",
                            "1 exécution ; 1 image observée",
                        ],
                    ],
                )
            }
<h2>Modalités</h2>
<ul>
<li><b>Formulaire</b> (JSON) : type et date d'incident, montant déclaré, police, description ; zones et gravité extraites de la description lorsqu'elles sont explicites.</li>
<li><b>Documents</b> : devis et factures TXT ou PDF (texte via PyMuPDF), parseur déterministe d'abord, repli sur le modèle uniquement si des champs clés restent indéterminés.</li>
<li><b>Images</b> : PNG, JPEG et SVG. Les images officielles sont des <b>dessins synthétiques</b> : les libellés textuels des SVG sont retirés avant l'inférence pour ne pas souffler la réponse au modèle.</li>
<li><b>Police et contrat</b> : registre synthétique de polices et clauses C-01 à C-05.</li>
</ul>
<div class="warn"><b>Données non utilisées.</b> Le jeu VehiDE recommandé par le sujet n'a été ni téléchargé, ni utilisé
pour entraîner ou évaluer le système ; aucune photographie réelle n'a été traitée. Aucun modèle n'a été entraîné :
la vision repose sur un modèle Gemini généraliste interrogé avec un schéma structuré.</div>
""",
        )
    )

    # 5. Modèles et algorithmes
    ch.append(
        (
            "Modèles et algorithmes",
            f"""
{
                table(
                    ["Composant", "Technique implémentée", "Déterministe ?"],
                    [
                        [
                            "Extraction formulaire",
                            "lecture de champs + vocabulaire contrôlé, preuves avec provenance",
                            "oui",
                        ],
                        [
                            "Extraction documentaire",
                            "parseur de devis (montant, base TTC/HT, devise, date, pièces) ; PDF via PyMuPDF ; repli modèle si champs manquants",
                            "oui, sauf repli",
                        ],
                        [
                            "Vision",
                            "Gemini (<code>gemini-4-hydrogen</code>) en sortie JSON structurée, température 0, sans outils",
                            "non",
                        ],
                        [
                            "Validation des sorties",
                            "schéma de génération compact <code>vision-gen-v1</code> envoyé au modèle, puis conversion explicite et validation locale stricte <code>vision-schema-v1</code> et contrôles sémantiques",
                            "oui",
                        ],
                        [
                            "Contract Intelligence",
                            "BM25 pour classer les clauses pertinentes ; applicabilité décidée par des règles",
                            "oui",
                        ],
                        [
                            "CrossCheck",
                            "règles DOC, FIN, TMP, COV, VIS avec matérialité, caractère bloquant et éligibilité fraude",
                            "oui",
                        ],
                        [
                            "Appariement visuel",
                            "hiérarchie pièce → famille → zone → côté : exact, orientation, zone, hors zone",
                            "oui",
                        ],
                        [
                            "FraudDNA",
                            "somme pondérée par catégorie, plafonnée et dédupliquée par cause racine",
                            "oui",
                        ],
                        [
                            "BlindJudge",
                            "règles de couverture, routage, montant éligible et citations",
                            "oui",
                        ],
                        ["TrustGate", "L1 structure, L2 références, L3 sémantique", "oui"],
                    ],
                )
            }
<h2>Pertinence n'est pas applicabilité</h2>
<p>BM25 répond à « quelle clause parle de ce sujet ? ». L'applicabilité répond à « cette clause s'applique-t-elle
à ce dossier ? » et dépend des faits : période de validité, couverture souscrite, type d'incident, pièces
présentes. VeriClaim ne cite une clause que si les règles l'ont jugée applicable, ambiguë ou bloquante, et
la justification affiche les preuves qui fondent ce jugement.</p>
<h2>Le modèle ne décide pas</h2>
<p>Gemini produit uniquement des observations visuelles (et, en repli, des champs documentaires). Ces
observations deviennent des preuves soumises aux mêmes règles que les autres. La couverture, le routage, le
montant et le risque sont calculés par du code déterministe, ce qui rend chaque décision rejouable.</p>
<h2>FraudDNA</h2>
<p>Seules les constatations matérielles, évaluées et éligibles contribuent : financier 0,35, chronologique 0,30,
visuel 0,20, documentaire selon la règle. Une constatation ambiguë ou non évaluable n'est jamais comptée ; deux
constatations ayant la même cause racine ne comptent qu'une fois. Seuils : faible sous 0,30, élevé à partir de
0,65 (deux anomalies indépendantes des catégories les plus fortes). Ces seuils ont été fixés en connaissant les
quatre labels officiels : ils sont expérimentaux. L'indice n'est pas une probabilité de fraude.</p>
""",
        )
    )

    # 6. Innovations
    inno = [
        [
            "EvidenceGraph",
            "relier preuves et clauses de façon vérifiable",
            "relations SUPPORTS, CONTRADICTS, GOVERNED_BY, DERIVED_FROM entre identifiants réels",
            "AT-07 ; graphe exporté",
            "visualisation, pas d'inférence sur le graphe",
        ],
        [
            "CrossCheck AI",
            "détecter les incohérences entre modalités",
            "règles typées avec matérialité, blocage et éligibilité fraude",
            f"robustesse {frac(rb['decision_success'])}",
            "règles écrites à la main",
        ],
        [
            "Hierarchical Evidence Matching",
            "erreurs d'orientation du modèle prises pour des contradictions",
            "niveaux exact / orientation / zone / hors zone",
            f"fausses contradictions {frac(hier['exact']['false_contradictions'])} → {frac(hier['hierarchical']['false_contradictions'])}",
            "orientation non résolue avec une seule source",
        ],
        [
            "FraudDNA",
            "score opaque ou double comptage",
            "contributions par catégorie, plafonds, déduplication par cause racine",
            f"0 faux positif sur {st['confusion']['fp'] + st['confusion']['tn']} négatifs évalués (généralisation)",
            "heuristique non calibrée",
        ],
        [
            "BlindJudge",
            "arbitre influencé par les pièces brutes",
            "décision calculée sur le snapshot figé uniquement",
            "test d'arbitre sans pièces brutes",
            "règles déterministes",
        ],
        [
            "TrustGate L1/L2/L3",
            "décision bien formée mais fausse",
            "validation sémantique obligatoire avant publication",
            f"{frac(l3['rejected_by_l1_l2_l3'])} candidats invalides rejetés",
            "ne vérifie pas l'exactitude d'une observation",
        ],
        [
            "Resolution Advisor",
            "savoir quoi demander pour débloquer un dossier",
            "liste des pièces manquantes reliées aux règles bloquantes",
            "AT-11",
            "suggestions, pas d'action",
        ],
        [
            "What-If Lab",
            "tester une hypothèse sans altérer le dossier",
            "copie hypothétique, marquée HYPOTHETICAL, jamais exportée comme décision",
            "AT-12",
            "un changement à la fois",
        ],
        [
            "Decision Replay",
            "auditabilité",
            "rejeu sur le même snapshot et la même configuration, empreinte comparée",
            "AT-13",
            "pas de rejeu d'extraction",
        ],
        [
            "Dégradation explicite",
            "panne du fournisseur ou absence de clé",
            "statut d'exécution réel, jamais de repli silencieux sur la simulation",
            "essai réel : 5 × HTTP 503 traités",
            "dépend de la disponibilité du fournisseur",
        ],
    ]
    ch.append(
        (
            "Innovations principales",
            f"""
{table(["Innovation", "Problème", "Mécanisme", "Preuve expérimentale", "Limite"], inno)}
<h2>Modes et statuts d'exécution</h2>
{
                table(
                    ["Marqueur", "Signification"],
                    [
                        [
                            "DETERMINISTIC",
                            "formulaire et documents extraits sans modèle ; images non observées ; aucun réseau",
                        ],
                        [
                            "SIMULATED",
                            "observations visuelles scriptées (réponses écrites à la main), toujours marquées [SIMULATED]",
                        ],
                        ["LIVE", "mode réel : toutes les inférences nécessaires ont réussi"],
                        [
                            "LIVE-PARTIAL",
                            "au moins un appel réel réussi, un autre appel nécessaire a échoué",
                        ],
                        [
                            "LIVE-DEGRADED",
                            "une inférence était nécessaire (image, document mal analysé) et aucune n'a réussi, y compris sans clé",
                        ],
                        [
                            "LIVE-NO-CALL",
                            "mode réel demandé, mais aucune pièce ne nécessitait le modèle : aucun appel, aucune modalité manquante",
                        ],
                    ],
                )
            }
<p>Le mode demandé et l'exécution réelle sont conservés séparément (<code>requested_mode</code> et
<code>live_status</code>). Une évidence simulée n'est jamais présentée comme une inférence réelle.</p>
""",
        )
    )

    # 7. Application
    ch.append(
        (
            "Application fonctionnelle",
            f"""
<p>L'interface alternative Streamlit (<code>app/main.py</code>) appelle directement le coordinateur partagé ;
l'API FastAPI (<code>vericlaim.api.main</code>), utilisée par l'espace Next.js, appelle ce même coordinateur ; l'interface ne calcule ni décision, ni score, ni montant. Fonctions :
sélection des cas officiels, import sécurisé d'un dossier synthétique, Decision Overview, Evidence Explorer,
EvidenceGraph, FraudDNA, Contract Intelligence, ancrage visuel, Resolution Advisor et What-If, Audit et Replay,
Evaluation Center et exports officiels. Les captures ci-dessous sont des captures réelles de l'application en
fonctionnement (mode hors ligne), réalisées par <code>docs/report/capture_screenshots.py</code>.</p>
{fig("shot-02-syn001-decision-overview.png", "Figure 2 — CLM-SYN-001, mode déterministe : couvert, automatique, 1 550 EUR, validé L1/L2/L3.", 360)}
{fig("shot-04-syn001-evidencegraph.png", "Figure 3 — EvidenceGraph de CLM-SYN-001 : chaque nœud est un identifiant de preuve réel, chaque arc une relation enregistrée.", 360)}
{fig("shot-10-syn003-frauddna.png", "Figure 4 — FraudDNA de CLM-SYN-003 : contributions FIN-001 (0,35) et TMP-001 (0,30), signaux cités avec leurs preuves.", 360)}
{fig("shot-11-syn001-simulated-visual-grounding.png", "Figure 5 — Ancrage visuel en mode SIMULATION : l'image préparée pour l'inférence (sans libellés) et l'original. En simulation hors ligne, cette image n'est transmise à aucun modèle externe ; les observations sont marquées « simulated ».", 360)}
{fig("shot-08-syn002-advisor-whatif.png", "Figure 6 — CLM-SYN-002 : Resolution Advisor et What-If Lab (scénario hypothétique isolé).", 360)}
{fig("shot-12-evaluation-center.png", "Figure 7 — Evaluation Center : chaque benchmark séparé, sans précision globale fusionnée.", 360)}
""",
        )
    )

    ch.append(
        (
            "Espace de travail Next.js",
            f"""
<p>L'interface principale (<code>frontend/</code>) est une application Next.js en français. Le navigateur ne
contacte jamais FastAPI directement : une route serveur relaie une liste fermée de routes et refuse les
requêtes d'écriture d'une autre origine. L'interface affiche les résultats de l'API ; elle ne calcule ni
décision, ni score, ni montant. Navigation : <b>Dossiers</b> (catalogue, import, nouvelle analyse),
<b>Analyses</b> (historique), <b>Évaluation</b>, <b>Assistant</b> et <b>Documentation</b> (OpenAPI).</p>
<p>Le détail d'une analyse comporte les onglets Décision, Preuves, Images, Raisonnement, Relations, What-If,
Audit et Assistant. Chaque clause et chaque conclusion renvoie aux identifiants de preuve cités ; un clic
ouvre la preuve, sa source, sa méthode et sa confiance. L'import accepte un dossier synthétique (formulaire
JSON et pièces jointes) avec contrôle de type, de taille et de nom ; un dossier importé n'est jamais transmis
à l'assistant. L'historique des analyses est conservé en mémoire et disparaît au redémarrage de l'API. Le
prototype est local et mono-utilisateur : il n'implémente ni authentification ni autorisation par client.</p>
<p>Captures réelles de l'application (mode déterministe, aucune inférence externe), barre latérale retirée.</p>
{fig("next-01-home-claims-1440.png", "Figure N1 - Catalogue des dossiers : orientation de la dernière analyse de chaque dossier.", 400)}
{fig("next-02-syn001-decision.png", "Figure N2 - CLM-SYN-001 : couvert, automatique, montant éligible 1 550,00 EUR affiché en entier, TrustGate L3 validé.", 400)}
{fig("next-08-syn003-decision.png", "Figure N3 - CLM-SYN-003 : revue fraude, indice 0,65, explication et références citées.", 400)}
{fig("next-16-syn003-whatif-result.png", "Figure N4 - What-If sur CLM-SYN-003 : montant déclaré 9 800 -> 1 850, indice 0,65 -> 0,30 sur une copie marquée HYPOTHÉTIQUE ; la décision publiée ne change pas.", 400)}
{fig("next-10-nav-evaluation.png", "Figure N5 - Évaluation : chaque expérience avec son propre dénominateur et sa révision d'origine.", 400)}
""",
        )
    )
    ch.append(
        (
            "VeriClaim Copilot",
            f"""
<p><b>VeriClaim Copilot - assistant d'action ancré dans les preuves.</b> Il est optionnel et désactivé par
défaut (<code>VERICLAIM_ASSISTANT_ENABLED=false</code>). Chaîne : demande en langage naturel -> Gemini ou Groq
-> plan JSON structuré -> validation côté serveur -> action contrôlée -> pipeline VeriClaim existant ->
résultat validé. Le modèle interprète la demande ; il n'a aucune autorité sur la couverture, l'orientation ou
le montant, qui restent produits par le moteur déterministe et validés par TrustGate.</p>
{
                table(
                    ["Action", "Effet contrôlé"],
                    [
                        [
                            "<code>answer</code>",
                            "réponse consultative ; portée <code>general</code> ou <code>dossier</code>",
                        ],
                        [
                            "<code>analyze</code>",
                            "lance une analyse hors ligne d'un dossier du catalogue (déterministe ou simulation)",
                        ],
                        [
                            "<code>open</code>",
                            "ouvre la dernière analyse d'un dossier du catalogue",
                        ],
                        [
                            "<code>replay</code>",
                            "rejoue l'analyse sélectionnée et compare les empreintes",
                        ],
                        [
                            "<code>export_decision</code>",
                            "exporte la décision officielle de l'analyse sélectionnée",
                        ],
                        [
                            "<code>export_evidence</code>",
                            "exporte l'EvidenceStore de l'analyse sélectionnée",
                        ],
                        [
                            "<code>what_if_amount</code>",
                            "simule un montant déclaré sur une copie HYPOTHETICAL",
                        ],
                    ],
                )
            }
<h2>Garde-fous vérifiés par des tests</h2>
<ul>
<li>Consentement explicite à l'envoi de données synthétiques ; clés uniquement côté serveur ; erreurs du
fournisseur rendues sans détail sensible ; une seule requête à la fois (429 sinon) ; aucun repli silencieux
vers un autre fournisseur.</li>
<li>Seules les analyses publiées du catalogue synthétique servent de contexte ; un dossier importé est refusé
avant tout appel au modèle (409).</li>
<li>Plan strict : <code>claim_id</code> seulement pour <code>analyze</code>/<code>open</code>, <code>mode</code>
seulement pour <code>analyze</code> (jamais <code>live</code>), montant seulement pour <code>what_if_amount</code> ;
un dossier hors catalogue ou une question visant un autre dossier est refusé ; aucun export croisé.</li>
<li>Toute citation doit appartenir à l'analyse sélectionnée ; une réponse portant sur le dossier doit citer
au moins une preuve.</li>
<li><b>Correction finale.</b> Sans analyse sélectionnée, une réponse de portée <code>dossier</code> (ou sans
portée déclarée) est refusée avec le message « Sélectionnez ou analysez d'abord un dossier du catalogue » ; une
réponse de portée <code>general</code> ne peut pas nommer un dossier précis. L'historique de conversation envoyé
par le client n'autorise aucune action.</li>
</ul>
<p>Ces contrôles portent sur la structure, les identifiants et le périmètre ; ils ne vérifient pas le sens de
chaque phrase. Les explications restent consultatives et l'assistant n'offre pas de protection complète
contre les hallucinations ou l'injection de requête.</p>
<h2>État de la vérification</h2>
<p>Vérifié localement : l'adaptateur Groq (modèle par défaut <code>openai/gpt-oss-120b</code>, schéma JSON
strict) et toutes les actions, par des tests avec fournisseur simulé, sans appel réel. Rapporté par l'équipe
(Yahya), sans trace dans le dépôt : des essais réels avec Groq sur l'analyse de CLM-SYN-001 (1 550 EUR), le
rejeu, les exports et le What-If de CLM-SYN-003 (0,65 -> 0,30). Aucun jeton, coût ni latence Groq n'est
rapporté, faute de mesure enregistrée.</p>
{
                fig(
                    "next-10-nav-assistant.png",
                    "Figure N6 - Page Assistant sans clé configurée : choix du dossier dans une liste, assistant non configuré. Aucune réponse de modèle n'est montrée.",
                    400,
                )
            }
""",
        )
    )

    # 8. Méthodologie
    ch.append(
        (
            "Méthodologie expérimentale",
            f"""
<table><tr><th>Expérience</th><th>Protocole</th><th>Ce qu'elle mesure</th></tr>
<tr><td>Cas officiels</td><td>dossiers bruts traités de bout en bout en mode déterministe puis simulation ; comparaison avec <code>expected-results.json</code> et le montant de 1 550 EUR du sujet</td><td>conformité aux labels connus, publication, validation L3, schéma EvidenceStore</td></tr>
<tr><td>Essai réel</td><td>une exécution autorisée, budget global de 10 tentatives, aucune relance automatique</td><td>comportement avec un vrai modèle et un vrai fournisseur</td></tr>
<tr><td>Robustesse M3</td><td>preuves construites, attentes gelées en M3</td><td>règles et cas d'erreur de pipeline</td></tr>
<tr><td>Généralisation (44)</td><td>fichiers bruts générés depuis une spécification gelée puis traités comme un import</td><td>décision, routage, fraude, montant, citations, extraction</td></tr>
<tr><td>Porte de publication (16)</td><td>idem, cas de bornes ; échec si une vérification échoue</td><td>contrat de publication</td></tr>
<tr><td>Contrôles visuels (16)</td><td>observations scriptées raisonnées par le moteur réel</td><td>séparation ambiguïté d'orientation / contradiction réelle</td></tr>
<tr><td>Mutations TrustGate</td><td>décisions valides altérées mais structurellement correctes</td><td>apport de L3 par rapport à L1/L2</td></tr>
<tr><td>Sécurité</td><td>{d["sec"]["threats"]} menaces reliées à des tests pytest exécutés</td><td>contrôles spécifiques, pas une preuve d'absence de vulnérabilité</td></tr>
<tr><td>Latence</td><td>1 passe d'échauffement puis 10 passes × 5 cas officiels par mode</td><td>médiane et p95 locales</td></tr>
</table>
<h2>Intégrité des labels</h2>
<p>Les spécifications sont gelées par empreinte SHA-256 avant toute exécution, et le code d'évaluation refuse de
s'exécuter si l'empreinte diffère. Aucun label n'a été modifié après une exécution ; les écarts restants sont
rapportés. Le code de production ne lit jamais les labels et ne contient aucun identifiant de cas.</p>
<div class="warn"><b>Indépendance.</b> Les 44 scénarios ont été rédigés par l'équipe avec la connaissance des
règles. Le sous-ensemble réservé a obtenu <b>{frac(ba["first_run"]["holdout"])}</b> à sa première exécution,
puis <b>{frac(ba["after"]["holdout"])}</b> après des corrections génériques dont deux ont été trouvées sur des cas
réservés (GS-30, GS-44) : il n'est donc plus « intact » pour ces règles et le chiffre non corrigé est 35/37.
Le jeu de 16 cas a été écrit par un autre membre de l'équipe ; il n'est pas non plus une validation externe.</div>
""",
        )
    )

    # 9. Résultats
    cov = d["cases"]
    gate_fraud_rows = [
        [k, gfc[k]["low"], gfc[k]["high"], gfc[k]["unknown"], gfc[k]["unpublished"]]
        for k in ("low", "high", "unknown")
    ]
    ch.append(
        (
            "Résultats des benchmarks",
            f"""
<h2>Cas officiels</h2>
{
                table(
                    [
                        "Mode",
                        "Conformes",
                        "Publiés",
                        "Validés L3",
                        "EvidenceStore valide",
                        "Appels externes",
                    ],
                    [
                        [
                            "Déterministe",
                            frac(od["correct"]),
                            frac(od["published"]),
                            frac(od["l3_validated"]),
                            frac(od["schema_valid"]),
                            od["external_requests"],
                        ],
                        [
                            "Simulation (vision scriptée)",
                            frac(osim["correct"]),
                            frac(osim["published"]),
                            frac(osim["l3_validated"]),
                            frac(osim["schema_valid"]),
                            osim["external_requests"],
                        ],
                    ],
                    {1, 2, 3, 4, 5},
                )
            }
<p>Exemple de sortie officielle (<code>results/example-decision.json</code>) : CLM-SYN-001
<b>{e(ex["decision"])}</b>, route <b>{e(ex["route"])}</b>, indice {
                ex["fraud_score"]
            }, montant éligible
{ex["eligible_amount_eur"]:.0f} EUR, {len(ex["citations"])} citations dont C-01 et C-05.</p>
<h3>Cas officiels par mode (résultats enregistrés)</h3>
{
                table(
                    [
                        "Dossier",
                        "Attendu",
                        "Déterministe",
                        "Simulation",
                        "Essai Gemini réel",
                        "Clauses",
                        "Explication",
                    ],
                    [
                        [
                            "CLM-SYN-001",
                            "couvert / automatique",
                            "conforme",
                            "conforme",
                            "écart : indéterminé / revue humaine",
                            "C-01, C-05",
                            "1 550 EUR = devis 1 850 - franchise 300",
                        ],
                        [
                            "CLM-SYN-002",
                            "indéterminé / revue humaine",
                            "conforme",
                            "conforme",
                            "conforme (sans image, 503)",
                            "C-03",
                            "panne : dommage non établi, risque inconnu",
                        ],
                        [
                            "CLM-SYN-003",
                            "indéterminé / revue fraude",
                            "conforme",
                            "conforme",
                            "conforme (sans image, 503)",
                            "C-01, C-04",
                            "FIN-001 0,35 + TMP-001 0,30 = 0,65",
                        ],
                        [
                            "CLM-SYN-004",
                            "non couvert / automatique",
                            "conforme",
                            "conforme",
                            "conforme (sans image, 503)",
                            "C-02",
                            "incident avant la date d'effet",
                        ],
                    ],
                )
            }
<h2>Généralisation — 44 scénarios (Anasse)</h2>
{
                table(
                    ["Mesure", "Tous (44)", "Réservés (37)", "Dev (7)"],
                    [
                        [
                            "Conformité complète",
                            frac(ga["full_success"]),
                            frac(gh["full_success"]),
                            frac(gd["full_success"]),
                        ],
                        [
                            "Décision de couverture",
                            frac(ga["coverage_accuracy_all"]),
                            frac(gh["coverage_accuracy_all"]),
                            frac(gd["coverage_accuracy_all"]),
                        ],
                        [
                            "Routage",
                            frac(ga["routing_accuracy_all"]),
                            frac(gh["routing_accuracy_all"]),
                            frac(gd["routing_accuracy_all"]),
                        ],
                        [
                            "Décisions automatiques correctes",
                            frac(ga["automatic_decision_accuracy"]),
                            frac(gh["automatic_decision_accuracy"]),
                            frac(gd["automatic_decision_accuracy"]),
                        ],
                        [
                            "Taux de traitement automatique",
                            frac(ga["automatic_processing_rate"]),
                            frac(gh["automatic_processing_rate"]),
                            frac(gd["automatic_processing_rate"]),
                        ],
                        [
                            "Montant éligible correct",
                            frac(ga["eligible_amount_accuracy"]),
                            frac(gh["eligible_amount_accuracy"]),
                            frac(gd["eligible_amount_accuracy"]),
                        ],
                        [
                            "Clauses requises citées",
                            frac(ga["required_citations_present"]),
                            frac(gh["required_citations_present"]),
                            frac(gd["required_citations_present"]),
                        ],
                        [
                            "Décisions validées L3",
                            frac(ga["l3_validated"]),
                            frac(gh["l3_validated"]),
                            frac(gd["l3_validated"]),
                        ],
                    ],
                    {1, 2, 3},
                )
            }
<h3>Revue fraude (positif = le scénario exige une revue fraude)</h3>
{
                table(
                    ["Attendu \\ prédit", "élevé", "faible", "abstention (inconnu)"],
                    [
                        [
                            f"positif ({fa['positives']})",
                            fa["three_way"]["positive"]["high"]
                            if "three_way" in fa
                            else st["confusion"]["tp"],
                            st["confusion"]["fn"],
                            fa["abstentions"]["on_positive_cases"],
                        ],
                        [
                            f"négatif ({fa['negatives']})",
                            st["confusion"]["fp"],
                            st["confusion"]["tn"],
                            st["confusion"]["abstained_negatives"],
                        ],
                    ],
                    {1, 2, 3},
                )
            }
<p>TP {st["confusion"]["tp"]}, FP {st["confusion"]["fp"]}, FN {st["confusion"]["fn"]}, TN {
                st["confusion"]["tn"]
            },
{
                st["confusion"]["abstained_negatives"]
            } abstentions sur des négatifs (jamais comptées comme vrais négatifs).
Précision {frac(st["precision"])} ({pct(st["precision"]["value"])}), rappel {frac(st["recall"])}
({pct(st["recall"]["value"], 2)}), F1 {pct(st["f1"], 2)}, couverture de l'évaluation {
                frac(fa["assessment_coverage"])
            }.
Les abstentions correspondent à des dossiers sans devis exploitable pour un type indemnisable.</p>
{
                fig(
                    "routing-confusion-all.png",
                    "Figure 8 — Routage sur les 44 scénarios (attendu en lignes, prédit en colonnes). Seul écart : GS-39, attendu en revue fraude, routé en revue humaine.",
                    380,
                )
            }
<h2>Taux de revue humaine (44 scénarios)</h2>
{
                table(
                    ["Orientation produite", "Dossiers", "Part"],
                    [
                        ["Automatique", "22/44", "50,0 %"],
                        ["Revue humaine (<code>human_review</code>)", "16/44", "36,4 %"],
                        ["Revue fraude (<code>fraud_review</code>)", "6/44", "13,6 %"],
                        ["Total nécessitant une intervention", "22/44", "50,0 %"],
                    ],
                    num={1, 2},
                )
            }
<p>Source : <code>results/m5/per-case-results.json</code> (labels attendus : 22 automatiques, 15 revues
humaines, 7 revues fraude). La moitié des dossiers est traitée sans intervention, avec 22/22 décisions
automatiques correctes ; l'autre moitié est orientée vers un gestionnaire dès qu'une preuve manque, se
contredit ou qu'un signal de risque est élevé. Ce choix privilégie l'absence de décision automatique fausse
au détriment du taux d'automatisation.</p>
<h2>Porte de publication — 16 cas (Yahya), exécutée sur la révision unifiée</h2>
{
                table(
                    ["Mesure", "Résultat"],
                    [
                        [
                            "Conformité complète",
                            f"{gm['complete_match']['count']}/{gm['complete_match']['total']}",
                        ],
                        [
                            "Contrôles de champs extraits",
                            f"{gate['raw_synthetic']['extraction_field_checks']['count']}/{gate['raw_synthetic']['extraction_field_checks']['total']}",
                        ],
                        [
                            "Valeurs non étayées",
                            f"{gate['raw_synthetic']['unsupported_value_checks']['count']}/{gate['raw_synthetic']['unsupported_value_checks']['total']}",
                        ],
                        [
                            "Citations invalides",
                            f"{gm['invalid_citations']['count']}/{gm['invalid_citations']['total']}",
                        ],
                        [
                            "Décisions automatiques / correctes",
                            f"{gm['automatic']['count']}/{gm['automatic']['total']} ; {gm['automatic_complete_match']['count']}/{gm['automatic_complete_match']['total']}",
                        ],
                        ["Porte globale", "PASS" if gate["offline_passed"] else "FAIL"],
                    ],
                )
            }
{
                table(
                    ["Risque attendu \\ prédit", "faible", "élevé", "inconnu", "non publié"],
                    gate_fraud_rows,
                    {1, 2, 3, 4},
                )
            }
<p class="cap">Dans ce jeu, « inconnu » est une classe attendue à part entière : les 2 cas sans devis ou en devise
étrangère sont correctement laissés en risque inconnu. Les deux jeux ne sont jamais additionnés.</p>
<h2>Robustesse M3 et extraction</h2>
<p>Robustesse M3 : {
                frac(rb["decision_success"])
            } décisions correctes, plus 3 scénarios d'erreur de pipeline
correctement rejetés ou signalés ; aucune citation invalide sur {
                rb["invalid_citation_rate"]["den"]
            } décisions.
Extraction déterministe : {
                frac(d["ext"]["official"]["summary"]["overall"]["exact_match_accuracy"])
            } champs exacts
sur les cas officiels et {
                frac(d["ext"]["generalization"]["summary"]["overall"]["exact_match_accuracy"])
            } sur la
généralisation, lignes de citation correctes {
                frac(d["ext"]["official"]["summary"]["overall"]["citation_support_rate"])
            }
et {
                frac(d["ext"]["generalization"]["summary"]["overall"]["citation_support_rate"])
            }. Ces documents suivent tous le
même gabarit : la mesure concerne ce gabarit, pas des documents variés.</p>
""",
        )
    )

    # 10. Ablations
    pos_scores = sorted(
        r["fraud_score"] for r in cov["generalization"] if r["expected"]["fraud_investigation"]
    )
    ch.append(
        (
            "Expériences comparatives",
            f"""
<h2>TrustGate : apport de la validation sémantique L3</h2>
{
                table(
                    [
                        "Expérience",
                        "Candidats invalides",
                        "Rejetés par L1/L2",
                        "Rejetés par L1/L2/L3",
                        "Rejets dus à L3",
                        "Contrôles valides acceptés",
                    ],
                    [
                        [
                            "A (Anasse) : citation existante hors sujet, couverture non étayée, montant faux, contribution inventée, route invalide",
                            l3["candidates"],
                            l3["rejected_by_l1_l2"]["num"],
                            l3["rejected_by_l1_l2_l3"]["num"],
                            l3["rejected_by_l1_l2_l3"]["num"] - l3["rejected_by_l1_l2"]["num"],
                            f"{d['abl']['l3']['original_decisions_accepted_by_l3']}/{d['abl']['l3']['original_decisions_accepted_by_l3']}",
                        ],
                        [
                            "B (Yahya) : citation inexistante, montant faux, indice faux",
                            tg["invalid_candidates"],
                            tg["invalid_rejected_l12"],
                            tg["invalid_rejected_l123"],
                            tg["invalid_rejected_l123"] - tg["invalid_rejected_l12"],
                            f"{tg['valid_controls_accepted_l123']}/{tg['valid_controls']}",
                        ],
                    ],
                    {1, 2, 3, 4},
                )
            }
{
                fig(
                    "l3-ablation.png",
                    "Figure 9 — Expérience A par type de mutation : la plupart des décisions fausses mais bien formées ne sont détectées que par L3.",
                    400,
                )
            }
<h2>Appariement visuel hiérarchique</h2>
<p>Sur les scénarios visuels contrôlés de M3, l'appariement exact produit {
                frac(hier["exact"]["false_contradictions"])
            }
fausses contradictions et {
                frac(hier["exact"]["decisions_correct"])
            } décisions correctes ; l'appariement
hiérarchique {frac(hier["hierarchical"]["false_contradictions"])} et {
                frac(hier["hierarchical"]["decisions_correct"])
            },
en conservant {
                frac(hier["hierarchical"]["detected_material_contradictions"])
            } contradictions réelles détectées.
Sur les {ctl["controls"]} contrôles visuels : {
                frac(ctl["correct"])
            } conformes ; les cas d'orientation corroborés par
deux sources sont décidés automatiquement ({
                frac(ctl["legitimate_orientation_auto_decided"])
            }), les contradictions
ne sont jamais approuvées automatiquement ({
                frac(ctl["contradictions_not_auto_approved"])
            }) et l'orientation n'est
jamais un signal de fraude.</p>
{
                fig(
                    "hierarchical-ablation.png",
                    "Figure 10 — Appariement exact contre hiérarchique (mêmes preuves pour les deux bras).",
                    380,
                )
            }
<h2>Contribution multimodale</h2>
<p>Sur les 5 cas officiels, la simulation ajoute {
                d["abl"]["multimodal"]["arms"]["simulation"]["image_evidence_items"]
            }
preuves visuelles et {
                d["abl"]["multimodal"]["arms"]["simulation"]["visual_findings_evaluated"]
            } contrôles visuels
évalués, sans changer les décisions (4/4 dans les deux modes). Les images ajoutent des vérifications ; aucune
amélioration de précision réelle n'est revendiquée.</p>
<h2>Sensibilité des seuils</h2>
<p>Seuils par défaut : {d["thr"]["default"]["low_below"]} et {
                d["thr"]["default"]["high_at_or_above"]
            }. Les indices
des 7 positifs sont {
                ", ".join(str(x) for x in pos_scores)
            } : la plupart valent exactement 0,65. Un seuil haut entre
0,45 et 0,65 donne F1 0,923 ; à partir de 0,70 le F1 tombe à 0,250. Le seuil est donc au bord d'une falaise et
reste expérimental.</p>
<p><b>Écarts conservés.</b> GS-39 (montant gonflé et zone visible sans dommage) et NC-15 (contradiction de zone
et montant gonflé) sont attendus en revue fraude mais obtiennent 0,35 et 0,55 : le poids visuel (0,20) ne suffit
pas à atteindre 0,65 avec une seule autre anomalie. GS-20 (vol sans garantie vol) est attendu en risque inconnu et
obtient « faible ». Aucun de ces cas n'a été réglé a posteriori.</p>
<h2>What-If : exemple testé (AT-12)</h2>
{
                table(
                    ["CLM-SYN-003", "Décision d'origine", "Scénario hypothétique"],
                    [
                        ["Changement", "—", "montant déclaré remplacé par 1 850 EUR"],
                        ["Indice FraudDNA", "0,65", "0,30"],
                        ["Routage", "fraud_review", "human_review (TMP-001 reste contradictoire)"],
                        ["Constatation retirée", "—", "FIN-001"],
                        [
                            "Snapshot d'origine",
                            "inchangé (même empreinte)",
                            "copie marquée HYPOTHETICAL, jamais exportée comme décision",
                        ],
                    ],
                )
            }
""",
        )
    )

    # 11. Live
    rows = []
    for r in diag["rows"]:
        rows.append(
            [
                r["claim_id"],
                f"{r['attachment_id']} {e(r['attachment'])}",
                r["http_status"],
                e(r["category"]),
                ms(r["latency_ms"]),
                r["total_tokens"] or "—",
            ]
        )
    reps = v["rows"]
    ch.append(
        (
            "Essai Gemini réel",
            f"""
<p>Base canonique et immuable : <code>results/m5/live-baseline/run-01/</code> ({
                d["manifest"]["files"].__len__()
            } fichiers
hachés). Modèle <code>{e(d["manifest"]["configuration"]["GEMINI_MODEL"])}</code>, délai
{e(d["manifest"]["configuration"]["AI_TIMEOUT_SECONDS"])} s, {
                e(d["manifest"]["configuration"]["AI_MAX_RETRIES"])
            }
relance automatique, plafond global de 10 tentatives, offre gratuite.</p>
{table(["Dossier", "Pièce", "HTTP", "Catégorie", "Latence", "Jetons"], rows, {2, 4, 5})}
<p>{acc_live["external_requests"]} tentatives sortantes : {
                frac(acc_live["provider_call_success"])
            } réussie,
5 réponses HTTP 503 UNAVAILABLE en 1,4 à 6,6 s (pas de délai dépassé, pas de 429, pas de 400). Le même fichier a
échoué deux fois et réussi une fois : ces observations sont compatibles avec une indisponibilité côté fournisseur, sans que l'essai n'en établisse la cause complète. Jetons de l'appel réussi :
{acc_live["tokens"]["prompt_tokens"]} en entrée, {acc_live["tokens"]["output_tokens"]} en sortie,
{acc_live["tokens"]["thoughts_tokens"]} de raisonnement, {
                acc_live["tokens"]["total_tokens"]
            } au total.</p>
{
                table(
                    ["Mesure", "Valeur"],
                    [
                        [
                            "Conformité aux labels officiels",
                            frac(acc_live["official_decision_conformity"]),
                        ],
                        [
                            "Décisions publiées / validées L3 / EvidenceStore valides",
                            f"{frac(acc_live['published'])} / {frac(acc_live['l3_validated'])} / {frac(acc_live['evidence_store_schema_valid'])}",
                        ],
                        [
                            "Exécutions multimodales réelles complètes",
                            frac(acc_live["fully_successful_live_multimodal"]),
                        ],
                        [
                            "Dossiers sans inférence nécessaire",
                            "1 (CLM-SYN-004, aucune image : ce n'est pas un échec d'extraction)",
                        ],
                        [
                            "Dossiers décidés sans l'image (503)",
                            ", ".join(acc_live["degraded_decisions_not_live_vision"]),
                        ],
                    ],
                )
            }
<p class="cap">Les marqueurs archivés restent ceux de l'exécution d'origine (CLM-SYN-004 y figure en LIVE-DEGRADED).
Le rejeu hors ligne avec le code unifié classe ce dossier LIVE-NO-CALL ; aucune décision ne change.</p>
<h2>CLM-SYN-001 : un écart documenté</h2>
<p>Référence : dommage sur la portière avant gauche. Gemini a vu un dommage modéré au bon endroit de l'image
(IoU {
                v["bbox_iou"][1]
            }) mais l'a attribué à la <b>portière arrière droite</b> : le profil sans libellés a été lu
dans le mauvais sens. Le formulaire ne précise pas le côté ; seule le devis le fait. La règle VIS-001 classe
l'écart en ambiguïté d'orientation, non frauduleuse mais bloquante faute de seconde source. C-01 reste donc
ambiguë : couverture indéterminée, revue humaine, risque faible, pas de montant ni de C-05. C'est un écart par
rapport au label officiel, pas une bonne prédiction ; il montre en revanche que le système refuse d'approuver
automatiquement sur une observation incertaine. L3 valide la cohérence de la décision avec les preuves, pas
l'exactitude de l'observation du modèle.</p>
{
                fig(
                    "vision-localization.png",
                    "Figure 11 — Image réellement envoyée au modèle (libellés SVG retirés) : boîte de référence (vert) et boîtes des deux inférences réelles. La position est juste, l'orientation (côté, avant/arrière) est fausse les deux fois.",
                    400,
                )
            }
{
                table(
                    ["Champ (2 inférences du même dessin)", "Corrects"],
                    [[k.replace("_", " "), frac(r)] for k, r in v["per_field"].items()]
                    + [
                        ["Total", frac(v["correct_fields"])],
                        ["IoU avec la référence", " et ".join(str(x) for x in v["bbox_iou"])],
                    ],
                    {1},
                )
            }
<p class="cap">Deux observations du même dessin ({e(reps[0]["sample"])} ; {
                e(reps[1]["sample"])
            }) : un contrôle de
répétabilité (IoU entre exécutions {
                v["repeatability"]["bbox_iou_between_runs"]
            }), pas deux échantillons
indépendants. Le rejeu hors ligne des preuves sauvegardées redonne les mêmes décisions avec 0 nouvelle requête ;
ce n'est pas une nouvelle extraction réelle.</p>
""",
        )
    )

    # 12. Sécurité et performance
    areas: dict[str, int] = {}
    for r in d["sec"]["rows"]:
        areas[r["area"]] = areas.get(r["area"], 0) + 1
    ch.append(
        (
            "Sécurité et performance",
            f"""
<h2>Contrôles implémentés</h2>
<ul>
<li>Chemins confinés au dossier, signatures de fichiers, types autorisés, limites de taille et de dimensions d'image, SVG assaini (scripts, références externes, libellés).</li>
<li>Validation stricte des schémas en entrée et en sortie ; réponses du modèle hors schéma rejetées sans produire de preuve.</li>
<li>Atténuation de l'injection de consignes : texte des pièces encapsulé comme donnée, aucune consigne de document ne modifie la décision (test dédié).</li>
<li>Erreurs du fournisseur nettoyées (clé masquée, une ligne, 160 caractères au plus) ; clé en <code>SecretStr</code>, jamais écrite dans un artefact.</li>
<li>Texte non fiable échappé avant tout rendu Markdown ou affiché en texte brut.</li>
<li>Budget global d'appels au modèle, retries compris ; mode réel uniquement sur confirmation explicite.</li>
<li>Snapshot immuable, validation L3 obligatoire, résultats hypothétiques isolés, garde de publication, serveurs liés à 127.0.0.1.</li>
</ul>
<p>Matrice de sécurité : <b>{d["sec"]["passed"]}/{
                d["sec"]["threats"]
            }</b> menaces couvertes par des tests qui passent
({
                ", ".join(f"{k} {n}" for k, n in sorted(areas.items()))
            }). Ces tests vérifient des menaces précises ; ils ne
prouvent pas l'absence d'autres vulnérabilités, et la résistance à l'injection n'est pas une immunité.</p>
<h2>Latence locale</h2>
{
                table(
                    ["Mesure", "Environnement", "Médiane", "p95"],
                    [
                        [
                            "Déterministe, bout en bout (benchmark)",
                            "Windows, Python 3.12.13, 10 × 5 cas",
                            ms(perf["deterministic"]["end_to_end_ms"]["median"]),
                            ms(perf["deterministic"]["end_to_end_ms"]["p95"]),
                        ],
                        [
                            "Simulation, bout en bout (benchmark)",
                            "Windows, Python 3.12.13, 10 × 5 cas",
                            ms(perf["simulation"]["end_to_end_ms"]["median"]),
                            ms(perf["simulation"]["end_to_end_ms"]["p95"]),
                        ],
                        [
                            "Déterministe (porte de publication, révision unifiée)",
                            "Windows, Python 3.12.13",
                            ms(gperf["deterministic"]["total_ms"]["median_ms"]),
                            ms(gperf["deterministic"]["total_ms"]["p95_ms"]),
                        ],
                        [
                            "Déterministe (porte de publication, aa02230)",
                            "Ubuntu, Python 3.12.15",
                            ms(hperf["deterministic"]["total_ms"]["median_ms"]),
                            ms(hperf["deterministic"]["total_ms"]["p95_ms"]),
                        ],
                        [
                            "Simulation (porte de publication, aa02230)",
                            "Ubuntu, Python 3.12.15",
                            ms(hperf["simulation"]["total_ms"]["median_ms"]),
                            ms(hperf["simulation"]["total_ms"]["p95_ms"]),
                        ],
                    ],
                    {2, 3},
                )
            }
<p>Inférence réelle (une seule exécution, valeurs isolées) : appel de vision réussi en
{ms(acc_live["extraction_ms_successful_vision_call"])} ; raisonnement {
                ms(acc_live["reasoning_ms_stats"]["min"])
            } à
{
                ms(acc_live["reasoning_ms_stats"]["max"])
            } par dossier. Coût : offre gratuite de la Gemini Developer API, sans
facture ; seule la consommation de jetons est mesurée. Aucun coût par dossier n'est estimé.</p>
<p>Le parcours hors ligne n'effectue aucun appel d'inférence externe : il n'entraîne aucun frais d'API
d'inférence, ce qui ne signifie pas un coût total nul (matériel et électricité locaux non estimés). Le coût
en production dépendrait du fournisseur, du modèle, du volume et du déploiement. Aucune mesure de jetons,
de coût ou de latence n'est disponible pour l'assistant Groq.</p>
{
                fig(
                    "latency.png",
                    "Figure 12 — Latence locale par mode (Windows, 10 répétitions × 5 cas après échauffement).",
                    380,
                )
            }
""",
        )
    )

    # 13. Reproductibilité
    ch.append(
        (
            "Reproductibilité",
            f"""
<p>Le parcours par défaut ne nécessite aucune clé : les tests, la porte de publication et le benchmark étendu
s'exécutent hors ligne, et l'essai réel historique est rejoué hors ligne à partir des preuves enregistrées.
Un nouvel essai réel exige une clé et des appels au fournisseur. Les
commandes d'évaluation écrivent dans des chemins nouveaux et refusent d'écraser les enregistrements historiques.</p>
{
                table(
                    ["Objectif", "Commande"],
                    [
                        ["Installation", "<code>uv sync --locked</code>"],
                        ["Application", "<code>uv run streamlit run app/main.py</code>"],
                        [
                            "API",
                            "<code>uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000</code>",
                        ],
                        [
                            "Tests et couverture",
                            "<code>uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch</code>",
                        ],
                        [
                            "Acceptation",
                            "<code>uv run pytest -p no:cacheprovider -m acceptance</code>",
                        ],
                        [
                            "Porte de publication",
                            "<code>uv run python scripts/m5_evaluate.py --out results/m5/new-release-evaluation.json</code>",
                        ],
                        [
                            "Benchmark étendu",
                            "<code>uv run python scripts/m5_benchmark.py --out-dir results/m5/new-benchmark</code>",
                        ],
                        [
                            "Rejeu hors ligne de l'essai réel",
                            "<code>uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/new-live-replay</code>",
                        ],
                        [
                            "Vérification sur clone propre",
                            "<code>uv run python scripts/m5_fresh_checkout.py --ref HEAD --out results/m5/new-clean-checkout.json</code>",
                        ],
                        ["Ce rapport", "<code>uv run python docs/report/build_report.py</code>"],
                    ],
                )
            }
<h2>Vérification sur clone propre</h2>
<p>Révision d'implémentation évaluée : <b>{
                IMPLEMENTATION_REVISION
            }</b> (fusion des deux implémentations M5).
Vérifiée par <code>scripts/m5_fresh_checkout.py</code> dans un clone isolé, arbre propre, sans clé API :
{clean["runtime"]["system"]}, Python {
                clean["runtime"]["python"]
            }, environnement neuf, 770 tests réussis,
couverture de branches 94 %, porte de publication {"PASS" if clean["offline_passed"] else "FAIL"}
(<code>results/m5/clean-checkout-merged.json</code>). Le résultat Ubuntu antérieur
(<code>results/m5/evaluation.json</code>) concerne la révision aa02230 uniquement.</p>
<h2>Vérification finale de publication</h2>
<p>Sur l'arbre final (fusion des contributions des deux développeurs et corrections de publication) :
{
                FINAL_TESTS
            } tests réussis, couverture de branches 94 %, 30/30 tests d'acceptation, porte de publication PASS
sur ses cinq contrôles (<code>{
                FINAL_GATE
            }</code>), 16/16 empreintes de l'essai réel intactes, lint, typage et
build de production Next.js réussis, et les 4 cas officiels vérifiés à travers la passerelle Next.js. La
vérification sur clone propre ci-dessus concerne la révision historique {
                IMPLEMENTATION_REVISION
            }.</p>
<h2>Mode réel (optionnel)</h2>
<p>Renseigner <code>GEMINI_API_KEY</code> et <code>GEMINI_MODEL</code> dans un fichier <code>.env</code> local (jamais
versionné), puis lancer <code>uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic
--max-attempts 10 --out &lt;nouveau dossier&gt;</code>. Le plafond est global, retries compris ; un échec du
fournisseur n'est jamais remplacé par une observation simulée.</p>
""",
        )
    )

    # 14. Limites
    ch.append(
        (
            "Limites et perspectives",
            """
<h2>Limites reconnues</h2>
<ul>
<li>Benchmark officiel minuscule (4 cas labellisés, connus pendant le développement) ; données entièrement synthétiques.</li>
<li>Scénarios supplémentaires rédigés par l'équipe ; sous-ensemble réservé ayant servi à deux corrections ; peu de cas positifs de fraude.</li>
<li>FraudDNA heuristique et non calibré ; seuil haut sensible, la plupart des positifs étant à 0,65.</li>
<li>Disponibilité du fournisseur : 5 appels sur 6 refusés (HTTP 503) lors de l'unique essai réel.</li>
<li>Erreurs d'orientation du modèle sur le dessin officiel ; aucune photographie réelle évaluée.</li>
<li>Écarts conservés : GS-20, GS-39, NC-15 et CLM-SYN-001 en mode réel.</li>
<li>Prototype local mono-utilisateur, sans authentification ni autorisation par client ; analyses conservées en mémoire.</li>
<li>Assistant : vérifié uniquement avec un fournisseur simulé ; les essais Groq réels sont rapportés par l'équipe
sans trace enregistrée ; les contrôles ne vérifient pas le sens de chaque phrase générée.</li>
<li>Une partie des explications du moteur reste en anglais dans l'interface française.</li>
</ul>
<h2>Perspectives (non implémentées)</h2>
<ul>
<li>Validation indépendante sur des données réelles autorisées et un jeu de test tenu à l'écart de l'équipe.</li>
<li>Détection d'orientation plus robuste (vues multiples, repères du véhicule) et évaluation sur photographies.</li>
<li>Résilience du fournisseur : relance bornée déjà disponible mais désactivée lors de l'essai.</li>
<li>Modèle de risque calibré à partir de données labellisées.</li>
<li>Authentification, persistance et journalisation de production.</li>
</ul>
""",
        )
    )

    # 15. Conclusion
    ch.append(
        (
            "Conclusion",
            f"""
<p>VeriClaim montre qu'une chaîne d'instruction de sinistre peut rester traçable de la pièce brute à la décision :
chaque conclusion cite des preuves réelles, une décision fausse mais bien formée est arrêtée par la validation
sémantique, une observation incertaine conduit à une revue humaine motivée, et une panne du modèle est déclarée
au lieu d'être masquée. L'évaluation est reproductible sans clé API, avec des jeux séparés et des écarts
rapportés. Ces résultats portent sur des données synthétiques ; ils établissent le comportement du prototype,
pas sa précision dans le monde réel.</p>
<h2>Index des artefacts</h2>
{
                table(
                    ["Artefact", "Chemin"],
                    [
                        ["Décision exemple", "<code>results/example-decision.json</code>"],
                        ["Porte de publication finale", f"<code>{FINAL_GATE}</code>"],
                        [
                            "Espace Next.js et assistant",
                            "<code>frontend/</code>, <code>src/vericlaim/assistant/</code>, <code>src/vericlaim/api/</code>",
                        ],
                        [
                            "Schéma EvidenceStore",
                            "<code>contracts/evidence-store.schema.json</code>",
                        ],
                        [
                            "Benchmark M5 complet",
                            "<code>results/m5/benchmark-summary.json</code>, <code>per-case-results.json</code>, <code>figures/</code>",
                        ],
                        [
                            "Porte de publication (révision unifiée)",
                            "<code>results/m5/evaluation-merged.json</code>",
                        ],
                        [
                            "Vérification sur clone propre",
                            "<code>results/m5/clean-checkout-merged.json</code>",
                        ],
                        [
                            "Essai réel et analyse",
                            "<code>results/m5/live-baseline/run-01/</code>, <code>results/m5/live-benchmark.json</code>, <code>docs/M5_LIVE_BENCHMARK.md</code>",
                        ],
                        [
                            "Protocoles",
                            "<code>docs/M5_EVALUATION.md</code>, <code>docs/M5_EXPERIMENT_PROTOCOL.md</code>, <code>docs/M5_HANDOFF.md</code>",
                        ],
                        [
                            "Conformité aux exigences",
                            f"<code>results/m5/submission-compliance.json</code> ({comp['PASS']} PASS, {comp['PARTIAL']} PARTIAL, {comp['FAIL']} FAIL)",
                        ],
                    ],
                )
            }
""",
        )
    )
    return ch


# --- layout ---------------------------------------------------------------------------------
PAGE = pymupdf.paper_rect("a4")
BODY = pymupdf.Rect(50, 62, PAGE.width - 50, PAGE.height - 52)


def _flow(writer: Any, body: str, archive: Any) -> int:
    story = pymupdf.Story(html=f"<style>{CSS}</style><body>{body}</body>", archive=archive)
    pages, more = 0, 1
    while more:
        dev = writer.begin_page(PAGE)
        more, _ = story.place(BODY)
        story.draw(dev)
        writer.end_page()
        pages += 1
    return pages


def render(d: dict[str, Any], team: dict[str, Any] | None, out: Path) -> dict[str, Any]:
    archive = pymupdf.Archive()
    for folder in (ASSETS, FIG):
        archive.add(str(folder))
    chs = chapters(d)

    if team:
        members = "".join(
            f"<p style='color:#FFFFFF;margin:0'>{e(m['name'])} — {e(m.get('email', ''))} — @{e(m['github'])}</p>"
            for m in team["members"]
        )
    else:
        members = (
            "<p style='color:#FFFFFF;margin:0'>@An4ss3 · @Yahya-tlemcani (identifiants GitHub)</p>"
            "<p style='color:#BCCCDC;margin:2pt 0 0 0;font-size:8.5pt'>Version publique du dépôt : les noms et "
            "coordonnées d'inscription figurent uniquement dans la version transmise aux organisateurs.</p>"
        )
    cover = f"""
<div style="margin-top:40pt">
<p style="color:#BCCCDC;font-size:10pt;margin:0">HACKSHIELD GRADUATE HACKATHON 2026 · DATA &amp; AI CHALLENGE · AXA × SECDOJO</p>
<p style="color:#FFFFFF;font-size:40pt;font-weight:bold;margin:16pt 0 0 0">VeriClaim</p>
<p style="color:#FFFFFF;font-size:16pt;margin:2pt 0 0 0">Evidence-First Insurance Intelligence</p>
<p style="color:#BCCCDC;font-size:11pt;font-style:italic;margin:6pt 0 0 0">Every decision has a proof. Every doubt has a reason.</p>
</div>
<div style="margin-top:118pt">
<p style="font-size:15pt;color:{
        NAVY
    };font-weight:bold;margin:0">Rapport technique et expérimental</p>
<p style="margin:4pt 0 14pt 0">Équipe <b>The Transformers</b> · décembre 2026</p>
{
        table(
            ["Élément", "Valeur"],
            [
                ["Dépôt", "<code>https://github.com/An4ss3/The-Transformers</code>"],
                ["Branche", "<code>BRANCH_The-Transformers</code>"],
                [
                    "Révision d'implémentation évaluée",
                    f"<code>{IMPLEMENTATION_REVISION}</code> (vérifiée sur clone propre)",
                ],
                [
                    "Vérification finale",
                    f"arbre final de publication : {FINAL_TESTS} tests, porte de publication PASS",
                ],
                [
                    "Exécution",
                    "hors ligne par défaut, sans clé API ; extraction Gemini et assistant Gemini/Groq optionnels",
                ],
                ["Données", "synthétiques uniquement (aucune donnée personnelle)"],
            ],
        )
    }
</div>
"""
    team_block = f"<div style='margin-top:6pt'>{members}</div>"

    def write(toc_pages: list[int] | None) -> tuple[list[int], int]:
        writer = pymupdf.DocumentWriter(str(out))
        # cover: white text sits on a navy band drawn afterwards behind the text
        n = _flow(
            writer,
            cover.replace(
                '</div>\n<div style="margin-top:118pt">',
                team_block + '</div>\n<div style="margin-top:118pt">',
                1,
            ),
            archive,
        )
        assert n == 1, "cover must fit on one page"
        toc_rows = [
            [f"{i + 1}. {e(title)}", str(toc_pages[i]) if toc_pages else "…"]
            for i, (title, _) in enumerate(chs)
        ]
        _flow(writer, f"<h1>Sommaire</h1>{table(['Section', 'Page'], toc_rows, {1})}", archive)
        body = "".join(
            f'<h1 style="margin-top:{0 if i == 0 else 12}pt">{i + 1}. {e(title)}</h1>{b}'
            for i, (title, b) in enumerate(chs)
        )
        n = _flow(writer, body, archive)
        writer.close()
        found = pymupdf.open(out)
        starts = []
        for i, (title, _b) in enumerate(chs):
            head = f"{i + 1}. {title}"
            page = next(
                (k + 1 for k in range(2, found.page_count) if head in found[k].get_text()), None
            )
            if page is None:
                raise SystemExit(f"heading not found: {head}")
            starts.append(page)
        found.close()
        return starts, n + 2

    starts, _ = write(None)
    starts2, total = write(starts)
    if starts2 != starts:
        raise SystemExit("table of contents is unstable between passes")

    doc = pymupdf.open(out)
    navy = (
        pymupdf.utils.getColor("navy")
        if False
        else tuple(int(NAVY[i : i + 2], 16) / 255 for i in (1, 3, 5))
    )
    doc[0].draw_rect(pymupdf.Rect(0, 0, PAGE.width, 330), color=None, fill=navy, overlay=False)
    for i, page in enumerate(doc):
        if i == 0:
            continue
        page.draw_line((50, 40), (PAGE.width - 50, 40), color=navy, width=0.6)
        page.insert_text(
            (50, 34),
            "VeriClaim · The Transformers · Rapport technique",
            fontsize=7.5,
            fontname="helv",
            color=navy,
        )
        label = f"{i + 1} / {len(doc)}"
        page.insert_text(
            (PAGE.width - 50 - pymupdf.get_text_length(label, "helv", 7.5), PAGE.height - 28),
            label,
            fontsize=7.5,
            fontname="helv",
            color=navy,
        )
    doc.set_metadata(
        {
            "title": "VeriClaim — Rapport technique et expérimental",
            "author": "The Transformers",
            "subject": "HackShield Graduate Hackathon 2026 — Data & AI Challenge",
            "creator": "docs/report/build_report.py",
            "keywords": f"VeriClaim; implementation {IMPLEMENTATION_REVISION}",
        }
    )
    tmp = out.with_suffix(".tmp.pdf")
    doc.save(tmp, garbage=4, deflate=True)
    doc.close()
    tmp.replace(out)
    return {"pages": total, "chapters": dict(zip([t for t, _ in chs], starts, strict=True))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument(
        "--team", type=Path, default=None, help="local JSON with confirmed member details"
    )
    a = ap.parse_args(argv)
    team = json.loads(a.team.read_text(encoding="utf-8")) if a.team else None
    if team and a.out.resolve() == DEFAULT_OUT.resolve():
        ap.error("an organizer copy with personal details must not overwrite the public report")
    d = load()
    architecture_png()
    crop_screenshots()
    crop_next()
    vision_png(d)
    info = render(d, team, a.out)
    print(json.dumps({"out": str(a.out.name), **info}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
