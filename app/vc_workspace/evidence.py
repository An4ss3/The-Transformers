"""Evidence Explorer, visual grounding and EvidenceGraph (real evidence and relations only)."""

from __future__ import annotations

import html
import io
from typing import Any

import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from PIL import Image

from vc_workspace import style
from vericlaim.pipeline import views
from vericlaim.pipeline.models import AnalysisRun, ImagePreview

PROVENANCE = ("actual", "simulated", "hypothetical")


def _provenance(row: dict[str, Any]) -> str:
    if row["hypothetical"]:
        return "hypothetical"
    return "simulated" if row["simulated"] else "actual"


def render_explorer(run: AnalysisRun) -> None:
    rows = views.evidence_rows(run)
    if not rows:
        st.info("No evidence was extracted for this run.")
        return
    st.caption(
        f"{len(rows)} evidence item(s) in the validated EvidenceStore snapshot, including "
        "contract clauses. Values, provenance and findings are shown as recorded by M2/M3."
    )
    f = st.columns(4)
    sources = f[0].multiselect(
        "Source type", sorted({r["source_type"] for r in rows}), key="ev_src"
    )
    attachments = f[1].multiselect(
        "Attachment", sorted({r["attachment_id"] for r in rows if r["attachment_id"]}), key="ev_att"
    )
    fields = f[2].multiselect(
        "Semantic field", sorted({r["field"] for r in rows if r["field"]}), key="ev_field"
    )
    qualities = f[3].multiselect(
        "Quality", sorted({r["quality"] for r in rows if r["quality"]}), key="ev_q"
    )
    g = st.columns(4)
    observations = g[0].multiselect(
        "Observation status",
        sorted({r["observation_status"] for r in rows if r["observation_status"]}),
        key="ev_obs",
    )
    provenance = g[1].multiselect("Provenance", PROVENANCE, key="ev_prov")
    roles = g[2].multiselect(
        "Role in findings", ["supporting", "contradictory", "neutral"], key="ev_role"
    )
    cited_only = g[3].toggle("Cited by the decision only", key="ev_cited")

    def keep(r: dict[str, Any]) -> bool:
        return (
            (not sources or r["source_type"] in sources)
            and (not attachments or r["attachment_id"] in attachments)
            and (not fields or r["field"] in fields)
            and (not qualities or r["quality"] in qualities)
            and (not observations or r["observation_status"] in observations)
            and (not provenance or _provenance(r) in provenance)
            and (not roles or r["role"] in roles)
            and (not cited_only or r["cited_by_decision"])
        )

    shown = [r for r in rows if keep(r)]
    table = [
        {
            "evidence_id": r["evidence_id"],
            "source": r["source_type"],
            "field": style.text(r["field"] or r["clause_id"]),
            "value": style.text(r["value"]),
            "confidence": r["confidence"],
            "basis": style.text(r["confidence_basis"]),
            "method": style.text(r["extraction_method"]),
            "provenance": _provenance(r),
            "role": r["role"],
            "cited": r["cited_by_decision"],
        }
        for r in shown
    ]
    st.dataframe(table, hide_index=True, width="stretch")
    ids = [r["evidence_id"] for r in shown]
    if not ids:
        st.info("No evidence matches the filters.")
    else:
        choice = st.selectbox("Inspect evidence", ids, key="ev_inspect")
        row = next(r for r in shown if r["evidence_id"] == choice)
        _detail(row)
    _grounding(run, rows)


def _detail(row: dict[str, Any]) -> None:
    st.markdown(
        f"**{style.md(row['evidence_id'])}** ({row['source_type']}, {style.md(_provenance(row))})"
    )
    st.text(row["claim"])
    cols = st.columns(3)
    cols[0].markdown(f"**Value**: {style.md(row['value'])}")
    cols[1].markdown(
        f"**Confidence**: {row['confidence']:.2f} ({style.md(row['confidence_basis'])})"
    )
    cols[2].markdown(f"**Source**: {style.md(row['source_ref'] or 'n/a')}")
    if row["findings"]:
        st.markdown(
            "**Findings citing it**: "
            + ", ".join(
                f"{f['rule_id']} ({f['outcome']}, {f['materiality']})" for f in row["findings"]
            )
        )
    if row["relations"]:
        st.markdown("**Graph relations**: " + ", ".join(row["relations"]))
    with st.expander("Provenance (raw)"):
        st.json(row["provenance"] or {})


