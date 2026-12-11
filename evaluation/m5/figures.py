"""Report-ready figures without new dependencies: hand-written SVG, rasterized by PyMuPDF.

Every figure is written as ``<name>.svg`` (vector, for the report) and ``<name>.png``.
Values are read from the M5 artifacts passed in; nothing is hardcoded here.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

import pymupdf

NAVY, BLUE, GREEN, AMBER, RED, GRAY, LIGHT = (
    "#102A43",
    "#2563EB",
    "#059669",
    "#D97706",
    "#DC2626",
    "#64748B",
    "#F5F7FA",
)
PALETTE = (BLUE, GREEN, AMBER, RED, GRAY, NAVY)
FONT = "font-family='Helvetica, Arial, sans-serif'"


def _t(
    x: float,
    y: float,
    s: str,
    size: int = 13,
    anchor: str = "start",
    color: str = NAVY,
    weight: str = "normal",
) -> str:
    return (
        f"<text x='{x:.1f}' y='{y:.1f}' {FONT} font-size='{size}' fill='{color}' "
        f"text-anchor='{anchor}' font-weight='{weight}'>{escape(str(s))}</text>"
    )


def _frame(w: int, h: int, title: str, subtitle: str, body: list[str]) -> str:
    head = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' viewBox='0 0 {w} {h}'>",
        f"<rect width='{w}' height='{h}' fill='white'/>",
        _t(24, 32, title, 18, weight="bold"),
        _t(24, 54, subtitle, 12, color=GRAY),
    ]
    return "\n".join([*head, *body, "</svg>"])


def save(svg: str, out: Path, name: str) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.svg").write_text(svg, encoding="utf-8")
    doc = pymupdf.open(stream=svg.encode("utf-8"), filetype="svg")
    pix = doc[0].get_pixmap(dpi=144)
    pix.save(out / f"{name}.png")
    doc.close()
    return [f"{name}.svg", f"{name}.png"]


def heatmap(
    matrix: dict[str, dict[str, int]], rows: list[str], cols: list[str], title: str, subtitle: str
) -> str:
    cell, left, top = 92, 170, 110
    w, h = left + cell * len(cols) + 40, top + cell * len(rows) + 70
    peak = max([1, *(matrix.get(r, {}).get(c, 0) for r in rows for c in cols)])
    body = [_t(left + cell * len(cols) / 2, top - 30, "predicted", 12, "middle", GRAY)]
    for j, c in enumerate(cols):
        body.append(_t(left + cell * j + cell / 2, top - 10, c, 11, "middle"))
    for i, r in enumerate(rows):
        body.append(_t(left - 10, top + cell * i + cell / 2 + 4, r, 11, "end"))
        for j, c in enumerate(cols):
            v = matrix.get(r, {}).get(c, 0)
            alpha = 0.08 + 0.82 * v / peak if v else 0.03
            color = GREEN if r == c else (RED if v else GRAY)
            body.append(
                f"<rect x='{left + cell * j}' y='{top + cell * i}' width='{cell - 4}' "
                f"height='{cell - 4}' rx='6' fill='{color}' fill-opacity='{alpha:.2f}'/>"
            )
            body.append(
                _t(
                    left + cell * j + cell / 2 - 2,
                    top + cell * i + cell / 2 + 6,
                    v,
                    18,
                    "middle",
                    "white" if v and alpha > 0.5 else NAVY,
                    "bold",
                )
            )
    body.append(_t(24, top + cell * len(rows) / 2, "expected", 12, "start", GRAY))
    return _frame(w, h, title, subtitle, body)


def bars(
    groups: list[str],
    series: dict[str, list[float | None]],
    title: str,
    subtitle: str,
    *,
    maximum: float | None = None,
    unit: str = "",
    fmt: str = "{:.2f}",
) -> str:
    left, top, plot_h, group_w = 70, 90, 300, max(120, 60 * len(series) + 40)
    w, h = left + group_w * len(groups) + 40, top + plot_h + 110
    values = [v for s in series.values() for v in s if v is not None]
    peak = maximum or (max(values) * 1.15 if values else 1) or 1
    body = [
        f"<line x1='{left}' y1='{top + plot_h}' x2='{w - 30}' y2='{top + plot_h}' stroke='{GRAY}'/>"
    ]
    for k in range(5):
        y = top + plot_h - plot_h * k / 4
        body.append(f"<line x1='{left}' y1='{y:.1f}' x2='{w - 30}' y2='{y:.1f}' stroke='#E2E8F0'/>")
        body.append(_t(left - 8, y + 4, fmt.format(peak * k / 4) + unit, 10, "end", GRAY))
    bar_w = (group_w - 40) / max(1, len(series))
    for gi, g in enumerate(groups):
        x0 = left + group_w * gi + 20
        for si, vals in enumerate(series.values()):
            v = vals[gi]
            x = x0 + bar_w * si
            if v is None:
                body.append(_t(x + bar_w / 2, top + plot_h - 6, "n/a", 10, "middle", GRAY))
                continue
            bh = plot_h * v / peak
            body.append(
                f"<rect x='{x:.1f}' y='{top + plot_h - bh:.1f}' width='{bar_w - 6:.1f}' "
                f"height='{bh:.1f}' rx='3' fill='{PALETTE[si % len(PALETTE)]}'/>"
            )
            body.append(
                _t(x + (bar_w - 6) / 2, top + plot_h - bh - 6, fmt.format(v) + unit, 10, "middle")
            )
        body.append(_t(x0 + (group_w - 40) / 2, top + plot_h + 20, g, 11, "middle"))
    for si, name in enumerate(series):
        x = left + 160 * si
        body.append(
            f"<rect x='{x}' y='{h - 40}' width='12' height='12' "
            f"fill='{PALETTE[si % len(PALETTE)]}'/>"
        )
        body.append(_t(x + 18, h - 30, name, 11))
    return _frame(w, h, title, subtitle, body)


def lines(
    xs: list[float],
    series: dict[str, list[float | None]],
    title: str,
    subtitle: str,
    *,
    marker_x: float | None = None,
    y_label: str = "",
) -> str:
    left, top, pw, ph = 70, 90, 620, 300
    w, h = left + pw + 60, top + ph + 100
    lo, hi = min(xs), max(xs)

    def px(x: float) -> float:
        return left + (x - lo) / ((hi - lo) or 1) * pw

    def py(y: float) -> float:
        return top + ph - y * ph

    body = []
    for k in range(5):
        y = py(k / 4)
        body.append(
            f"<line x1='{left}' y1='{y:.1f}' x2='{left + pw}' y2='{y:.1f}' stroke='#E2E8F0'/>"
        )
        body.append(_t(left - 8, y + 4, f"{k / 4:.2f}", 10, "end", GRAY))
    for x in xs:
        body.append(_t(px(x), top + ph + 18, f"{x:.2f}", 10, "middle", GRAY))
    if marker_x is not None:
        body.append(
            f"<line x1='{px(marker_x):.1f}' y1='{top}' x2='{px(marker_x):.1f}' y2='{top + ph}' "
            f"stroke='{RED}' stroke-dasharray='6 4'/>"
        )
        body.append(_t(px(marker_x) + 4, top + 12, "current", 10, color=RED))
    for si, (name, ys) in enumerate(series.items()):
        pts = [(px(x), py(y)) for x, y in zip(xs, ys, strict=True) if y is not None]
        color = PALETTE[si % len(PALETTE)]
        body.append(
            "<polyline fill='none' stroke='{}' stroke-width='2.5' points='{}'/>".format(
                color, " ".join(f"{a:.1f},{b:.1f}" for a, b in pts)
            )
        )
        body += [f"<circle cx='{a:.1f}' cy='{b:.1f}' r='4' fill='{color}'/>" for a, b in pts]
        body.append(
            f"<rect x='{left + 190 * si}' y='{h - 40}' width='12' height='12' fill='{color}'/>"
        )
        body.append(_t(left + 190 * si + 18, h - 30, name, 11))
    body.append(_t(left + pw / 2, top + ph + 40, y_label, 11, "middle", GRAY))
    return _frame(w, h, title, subtitle, body)