def _grounding(run: AnalysisRun, rows: list[dict[str, Any]]) -> None:
    if not run.images:
        return
    st.markdown("#### Visual grounding")
    st.caption(
        "Left: the label-free rasterized image used as model input (SVG text removed). Boxes "
        "are the coordinates returned with each observation, normalized to that image; they "
        "are model-estimated (or SIMULATED in simulation mode) and are drawn only when present. "
        "Right: the original drawing with its labels, for human reference only (never sent "
        "to the model)."
    )
    for preview in run.images:
        obs = [
            r
            for r in rows
            if r["attachment_id"] == preview.attachment_id and r["field"] == "damage_observation"
        ]
        st.markdown(
            f"**{style.md(preview.attachment_id)}** - {style.md(preview.file_name)} "
            f"({preview.width}x{preview.height})"
        )
        cols = st.columns(2)
        with cols[0]:
            st.plotly_chart(
                _overlay(preview, obs), width="stretch", key=f"ground_{preview.attachment_id}"
            )
            if not obs:
                st.caption("No model observation for this image in this run (no box drawn).")
        with cols[1]:
            if preview.original_png:
                st.image(preview.original_png, caption="Original with labels (reference only)")
            else:
                st.caption("Original identical to the model input.")
        for r in obs:
            box = r["bbox"]
            where = (
                f"box x {box['x_min']:.3f}-{box['x_max']:.3f}, "
                f"y {box['y_min']:.3f}-{box['y_max']:.3f}"
                if box
                else "no box returned"
            )
            st.caption(
                style.md(f"{r['evidence_id']}: {r['observation_status']} - {where}")
                + f" ({style.md(_provenance(r))})"
            )


def _overlay(preview: ImagePreview, obs: list[dict[str, Any]]) -> go.Figure:
    image = np.asarray(Image.open(io.BytesIO(preview.inference_png)).convert("RGB"))
    fig = px.imshow(image)
    h, w = image.shape[0], image.shape[1]
    for r in obs:
        box, size = r["bbox"], r["model_input_size"]
        if not box or box.get("coordinate_system") != "normalized_xyxy_model_input":
            continue
        if size and (int(size[0]), int(size[1])) != (w, h):
            continue  # coordinate space differs from this rendering: no misleading overlay
        color = style.FRAUD if r["observation_status"] == "damage_visible" else style.HUMAN
        fig.add_shape(
            type="rect",
            x0=box["x_min"] * w,
            x1=box["x_max"] * w,
            y0=box["y_min"] * h,
            y1=box["y_max"] * h,
            line={"color": color, "width": 3},
        )
        fig.add_annotation(
            x=box["x_min"] * w,
            y=box["y_min"] * h,
            # Plotly annotations accept a small HTML subset, not Markdown: escape HTML.
            text=html.escape(f"{r['value']} ({_provenance(r)})"),
            showarrow=False,
            yshift=10,
            font={"color": color},
            xanchor="left",
        )
    fig.update_layout(margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=320)
    fig.update_xaxes(showticklabels=False)
    fig.update_yaxes(showticklabels=False)
    return fig


def render_graph(run: AnalysisRun) -> None:
    g = views.graph_view(run)
    if not g["edges"]:
        st.info("The EvidenceGraph has no relations for this run.")
        return
    types = sorted({e["type"] for e in g["edges"]})
    cols = st.columns([3, 2])
    selected = cols[0].multiselect("Relation types", types, default=types, key="graph_types")
    material_only = cols[1].toggle("Material contradictions only", key="graph_material")
    edges = [
        e
        for e in g["edges"]
        if e["type"] in selected
        and (not material_only or (e["type"] == "CONTRADICTS" and e["severity"] == "high"))
    ]
    used = {i for e in edges for i in (e["source"], e["target"])}
    nodes = {n["id"]: n for n in g["nodes"] if n["id"] in used}
    fig = go.Figure()
    for kind in types:
        color, dash = style.RELATION_STYLE.get(kind, (style.GRAY, "solid"))
        xs: list[float | None] = []
        ys: list[float | None] = []
        for e in edges:
            if e["type"] != kind:
                continue
            a, b = nodes[e["source"]], nodes[e["target"]]
            xs += [a["x"], b["x"], None]
            ys += [a["y"], b["y"], None]
        if xs:
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=ys,
                    mode="lines",
                    name=kind,
                    line={"color": color, "dash": dash, "width": 2},
                )
            )
    fig.add_trace(
        go.Scatter(
            x=[n["x"] for n in nodes.values()],
            y=[n["y"] for n in nodes.values()],
            mode="markers+text",
            text=list(nodes),
            textposition="middle right",
            hovertext=[n["label"] for n in nodes.values()],
            hoverinfo="text",
            marker={"size": 12, "color": style.NAVY},
            name="evidence",
            showlegend=False,
        )
    )
    per_column: dict[float, int] = {}
    for n in nodes.values():
        per_column[n["x"]] = per_column.get(n["x"], 0) + 1
    fig.update_layout(
        height=max(380, 40 * max(per_column.values(), default=1)),
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        xaxis={
            "visible": False,
            "range": [-0.3, max([n["x"] for n in nodes.values()], default=0) + 1.4],
        },
        yaxis={"visible": False},
        plot_bgcolor="#FFFFFF",
        legend={"orientation": "h"},
    )
    st.caption(
        "Columns: form, document, image and contract evidence. Every node is a real evidence ID "
        "and every edge a recorded relation (green supports, red contradicts, blue dashed "
        "governed by a clause, grey dotted derived from)."
    )
    st.plotly_chart(fig, width="stretch", key="evidence_graph")
    st.dataframe(
        [
            {
                "type": e["type"],
                "source": e["source"],
                "target": e["target"],
                "rule": style.text(e["rule_id"]),
                "severity": style.text(e["severity"]),
                "explanation": style.text(e["explanation"]),
            }
            for e in edges
        ],
        hide_index=True,
        width="stretch",
    )
