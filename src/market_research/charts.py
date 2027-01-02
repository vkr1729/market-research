"""Plotly figure builders. Figures are serialised to JSON and drawn client-side by plotly.js,
which recolours fonts/grids from the page's CSS tokens so they follow light/dark theme."""

from __future__ import annotations

import json
import math
import re

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

PLOTLYJS_VERSION = "4.1.1"
PLOTLYJS_URL = f"https://cdn.jsdelivr.net/npm/plotly.js-dist-min@{PLOTLYJS_VERSION}/plotly.min.js"
PLOTLYJS_SRI = "sha384-AFNp2MtSm5/oZbEs/J19F/Ah57MEiVsoed8nE3fq2Wnccdl1u/EkyJ9XKKU8rt7+"

# Refined institutional palette legible on both light (#ffffff) and dark (#12161f) surfaces.
BLUE, ORANGE, GREEN, RED, PURPLE, TEAL = "#3b82f6", "#d97706", "#10b981", "#ef4444", "#8b5cf6", "#0d9488"
SLATE = "#64748b"
PALETTE = [BLUE, ORANGE, GREEN, PURPLE, RED, TEAL]


def _base(fig: go.Figure, height: int = 300, **overrides) -> go.Figure:
    layout = dict(
        height=height,
        margin=dict(l=48, r=48, t=26, b=72),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left",
                    bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
        hovermode="x unified",
        hoverlabel=dict(namelength=-1),
        font=dict(family="system-ui, -apple-system, Segoe UI, Roboto, sans-serif", size=12),
    )
    fig.update_layout(**(layout | overrides))
    return fig


def _window(weekly: pd.DataFrame, cols: list[str], weeks: int) -> pd.DataFrame:
    cols = [c for c in cols if c in weekly and weekly[c].notna().any()]
    return weekly[cols].dropna(how="all").tail(weeks)


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


_LINE_DASHES = ("solid", "dash", "dot", "dashdot", "longdash", "longdashdot")


def rebased(weekly: pd.DataFrame, cols: list[str], labels: dict[str, str], weeks: int = 53) -> go.Figure:
    df = _window(weekly, cols, weeks).ffill()
    fig = go.Figure()
    for i, col in enumerate(df):
        s = df[col].dropna()
        if s.empty or not s.iloc[0]:
            continue
        fig.add_scatter(x=s.index, y=s / s.iloc[0] * 100, name=labels.get(col, col),
                        line=dict(color=PALETTE[i % 6], width=2, dash=_LINE_DASHES[i % len(_LINE_DASHES)]))
    return _base(fig, height=340, margin=dict(l=48, r=24, t=24, b=88), yaxis=dict(title="Rebased = 100"))


def bar_1w(rows: list[dict], group: str) -> go.Figure:
    rows = sorted((r for r in rows if r["group"] == group and r["chg_1w"] is not None), key=lambda r: r["chg_1w"])
    xs = [float(r["chg_1w"]) for r in rows]
    lo = min(xs) * 1.32 if xs and min(xs) < 0 else 0.0
    hi = max(xs) * 1.24 if xs and max(xs) > 0 else 0.0
    span = max(hi - lo, 1.0)
    if xs and min(xs) < 0:
        lo = min(lo, min(xs) - 0.14 * span)
    if xs and max(xs) > 0:
        hi = max(hi, max(xs) + 0.14 * span)
    fig = go.Figure(go.Bar(
        x=xs,
        y=[r["label"] for r in rows],
        orientation="h",
        marker_color=[GREEN if v >= 0 else RED for v in xs],
        text=[f"{v:+.2f}%" for v in xs],
        textposition="outside",
        cliponaxis=False,
    ))
    return _base(fig, height=max(240, 29 * len(rows) + 52), margin=dict(l=170, r=60, t=12, b=32), hovermode=False,
                 xaxis=dict(title="1W Δ, %", zeroline=True, range=[lo, hi] if xs else None))


SETUP_COLORS = {
    "Breaking out": GREEN, "Coiled near highs": TEAL, "Basing, RS turning up": BLUE,
    "Coiled near lows": ORANGE, "Uptrend": PURPLE, "Breaking down": RED,
}


def _extract_trail_xy(trail) -> list[tuple[float, float, str]]:
    """Normalize rotation trail entries into [(rs_13w, rs_4w, label), ...] oldest -> newest."""
    out: list[tuple[float, float, str]] = []
    if not isinstance(trail, list):
        return out
    default_tags = ("t-4w", "t-2w", "now")
    for idx, pt in enumerate(trail):
        if isinstance(pt, dict):
            x, y = pt.get("rs_13w"), pt.get("rs_4w")
            lbl = str(pt.get("label") or pt.get("date") or (default_tags[idx] if idx < len(default_tags) else f"p{idx}"))
        elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
            x, y = pt[0], pt[1]
            lbl = str(pt[2]) if len(pt) >= 3 else (default_tags[idx] if idx < len(default_tags) else f"p{idx}")
        else:
            continue
        if _finite(x) and _finite(y):
            out.append((float(x), float(y), lbl))
    return out


def _scatter_label_positions(xs: list[float], ys: list[float]) -> list[str]:
    """Assign non-overlapping Plotly `textposition` values across clustered scatter points & corners."""
    n = len(xs)
    if n == 0:
        return []
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    xspan = (xmax - xmin) or 1.0
    yspan = (ymax - ymin) or 1.0
    nx = [(x - xmin) / xspan for x in xs]
    ny = [(y - ymin) / yspan for y in ys]
    candidates: list[tuple[str, float, float]] = [
        ("top center", 0.0, 0.08),
        ("bottom center", 0.0, -0.08),
        ("middle right", 0.11, 0.0),
        ("middle left", -0.11, 0.0),
        ("top right", 0.09, 0.07),
        ("top left", -0.09, 0.07),
        ("bottom right", 0.09, -0.07),
        ("bottom left", -0.09, -0.07),
    ]
    placed: list[tuple[float, float]] = []
    positions: list[str] = []
    for i in range(n):
        px, py = nx[i], ny[i]
        best_pos = "top center"
        best_score = -1e9
        for name, dx, dy in candidates:
            lx, ly = px + dx, py + dy
            # Penalize proximity to corner quadrant labels and plot edges.
            score = 0.0
            if lx < 0.02 or lx > 0.98:
                score -= 0.45
            if ly < 0.02 or ly > 0.98:
                score -= 0.45
            if (py > 0.78 and "top" in name) or (py < 0.22 and "bottom" in name):
                score -= 0.35
            if (px > 0.78 and "right" in name) or (px < 0.22 and "left" in name):
                score -= 0.25
            for j in range(n):
                if j == i:
                    continue
                d_pt = ((lx - nx[j]) ** 2 + (ly - ny[j]) ** 2) ** 0.5
                score += min(d_pt, 0.22) * 1.4
                if d_pt < 0.09:
                    score -= (0.09 - d_pt) * 8.0
            for ox, oy in placed:
                d_lb = ((lx - ox) ** 2 + (ly - oy) ** 2) ** 0.5
                score += min(d_lb, 0.25) * 2.2
                if d_lb < 0.14:
                    score -= (0.14 - d_lb) * 12.0
            if score > best_score:
                best_score = score
                best_pos = name
        cd = next(c for c in candidates if c[0] == best_pos)
        placed.append((px + cd[1], py + cd[2]))
        positions.append(best_pos)
    return positions


def _padded_range(vals: list[float], pad: float = 0.18) -> list[float] | None:
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    span = hi - lo
    if span <= 0:
        span = max(abs(hi) * 0.2, 1.0)
    return [lo - span * pad, hi + span * pad]


def rotation(rows: list[dict], keys: list[str], trails: dict | None = None) -> go.Figure:
    """Relative-rotation map: RS 13w vs RS 4w vs SPX with 4-week breadcrumb trails when available."""
    by_key = {r["key"]: r for r in rows}
    pts = [r for k in keys if (r := by_key.get(k)) and _finite(r.get("rs_13w")) and _finite(r.get("rs_4w"))]
    trails = trails if isinstance(trails, dict) else {}
    fig = go.Figure()
    annotations = []

    # Draw 4w breadcrumb trails behind the main markers (only when trail data is present).
    for r in pts:
        raw_trail = trails.get(r["key"]) or r.get("trail") or r.get("rs_trail")
        trail = _extract_trail_xy(raw_trail)
        if len(trail) < 2:
            continue
        color = SETUP_COLORS.get(r["setup"], "#9ca3af")
        xs = [t[0] for t in trail]
        ys = [t[1] for t in trail]
        n = len(trail)
        opacities = [round(0.24 + 0.50 * (i / max(1, n - 1)), 2) for i in range(n - 1)] + [0.95]
        sizes = [5 + i for i in range(n - 1)] + [9]
        fig.add_scatter(
            x=xs, y=ys, mode="lines+markers", showlegend=False, hoverinfo="skip",
            line=dict(color=color, width=1.4, dash="dot"),
            marker=dict(size=sizes, color=color, opacity=opacities),
            opacity=0.65,
        )
        # Arrowhead pointing from penultimate point into `now`
        ax, ay = xs[-2], ys[-2]
        ex, ey = xs[-1], ys[-1]
        if abs(ex - ax) > 0.05 or abs(ey - ay) > 0.05:
            annotations.append(dict(
                x=ex, y=ey, ax=ax, ay=ay, xref="x", yref="y", axref="x", ayref="y",
                showarrow=True, arrowhead=2, arrowsize=0.9, arrowwidth=1.4, arrowcolor=color,
                opacity=0.65, standoff=5,
            ))

    pos_list = _scatter_label_positions([float(r["rs_13w"]) for r in pts], [float(r["rs_4w"]) for r in pts])
    pos_by_key = {r["key"]: pos for r, pos in zip(pts, pos_list)}
    x_rng = _padded_range([float(r["rs_13w"]) for r in pts], pad=0.16)
    y_rng = _padded_range([float(r["rs_4w"]) for r in pts], pad=0.18)

    for setup in dict.fromkeys(r["setup"] for r in pts):
        grp = [r for r in pts if r["setup"] == setup]
        fig.add_scatter(
            x=[r["rs_13w"] for r in grp], y=[r["rs_4w"] for r in grp], mode="markers+text", name=setup,
            text=[r["symbol"] for r in grp], textposition=[pos_by_key[r["key"]] for r in grp], textfont=dict(size=10),
            marker=dict(size=10, color=SETUP_COLORS.get(setup, "#9ca3af"), line=dict(width=1, color="rgba(255,255,255,0.6)")),
            customdata=[
                [r["label"], r.get("range_pctile") if _finite(r.get("range_pctile")) else float("nan")]
                for r in grp
            ],
            hovertemplate="%{customdata[0]}<br>RS 13w vs SPX %{x:+.1f} pts<br>RS 4w vs SPX %{y:+.1f} pts"
                          "<br>Tightness pctile %{customdata[1]:.0f}<extra></extra>",
        )

    for x, y, txt, anchor in ((1, 1, "LEADING", ("right", "top")), (1, 0, "WEAKENING", ("right", "bottom")),
                              (0, 0, "LAGGING", ("left", "bottom")), (0, 1, "IMPROVING", ("left", "top"))):
        annotations.append(dict(
            xref="paper", yref="paper", x=x, y=y, text=txt, showarrow=False,
            xanchor=anchor[0], yanchor=anchor[1], font=dict(size=10), opacity=0.55,
        ))

    return _base(
        fig, height=490, hovermode="closest", annotations=annotations,
        legend=dict(orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
        margin=dict(l=48, r=20, t=22, b=112),
        xaxis=dict(title="RS 13w vs S&P 500, % pts", zeroline=True, range=x_rng),
        yaxis=dict(title="RS 4w vs S&P 500, % pts", zeroline=True, range=y_rng),
    )


def dual_axis(weekly: pd.DataFrame, left: str, right: str, labels: dict[str, str], weeks: int = 105,
              left_title: str = "", right_title: str = "", invert_right: bool = False) -> go.Figure:
    df = _window(weekly, [left, right], weeks)
    fig = go.Figure()
    if left in df:
        fig.add_scatter(x=df.index, y=df[left], name=labels.get(left, left), line=dict(color=ORANGE, width=2))
    if right in df:
        fig.add_scatter(x=df.index, y=df[right], name=labels.get(right, right) + (" (inv.)" if invert_right else ""),
                        yaxis="y2", line=dict(color=BLUE, width=2))
    return _base(
        fig,
        yaxis=dict(title=left_title),
        yaxis2=dict(title=right_title, overlaying="y", side="right", showgrid=False,
                    autorange="reversed" if invert_right else True),
    )


def single_line(weekly: pd.DataFrame, col: str, labels: dict[str, str], weeks: int = 105, title: str = "") -> go.Figure:
    df = _window(weekly, [col], weeks)
    fig = go.Figure()
    if col in df:
        fig.add_scatter(x=df.index, y=df[col], name=labels.get(col, col), line=dict(color=PURPLE, width=2))
    return _base(fig, showlegend=False, yaxis=dict(title=title))


def curve(snapshot_curve: dict) -> go.Figure:
    """US Treasury curve snapshots + grouped Δ1W / Δ1M tenor-change bp subplot."""
    styles = {"Now": (BLUE, 3, "solid"), "1W ago": (ORANGE, 2, "dot"), "1M ago": (GREEN, 2, "dash"), "1Y ago": (PURPLE, 1.8, "dashdot")}
    x = [lbl.replace("-year", "Y").replace("-month", "M") for lbl in snapshot_curve["labels"]]
    series = snapshot_curve.get("series") or {}
    now = series.get("Now")
    w1 = series.get("1W ago")
    m1 = series.get("1M ago")
    has_delta = bool(now and (w1 or m1))

    if not has_delta:
        fig = go.Figure()
        for name, values in series.items():
            color, width, dash = styles.get(name, (TEAL, 2, "solid"))
            fig.add_scatter(x=x, y=values, name=name, mode="lines+markers", line=dict(color=color, width=width, dash=dash))
        return _base(fig, hovermode="x", yaxis=dict(title="Yield, %"), xaxis=dict(type="category"))

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.10, row_heights=[0.64, 0.36])
    for name, values in series.items():
        color, width, dash = styles.get(name, (TEAL, 2, "solid"))
        fig.add_scatter(x=x, y=values, name=name, mode="lines+markers",
                        line=dict(color=color, width=width, dash=dash), marker=dict(size=5), row=1, col=1)

    if w1:
        n1 = min(len(x), len(now), len(w1))
        d1w = [(a - b) * 100.0 if _finite(a) and _finite(b) else None for a, b in zip(now[:n1], w1[:n1])]
        fig.add_bar(x=x[:n1], y=d1w, name="Δ1W (bp)", marker_color=ORANGE,
                    hovertemplate="%{x} Δ1W: %{y:+.0f} bp<extra></extra>", row=2, col=1)
    if m1:
        n2 = min(len(x), len(now), len(m1))
        d1m = [(a - b) * 100.0 if _finite(a) and _finite(b) else None for a, b in zip(now[:n2], m1[:n2])]
        fig.add_bar(x=x[:n2], y=d1m, name="Δ1M (bp)", marker_color=GREEN, opacity=0.82,
                    hovertemplate="%{x} Δ1M: %{y:+.0f} bp<extra></extra>", row=2, col=1)
    fig.add_hline(y=0, line=dict(color="#9ca3af", width=1, dash="dot"), row=2, col=1)
    fig.update_yaxes(title_text="Yield, %", row=1, col=1)
    fig.update_yaxes(title_text="Δ bp", zeroline=True, row=2, col=1)
    fig.update_xaxes(type="category", row=2, col=1)
    return _base(fig, height=410, barmode="group", hovermode="x unified",
                 margin=dict(l=48, r=24, t=28, b=92),
                 legend=dict(orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)))


def decomp_10y(decomp: dict) -> go.Figure:
    names = ["Nominal 10y", "Real yield (TIPS)", "Breakeven inflation"]
    vals = [decomp.get("nominal_bp"), decomp.get("real_bp"), decomp.get("breakeven_bp")]
    fig = go.Figure(go.Bar(
        x=names, y=vals, marker_color=[BLUE, PURPLE, ORANGE],
        text=[f"{v:+.0f} bp" if _finite(v) else "n/a" for v in vals],
        textposition="outside", cliponaxis=False,
    ))
    return _base(fig, height=250, hovermode=False, showlegend=False, yaxis=dict(title="1W Δ, bp", zeroline=True))


def credit(weekly: pd.DataFrame, labels: dict[str, str]) -> go.Figure:
    cols = [k for k in ("ig_oas", "bb_oas", "hy_oas", "ccc_oas") if k in weekly and weekly[k].notna().any()]
    if not cols:
        cols = ["ig_oas", "hy_oas"]
    df = _window(weekly, cols, 105) * 100
    fig = go.Figure()
    if "ig_oas" in df:
        fig.add_scatter(x=df.index, y=df["ig_oas"], name=labels.get("ig_oas", "IG OAS"), line=dict(color=BLUE, width=2))
    if "bb_oas" in df:
        fig.add_scatter(x=df.index, y=df["bb_oas"], name=labels.get("bb_oas", "BB OAS"),
                        yaxis="y2", line=dict(color=ORANGE, width=1.6, dash="dot"))
    if "hy_oas" in df:
        fig.add_scatter(x=df.index, y=df["hy_oas"], name=labels.get("hy_oas", "HY OAS"),
                        yaxis="y2", line=dict(color=RED, width=2))
    if "ccc_oas" in df:
        fig.add_scatter(x=df.index, y=df["ccc_oas"], name=labels.get("ccc_oas", "CCC OAS"),
                        yaxis="y2", line=dict(color="#9f1239", width=1.4, dash="dashdot"))
    return _base(fig, height=370,
                 margin=dict(l=48, r=48, t=46, b=32),
                 yaxis=dict(title="IG OAS, bp"),
                 yaxis2=dict(title="HY / BB / CCC OAS, bp", overlaying="y", side="right", showgrid=False))


def correlation(corr: dict, labels: dict[str, str]) -> go.Figure:
    names = [labels.get(k, k).split(" (")[0] for k in corr["keys"]]
    fig = go.Figure(go.Heatmap(
        z=corr["matrix"], x=names, y=names, zmin=-1, zmax=1,
        colorscale=[[0, "#60a5fa"], [0.5, "#f1f5f9"], [1, "#f87171"]],
        texttemplate="%{z:.2f}", textfont=dict(size=10, color="#0f172a"),
        hovertemplate="%{y} vs %{x}: %{z:.2f}<extra></extra>", colorbar=dict(thickness=10),
    ))
    return _base(fig, height=460, margin=dict(l=110, r=20, t=12, b=110), hovermode=False,
                 yaxis=dict(autorange="reversed"), xaxis=dict(tickangle=-45))


def fed_path(fp: dict) -> go.Figure:
    fig = go.Figure()
    styles = {"now": (BLUE, 3, "solid"), "1W ago": (ORANGE, 2, "dot"), "4W ago": (GREEN, 2, "dash")}
    for name, vals in fp["series"].items():
        color, width, dash = styles.get(name, (TEAL, 2, "solid"))
        fig.add_scatter(x=fp["labels"], y=vals, name="Now" if name == "now" else name, mode="lines+markers",
                        line=dict(color=color, width=width, dash=dash))
    if fp.get("effr") is not None:
        fig.add_hline(y=fp["effr"], line=dict(color="#9ca3af", dash="dot", width=1),
                      annotation_text=f"EFFR {fp['effr']:.2f}%", annotation_position="bottom right")
    return _base(fig, hovermode="x", yaxis=dict(title="Implied avg. FF, %"), xaxis=dict(type="category"))


def regime_history(hist: list[dict]) -> go.Figure:
    x = [h["week_end"] for h in hist]
    scores = [h["score"] for h in hist]
    fig = go.Figure()
    fig.add_bar(x=x, y=scores, name="Regime score",
                marker_color=[GREEN if s >= 3 else RED if s <= -3 else "#94a3b8" for s in scores], opacity=0.78)
    fig.add_scatter(x=x, y=[h.get("spx") for h in hist], name="S&P 500", yaxis="y2", line=dict(color=BLUE, width=2))
    return _base(fig, height=290, yaxis=dict(title="Score (−8…+8)", range=[-8.5, 8.5], zeroline=True),
                 yaxis2=dict(title="S&P 500", overlaying="y", side="right", showgrid=False), bargap=0.15)


def regime_heatmap(hist: list[dict], liq: dict | None = None, weeks: int = 12) -> go.Figure | None:
    """Cascade heatmap: 8 equity regime signals (+ liquidity score/signals when available) × trailing Fridays."""
    tail = [h for h in (hist or []) if isinstance(h, dict) and h.get("statuses")][-weeks:]
    if len(tail) < 2:
        return None
    dates = [h["week_end"][5:] for h in tail]
    full_dates = [h["week_end"] for h in tail]
    sig_names = list(tail[-1]["statuses"].keys())
    map_val = {"supportive": 1, "neutral": 0, "caution": -1}

    z_rows: list[list[float | None]] = []
    y_labels: list[str] = []
    text_rows: list[list[str]] = []

    for name in sig_names:
        row_z, row_t = [], []
        for h in tail:
            st = (h.get("statuses") or {}).get(name)
            row_z.append(map_val.get(st, None))
            row_t.append(st or "n/a")
        z_rows.append(row_z)
        text_rows.append(row_t)
        y_labels.append(name)

    # Append liquidity aggregate band if history_8w overlaps the trailing Fridays.
    if isinstance(liq, dict):
        lh = {h["week_end"]: h for h in (liq.get("history_8w") or []) if isinstance(h, dict) and h.get("week_end")}
        if any(fd in lh and lh[fd].get("score") is not None for fd in full_dates):
            liq_sigs = [s.get("name") for s in (liq.get("signals") or []) if isinstance(s, dict) and s.get("name")]
            has_per_sig = any(isinstance(lh.get(fd, {}).get("statuses"), dict) for fd in full_dates)
            if has_per_sig and liq_sigs:
                for name in liq_sigs:
                    row_z, row_t = [], []
                    for fd in full_dates:
                        st = (lh.get(fd, {}).get("statuses") or {}).get(name)
                        row_z.append(map_val.get(st, None))
                        row_t.append(f"Liq · {st}" if st else "n/a")
                    z_rows.append(row_z)
                    text_rows.append(row_t)
                    y_labels.append(f"[L] {name}")
            else:
                row_z, row_t = [], []
                for fd in full_dates:
                    sc = lh.get(fd, {}).get("score")
                    mx = lh.get(fd, {}).get("max") or 4
                    if sc is None:
                        row_z.append(None)
                        row_t.append("n/a")
                    else:
                        row_z.append(max(-1.0, min(1.0, sc / max(1.0, mx / 2.0))))
                        row_t.append(f"Liq {sc:+d}/{mx}")
                z_rows.append(row_z)
                text_rows.append(row_t)
                y_labels.append("[L] Liquidity score")

    fig = go.Figure(go.Heatmap(
        z=z_rows, x=dates, y=y_labels, zmin=-1, zmax=1, xgap=3, ygap=3,
        colorscale=[[0.0, "#dc2626"], [0.5, "#94a3b8"], [1.0, "#059669"]],
        showscale=False,
        text=text_rows,
        customdata=[[fd for fd in full_dates] for _ in y_labels],
        hovertemplate="%{y}<br>Week ending %{customdata}: <b>%{text}</b><extra></extra>",
    ))
    height = max(230, 26 * len(y_labels) + 56)
    return _base(fig, height=height, margin=dict(l=142, r=16, t=18, b=32), hovermode="closest",
                 yaxis=dict(autorange="reversed", tickfont=dict(size=11)),
                 xaxis=dict(type="category", tickfont=dict(size=10)))


def z_dist(z_data: dict | None, rows: list[dict] | None = None, limit: int = 20) -> go.Figure | None:
    """Universe 1W z-score diverging bar chart showing symmetric top upside & downside moves with ±2σ lines."""
    per_side = max(1, limit // 2)
    items: list[dict] = []
    meta_txt = ""
    if isinstance(z_data, dict):
        raw_items = z_data.get("items") or z_data.get("top_bottom") or []
        if not raw_items and (z_data.get("top") or z_data.get("bottom")):
            raw_items = list(z_data.get("bottom") or []) + list(z_data.get("top") or [])
        items = [r for r in raw_items if isinstance(r, dict) and _finite(r.get("z_1w"))]
        med, iqr = z_data.get("median"), z_data.get("iqr")
        np2, nn2 = z_data.get("n_pos2"), z_data.get("n_neg2")
        parts = []
        if _finite(med):
            parts.append(f"med {med:+.2f}σ")
        if _finite(iqr):
            parts.append(f"IQR {iqr:.2f}σ")
        if np2 is not None and nn2 is not None:
            parts.append(f"≥+2σ: {np2} · ≤−2σ: {nn2}")
        meta_txt = "  |  ".join(parts)
    if not items and rows:
        excl = {"sectors", "industries", "regime_inputs", "breadth"}
        items = [r for r in rows if r.get("group") not in excl and _finite(r.get("z_1w"))]
        vals = sorted(float(r["z_1w"]) for r in rows if _finite(r.get("z_1w")) and r.get("group") not in ("regime_inputs",))
        if vals:
            n = len(vals)
            med = vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])
            q1 = vals[n // 4]
            q3 = vals[(3 * n) // 4]
            np2 = sum(1 for v in vals if v >= 2.0)
            nn2 = sum(1 for v in vals if v <= -2.0)
            meta_txt = f"med {med:+.2f}σ  |  IQR {q3 - q1:.2f}σ  |  ≥+2σ: {np2} · ≤−2σ: {nn2}"
    if not items:
        return None
    # Deduplicate by key and keep symmetric upside/downside extremes so skewed weeks still show both tails.
    dedup = {}
    for r in items:
        dedup[r.get("key") or r.get("label")] = r
    pos = sorted((r for r in dedup.values() if float(r["z_1w"]) >= 0), key=lambda r: -float(r["z_1w"]))[:per_side]
    neg = sorted((r for r in dedup.values() if float(r["z_1w"]) < 0), key=lambda r: float(r["z_1w"]))[:per_side]
    chosen = sorted(neg + pos, key=lambda r: float(r["z_1w"]))

    labels_y = [str(r.get("label", r.get("key", ""))).split(" (")[0] for r in chosen]
    zs = [float(r["z_1w"]) for r in chosen]
    colors = [
        "#059669" if z >= 2.0 else ("#34d399" if z >= 0 else ("#dc2626" if z <= -2.0 else "#f87171"))
        for z in zs
    ]
    chgs = []
    short_chgs = []
    for r in chosen:
        c, u = r.get("chg_1w"), r.get("unit", "price")
        if _finite(c):
            chgs.append(f"{c:+.2f}%" if u == "price" else f"{c:+.0f} bp")
            short_chgs.append(f"{c:+.1f}%" if u == "price" else f"{c:+.0f}bp")
        else:
            chgs.append("–")
            short_chgs.append("")

    bar_labels = [f"{z:+.1f}σ ({sc})" if sc else f"{z:+.1f}σ" for z, sc in zip(zs, short_chgs)]
    fig = go.Figure(go.Bar(
        x=zs, y=labels_y, orientation="h", marker_color=colors,
        text=bar_labels, textposition="outside", textfont=dict(size=9.5), cliponaxis=False,
        customdata=chgs,
        hovertemplate="%{y}<br>z = %{x:+.2f}σ (1W Δ %{customdata})<extra></extra>",
    ))
    fig.add_vline(x=2.0, layer="below", opacity=0.65, line=dict(color=GREEN, width=1.2, dash="dash"))
    fig.add_vline(x=-2.0, layer="below", opacity=0.65, line=dict(color=RED, width=1.2, dash="dash"))
    fig.add_vline(x=0.0, layer="below", line=dict(color="#94a3b8", width=1))
    annotations = []
    if meta_txt:
        annotations.append(dict(
            xref="paper", yref="paper", x=0, y=1.0, yanchor="bottom", yshift=6, text=meta_txt, showarrow=False,
            xanchor="left", font=dict(size=10),
        ))
    max_abs = max(3.9, max(abs(z) for z in zs) * 1.6)
    return _base(
        fig, height=620 if len(chosen) >= 18 else max(300, 26 * len(chosen) + 72),
        hovermode="closest", showlegend=False, bargap=0.22,
        margin=dict(l=148, r=52, t=36, b=36), annotations=annotations,
        xaxis=dict(title="1W standardized move (z, trailing 52w)", range=[-max_abs, max_abs]),
        yaxis=dict(tickfont=dict(size=10.5)),
    )


def cot_line(pos: dict) -> go.Figure:
    s = pos["series"]
    fig = go.Figure()
    fig.add_scatter(x=s["dates"], y=s["values"], name=pos["label"], line=dict(color=ORANGE, width=2), fill="tozeroy",
                    fillcolor="rgba(217,119,6,0.12)")
    return _base(fig, height=250, showlegend=False, yaxis=dict(title="Net pos., % of OI", zeroline=True))


def cot_phase(positioning: list[dict]) -> go.Figure | None:
    """CFTC Δ4w OI vs 4w futures-aligned price move quadrant scatter (inverse FX negated; yield contracts in table)."""
    pts = [
        p for p in (positioning or [])
        if isinstance(p, dict)
        and _finite(p.get("chg_4w_pct_oi"))
        and _finite(p.get("price_chg_4w"))
        and (p.get("price_unit") or "price") == "price"
    ]
    if not pts:
        return None
    q_colors = {
        "Fresh longs": GREEN,
        "Short covering": TEAL,
        "Long liquidation": ORANGE,
        "Fresh shorts": RED,
    }
    all_xs = [float(p["chg_4w_pct_oi"]) for p in pts]
    all_ys = [
        -float(p["price_chg_4w"]) if (p.get("inverse_price") or p.get("key") == "jpy_lev") else float(p["price_chg_4w"])
        for p in pts
    ]
    pos_list = _scatter_label_positions(all_xs, all_ys)
    pos_by_key = {p["key"]: pos for p, pos in zip(pts, pos_list)}
    x_rng = _padded_range(all_xs, pad=0.18)
    y_rng = _padded_range(all_ys, pad=0.22)
    fig = go.Figure()
    for qname in dict.fromkeys(p.get("quadrant") or "Other" for p in pts):
        grp = [p for p in pts if (p.get("quadrant") or "Other") == qname]
        ys = [
            -float(p["price_chg_4w"]) if (p.get("inverse_price") or p.get("key") == "jpy_lev") else float(p["price_chg_4w"])
            for p in grp
        ]
        fig.add_scatter(
            x=[p["chg_4w_pct_oi"] for p in grp],
            y=ys,
            mode="markers+text", name=qname,
            text=[{"es_am": "ES-AM", "es_lev": "ES-LEV"}.get(p["key"], p["key"].split("_")[0].upper()) for p in grp],
            textposition=[pos_by_key[p["key"]] for p in grp], textfont=dict(size=10),
            marker=dict(size=10, color=q_colors.get(qname, SLATE)),
            customdata=[[p["label"], p.get("pctile_3y") if _finite(p.get("pctile_3y")) else float("nan"),
                         p.get("z_3y") if _finite(p.get("z_3y")) else float("nan"),
                         " (inv. quote)" if (p.get("inverse_price") or p.get("key") == "jpy_lev") else ""] for p in grp],
            hovertemplate="%{customdata[0]}%{customdata[3]}<br>Δ4w net: %{x:+.1f} pts<br>Futures-dir. 4w: %{y:+.2f}%"
                          "<br>3y pctile: %{customdata[1]:.0f} (z %{customdata[2]:+.1f}σ)<extra></extra>",
        )
    return _base(
        fig, height=390, hovermode="closest",
        margin=dict(l=52, r=20, t=30, b=106),
        legend=dict(orientation="h", y=-0.34, x=0, bgcolor="rgba(0,0,0,0)", font=dict(size=10)),
        xaxis=dict(title="4w Δ Net position, pts of OI", zeroline=True, range=x_rng),
        yaxis=dict(title="4w Δ Futures-dir. price, %", zeroline=True, range=y_rng),
    )


def _recent_3row(rd: dict, labels: dict[str, str], events: list[dict]) -> go.Figure:
    """3-row synchronized daily small multiples: Equities / Rates & FX / Stress & Metals."""
    x = rd.get("dates", [])
    fig = make_subplots(
        rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.07,
        row_heights=[0.36, 0.32, 0.32],
        specs=[[{"secondary_y": False}], [{"secondary_y": True}], [{"secondary_y": True}]],
    )

    def _rebase(vals):
        base = next((v for v in vals if _finite(v) and v != 0), None)
        if base is None:
            return None
        return [None if not _finite(v) else (v / base) * 100.0 for v in vals]

    def _bp_delta(vals):
        base = next((v for v in vals if _finite(v)), None)
        if base is None:
            return None
        return [None if not _finite(v) else (v - base) * 100.0 for v in vals]

    # Row 1: Equities (rebased = 100)
    for k, color in (("spx", BLUE), ("ndx", PURPLE), ("rut", TEAL), ("nifty", ORANGE)):
        if k in rd and (yv := _rebase(rd[k])):
            fig.add_scatter(x=x, y=yv, name=labels.get(k, k).split(" (")[0],
                            line=dict(color=color, width=1.9), connectgaps=True, row=1, col=1)

    # Row 2: Rates (bp Δ left) + DXY (rebased right)
    for k, color, dash in (("ust10", RED, "solid"), ("ust2", ORANGE, "dot")):
        if k in rd and (yv := _bp_delta(rd[k])):
            fig.add_scatter(x=x, y=yv, name=f"{labels.get(k, k).split(' (')[0]} (bp)",
                            line=dict(color=color, width=1.8, dash=dash), connectgaps=True,
                            row=2, col=1, secondary_y=False)
    if "dxy" in rd and (yv := _rebase(rd["dxy"])):
        fig.add_scatter(x=x, y=yv, name="DXY (=100)",
                        line=dict(color=SLATE, width=1.6, dash="dash"), connectgaps=True,
                        row=2, col=1, secondary_y=True)

    # Row 3: Metals (rebased left) + VIX / HY OAS (right)
    for k, color in (("gold", ORANGE), ("gdx", GREEN)):
        if k in rd and (yv := _rebase(rd[k])):
            fig.add_scatter(x=x, y=yv, name=labels.get(k, k).split(" (")[0],
                            line=dict(color=color, width=1.9), connectgaps=True,
                            row=3, col=1, secondary_y=False)
    stress_k = next((k for k in ("vix", "hy_oas") if any(_finite(v) for v in (rd.get(k) or []))), None)
    if stress_k:
        sv = [None if not _finite(v) else (v * 100.0 if stress_k == "hy_oas" else v) for v in rd[stress_k]]
        fig.add_scatter(x=x, y=sv, name="VIX" if stress_k == "vix" else "HY OAS (bp)",
                        line=dict(color=RED, width=1.5, dash="dot"), connectgaps=True,
                        row=3, col=1, secondary_y=True)

    # Event markers spanning all 3 rows: compact numbered badges on vertical lines + non-overlapping key above plot.
    idx_map = {dt: i for i, dt in enumerate(x)}
    matched_events = [e for e in events if e.get("date") in idx_map]
    shapes = []
    annotations = []
    n_ev = len(matched_events)
    for j, ev in enumerate(matched_events):
        dt = ev["date"]
        shapes.append(dict(
            type="line", xref="x", yref="paper", x0=dt, x1=dt, y0=0, y1=1,
            line=dict(color="rgba(148,163,184,0.55)", width=1, dash="dot"),
        ))
        annotations.append(dict(
            x=dt, xref="x", yref="paper", y=0.99, yanchor="top", yshift=-14 * (j % 3),
            text=str(j + 1), showarrow=False, xanchor="center",
            font=dict(size=8.5), bgcolor="rgba(248,249,250,0.92)", borderpad=1.5,
        ))
        label_txt = str(ev.get("short", "")).strip()
        if len(label_txt) > 44:
            label_txt = label_txt[:43].rsplit(" ", 1)[0].rstrip(";,:") + "…"
        annotations.append(dict(
            x=0, xref="paper", y=1.0, yref="paper", yanchor="bottom",
            yshift=6 + 13 * (n_ev - 1 - j),
            text=f"{j + 1}. {dt[5:]} — {label_txt}", showarrow=False, xanchor="left",
            font=dict(size=9.5),
        ))

    fig.update_yaxes(title_text="Eq (=100)", row=1, col=1)
    fig.update_yaxes(title_text="Δ bp", zeroline=True, row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="DXY", showgrid=False, row=2, col=1, secondary_y=True)
    fig.update_yaxes(title_text="Metals", row=3, col=1, secondary_y=False)
    fig.update_yaxes(title_text="VIX" if stress_k == "vix" else "HY bp", showgrid=False, row=3, col=1, secondary_y=True)
    top_m = 28 + 13 * n_ev if n_ev else 34
    return _base(
        fig, height=535 + (13 * n_ev if n_ev else 0), shapes=shapes, annotations=annotations,
        margin=dict(l=52, r=46, t=top_m, b=108),
        legend=dict(orientation="h", y=-0.14, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
    )


def recent_annotated(rd: dict, keys: list[str], labels: dict[str, str], events: list[dict]) -> go.Figure:
    """Last ~6 weeks daily: 3-row synchronized small multiples when rates/stress exist, else single-panel fallback."""
    has_rates = any(any(_finite(v) for v in (rd.get(k) or [])) for k in ("ust10", "ust2", "dxy"))
    has_stress = any(any(_finite(v) for v in (rd.get(k) or [])) for k in ("vix", "hy_oas"))
    if rd and has_rates and has_stress:
        return _recent_3row(rd, labels, events)
    fig = go.Figure()
    x = rd.get("dates", [])
    for i, k in enumerate(keys):
        vals = rd.get(k)
        if not vals:
            continue
        base = next((v for v in vals if v is not None), None)
        if not base:
            continue
        fig.add_scatter(x=x, y=[None if v is None else v / base * 100 for v in vals], name=labels.get(k, k),
                        line=dict(color=PALETTE[i % 6], width=2), connectgaps=True)
    xs = set(x)
    for j, ev in enumerate(e for e in events if e["date"] in xs):
        fig.add_vline(x=ev["date"], line=dict(color="#9ca3af", width=1, dash="dot"))
        fig.add_annotation(x=ev["date"], yref="paper", y=1.0 - 0.09 * (j % 4), text=ev["short"], showarrow=False,
                           xanchor="left", font=dict(size=10), bgcolor="rgba(127,127,127,0.10)")
    return _base(fig, height=340, yaxis=dict(title="Rebased = 100"), legend=dict(orientation="h", y=-0.15, x=0))


def line_keys(weekly: pd.DataFrame, keys: list[str], labels: dict[str, str], weeks: int = 105,
              scale: float = 1.0, title: str = "") -> go.Figure:
    df = _window(weekly, keys, weeks) * scale
    fig = go.Figure()
    for i, k in enumerate(df):
        fig.add_scatter(x=df.index, y=df[k], name=labels.get(k, k),
                        line=dict(color=PALETTE[i % 6], width=2, dash=_LINE_DASHES[i % len(_LINE_DASHES)]))
    return _base(fig, yaxis=dict(title=title), showlegend=len(df.columns) > 1)


def _srf_split_bars(fig: go.Figure, srf: dict, *, row: int | None = None, col: int | None = None) -> None:
    """Render SRF bars split into regular (rust) vs turn-date (muted slate) legend traces + $1B trigger."""
    sd, sv = srf["dates"], srf["accepted_b"]
    st = srf.get("turns") or [None] * len(sd)
    reg = [(d, v, "regular session") for d, v, t in zip(sd, sv, st) if not t]
    trn = [(d, v, t) for d, v, t in zip(sd, sv, st) if t]
    kw = {"row": row, "col": col} if row is not None and col is not None else {}
    if reg:
        fig.add_bar(
            x=[p[0] for p in reg], y=[p[1] for p in reg], name="SRF regular ($B)",
            marker_color=RED, customdata=[p[2] for p in reg],
            hovertemplate="%{x}<br>$%{y:.2f}B (%{customdata})<extra></extra>", **kw,
        )
    if trn:
        fig.add_bar(
            x=[p[0] for p in trn], y=[p[1] for p in trn], name="SRF turn date ($B)",
            marker_color=SLATE, customdata=[p[2] for p in trn],
            hovertemplate="%{x}<br>$%{y:.2f}B (%{customdata})<extra></extra>", **kw,
        )
    xref = f"x{row} domain" if row is not None and row > 1 else "x domain"
    yref = f"y{row}" if row is not None and row > 1 else "y"
    fig.add_hline(y=1.0, line=dict(color="rgba(239,68,68,0.65)", dash="dash", width=1.1), **kw)
    fig.add_annotation(
        x=0.01, y=1.0, xref=xref, yref=yref, text="$1B ex-turn trigger",
        showarrow=False, xanchor="left", yanchor="bottom", yshift=2,
        font=dict(size=9.5), bgcolor="rgba(248,249,250,0.92)", borderpad=1.5,
    )
    fig.add_hline(y=10.0, line=dict(color="rgba(148,163,184,0.55)", dash="dot", width=1.0), **kw)
    fig.add_annotation(
        x=0.99, y=10.0, xref=xref, yref=yref, text="$10B turn watch",
        showarrow=False, xanchor="right", yanchor="bottom", yshift=2,
        font=dict(size=9.5), bgcolor="rgba(248,249,250,0.92)", borderpad=1.5,
    )


def _weekly_to_daily_split(dates: list[str]) -> str | None:
    """Return the first date after the last >=5-day gap (weekly -> daily transition)."""
    if len(dates) < 3:
        return None
    ts = pd.to_datetime(dates, errors="coerce")
    for i in range(len(ts) - 1, 0, -1):
        if pd.isna(ts[i]) or pd.isna(ts[i - 1]):
            continue
        if (ts[i] - ts[i - 1]).days >= 5 and i < len(dates) - 1:
            return str(dates[i])
    return None


def funding(liq: dict) -> go.Figure | None:
    """Funding plumbing: SOFR − IORB + SRF accepted $B (+ optional SOFR p99−p1 & SOFR−TGCR 3rd row)."""
    ser = liq.get("series") or {}
    si = ser.get("sofr_iorb") or {}
    srf = ser.get("srf") or {}
    sr = liq.get("sofr_rates") or ser.get("sofr_rates") or {}
    sr_ser = sr.get("series") if isinstance(sr.get("series"), dict) else sr
    has_si = bool(si.get("dates"))
    has_srf = bool(srf.get("dates"))
    has_sr = bool(isinstance(sr_ser, dict) and sr_ser.get("dates") and (sr_ser.get("sofr_disp_bp") or sr_ser.get("disp_bp")))
    if not has_si and not has_srf and not has_sr:
        return None

    legend_cfg = dict(
        orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left",
        bgcolor="rgba(0,0,0,0)", font=dict(size=10.5),
    )

    panel_count = int(has_si) + int(has_srf) + int(has_sr)
    if panel_count == 1:
        fig = go.Figure()
        if has_si:
            dates, vals, turns = si["dates"], si["values"], si.get("turns") or [None] * len(si["dates"])
            fig.add_scatter(x=dates, y=vals, name="SOFR − IORB (bp)", line=dict(color=BLUE, width=2))
            turn_pts = [(d, v, t) for d, v, t in zip(dates, vals, turns) if t and v is not None]
            if turn_pts:
                fig.add_scatter(
                    x=[p[0] for p in turn_pts], y=[p[1] for p in turn_pts],
                    name="Turn / tax date", mode="markers",
                    marker=dict(symbol="circle-open", size=8, color=SLATE, line=dict(width=1.8)),
                    text=[p[2] for p in turn_pts],
                    hovertemplate="%{x}<br>%{y:+.1f} bp (%{text})<extra></extra>",
                )
            fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dot", width=1))
            fig.add_hline(y=5, line=dict(color="rgba(239,68,68,0.55)", dash="dash", width=1),
                          annotation_text="+5 bp trigger", annotation_position="top left")
            split_dt = _weekly_to_daily_split(dates)
            if split_dt:
                fig.add_shape(type="line", x0=split_dt, x1=split_dt, y0=0, y1=1, xref="x", yref="paper",
                              line=dict(color="#94a3b8", dash="dot", width=1))
                fig.add_annotation(x=split_dt, y=1.0, xref="x", yref="paper", text="Daily window →",
                                   showarrow=False, xanchor="left", yanchor="top", font=dict(size=9.5), xshift=4)
            ytitle = "bp"
        elif has_srf:
            _srf_split_bars(fig, srf)
            fig.update_layout(barmode="overlay")
            ytitle = "$B"
        else:
            sd = sr_ser["dates"]
            disp = sr_ser.get("sofr_disp_bp") or sr_ser.get("disp_bp") or []
            n_d = min(len(sd), len(disp))
            fig.add_scatter(x=sd[:n_d], y=disp[:n_d], name="SOFR p99 − p1 (bp)", line=dict(color=PURPLE, width=1.9))
            tgcr = sr_ser.get("sofr_tgcr_bp") or sr_ser.get("tgcr_bp") or []
            if tgcr:
                n_t = min(len(sd), len(tgcr))
                fig.add_scatter(x=sd[:n_t], y=tgcr[:n_t], name="SOFR − TGCR (bp)", line=dict(color=TEAL, width=1.6, dash="dot"))
            ytitle = "bp"
        fig.update_yaxes(automargin=True)
        fig.update_xaxes(automargin=True)
        return _base(fig, height=340, margin=dict(l=52, r=58, t=34, b=86), legend=legend_cfg,
                     yaxis=dict(title=ytitle, automargin=True))

    sub_titles = []
    if has_si:
        sub_titles.append("SOFR − IORB (bp)")
    if has_srf:
        sub_titles.append("SRF Accepted ($B)")
    if has_sr:
        sub_titles.append("SOFR Dispersion & Basis (bp)")

    heights = [0.42, 0.29, 0.29] if panel_count == 3 else [0.56, 0.44]
    fig = make_subplots(
        rows=panel_count, cols=1, shared_xaxes=True,
        vertical_spacing=0.11, row_heights=heights,
        subplot_titles=tuple(sub_titles),
    )
    r = 1
    if has_si:
        dates, vals, turns = si["dates"], si["values"], si.get("turns") or [None] * len(si["dates"])
        fig.add_scatter(x=dates, y=vals, name="SOFR − IORB (bp)", line=dict(color=BLUE, width=2), row=r, col=1)
        turn_pts = [(d, v, t) for d, v, t in zip(dates, vals, turns) if t and v is not None]
        if turn_pts:
            fig.add_scatter(
                x=[p[0] for p in turn_pts], y=[p[1] for p in turn_pts],
                name="Turn / tax date", mode="markers",
                marker=dict(symbol="circle-open", size=8, color=SLATE, line=dict(width=1.8)),
                text=[p[2] for p in turn_pts],
                hovertemplate="%{x}<br>%{y:+.1f} bp (%{text})<extra></extra>",
                row=r, col=1,
            )
        fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dot", width=1), row=r, col=1)
        fig.add_hline(y=5, line=dict(color="rgba(239,68,68,0.55)", dash="dash", width=1),
                      annotation_text="+5 bp", annotation_position="top left", row=r, col=1)
        split_dt = _weekly_to_daily_split(dates)
        if split_dt:
            yref_dom = "y domain" if r == 1 else f"y{r} domain"
            fig.add_shape(type="line", x0=split_dt, x1=split_dt, y0=0, y1=1,
                          xref="x", yref=yref_dom, line=dict(color="#94a3b8", dash="dot", width=1))
            fig.add_annotation(x=split_dt, y=0.98, xref="x", yref=yref_dom, text="Daily window →",
                               showarrow=False, xanchor="left", yanchor="top", font=dict(size=9.5), xshift=4)
        fig.update_yaxes(title_text="bp", automargin=True, row=r, col=1)
        r += 1
    if has_srf:
        _srf_split_bars(fig, srf, row=r, col=1)
        fig.update_yaxes(title_text="$B", automargin=True, row=r, col=1)
        r += 1
    if has_sr:
        sd = sr_ser["dates"]
        disp = sr_ser.get("sofr_disp_bp") or sr_ser.get("disp_bp") or []
        n_d = min(len(sd), len(disp))
        fig.add_scatter(x=sd[:n_d], y=disp[:n_d], name="SOFR p99 − p1 (bp)", line=dict(color=PURPLE, width=1.8), row=r, col=1)
        tgcr = sr_ser.get("sofr_tgcr_bp") or sr_ser.get("tgcr_bp") or []
        if tgcr:
            n_t = min(len(sd), len(tgcr))
            fig.add_scatter(x=sd[:n_t], y=tgcr[:n_t], name="SOFR − TGCR (bp)", line=dict(color=TEAL, width=1.5, dash="dot"), row=r, col=1)
        fig.add_hline(y=15, line=dict(color="rgba(148,163,184,0.55)", dash="dash", width=1),
                      annotation_text="15 bp", annotation_position="top left", row=r, col=1)
        fig.update_yaxes(title_text="disp. bp", automargin=True, row=r, col=1)

    fig.update_xaxes(automargin=True)
    return _base(fig, height=620 if panel_count == 3 else 480,
                 barmode="overlay",
                 margin=dict(l=52, r=58, t=38, b=118),
                 legend=legend_cfg)


def reserves_gdp(liq: dict) -> go.Figure | None:
    rg = (liq.get("series") or {}).get("reserves_gdp") or {}
    dates = rg.get("dates") or []
    values = rg.get("values") or []
    if not dates or not values:
        return None
    fig = go.Figure()
    fig.add_scatter(x=dates, y=values, name="Reserves / GDP (%)", line=dict(color=TEAL, width=2))

    # Endpoint marker + direct label so the latest reading is legible without hover.
    last_dt, last_val = dates[-1], values[-1]
    if _finite(last_val):
        fig.add_scatter(
            x=[last_dt], y=[last_val], mode="markers", showlegend=False,
            marker=dict(size=7, color=TEAL),
            hovertemplate="%{x}<br>%{y:.2f}%<extra></extra>",
        )
        fig.add_annotation(
            x=last_dt, y=last_val, text=f"{float(last_val):.2f}%",
            showarrow=False, xanchor="left", xshift=7, yshift=2,
            font=dict(size=11, color=TEAL),
        )

    # Subtle trailing 26w pace projection (dashed) when slope_pp_wk is exported on the signal.
    slope = None
    for sig in liq.get("signals") or []:
        if isinstance(sig, dict) and sig.get("name") == "Reserves / GDP" and _finite(sig.get("slope_pp_wk")):
            slope = float(sig["slope_pp_wk"])
            break
    if slope is not None and _finite(last_val) and slope != 0.0:
        last_ts = pd.to_datetime(last_dt, errors="coerce")
        if pd.notna(last_ts):
            wks = 26
            if slope < 0 and float(last_val) > 8.0:
                wks_to_8 = (float(last_val) - 8.0) / abs(slope)
                wks = max(8, min(52, int(round(wks_to_8))))
            proj_ts = last_ts + pd.Timedelta(weeks=wks)
            proj_val = round(float(last_val) + slope * wks, 2)
            proj_dt = proj_ts.strftime("%Y-%m-%d")
            fig.add_scatter(
                x=[last_dt, proj_dt], y=[last_val, proj_val],
                name="26w pace", mode="lines",
                line=dict(color=SLATE, width=1.4, dash="dash"),
                hovertemplate="%{x}<br>26w pace: %{y:.2f}%<extra></extra>",
            )
            mid_ts = last_ts + pd.Timedelta(weeks=wks / 2.0)
            fig.add_annotation(
                x=mid_ts.strftime("%Y-%m-%d"), y=(float(last_val) + proj_val) / 2.0,
                text="26w pace", showarrow=False, xanchor="left", xshift=5, yshift=8,
                font=dict(size=9.5, color=SLATE),
            )

    fig.add_hline(y=10.0, line=dict(color="rgba(16,185,129,0.55)", dash="dash", width=1),
                  annotation_text="10% ample", annotation_position="top left")
    fig.add_hline(y=8.0, line=dict(color="rgba(239,68,68,0.55)", dash="dash", width=1),
                  annotation_text="8% LCLoR band", annotation_position="bottom left")
    return _base(fig, height=380, showlegend=False, margin=dict(l=52, r=62, t=30, b=36),
                 yaxis=dict(title="% of nominal GDP", automargin=True), xaxis=dict(automargin=True))


def net_liquidity(liq: dict) -> go.Figure | None:
    nl = (liq.get("series") or {}).get("net_liquidity") or {}
    if not nl.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=nl["dates"], y=nl["values"], name="Fed Net Liquidity", line=dict(color=PURPLE, width=2))
    return _base(fig, height=300, showlegend=False, yaxis=dict(title="Trillions USD ($T)"))


def curve_2s10s(liq: dict) -> go.Figure | None:
    cr = (liq.get("curve_regime") or {}).get("history") or {}
    if not cr.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=cr["dates"], y=cr["values"], name="2s10s spread (bp)", line=dict(color=BLUE, width=2))
    fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dash", width=1),
                  annotation_text="0 bp (inversion)", annotation_position="bottom left")
    return _base(fig, height=300, showlegend=False, yaxis=dict(title="2s10s spread, bp"))


def gold_fv(gfv: dict) -> go.Figure | None:
    ser = (gfv.get("chg26w_fit") or {}).get("series") or {}
    if not ser.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=ser["dates"], y=ser["actual_pct"], name="Actual Δ26w (%)", line=dict(color=ORANGE, width=2))
    fig.add_scatter(x=ser["dates"], y=ser["pred_pct"], name="2010–21 OLS (%)", line=dict(color=BLUE, width=2, dash="dash"))
    fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dash", width=1))
    end_dt = ser["dates"][-1]
    if end_dt > "2021-12-31":
        fig.add_vrect(x0="2022-01-01", x1=end_dt, fillcolor="rgba(148,163,184,0.12)", line_width=0,
                      annotation_text="OOS (2022+)", annotation_position="top left")
    return _base(fig, height=360, margin=dict(l=54, r=24, t=28, b=78),
                 legend=dict(orientation="h", y=-0.22, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
                 yaxis=dict(title="6-month real-gold move, %"))


def gold_waterfall(gfv: dict) -> go.Figure | None:
    """Gold Δ26w attribution waterfall: Intercept + β·Δln(DXY) + β·Δreal10 + Residual = Actual Δ26w."""
    attr = (gfv.get("chg26w_fit") or {}).get("attribution")
    if not isinstance(attr, dict):
        return None
    vals = [attr.get("intercept_pct"), attr.get("dxy_pct"), attr.get("real10_pct"), attr.get("residual_pct"), attr.get("actual_pct")]
    if not all(_finite(v) for v in vals):
        return None
    xs = ["Intercept", "β·Δln(DXY)", "β·Δreal10", "Residual (attr.)", "Actual Δ26w"]
    fig = go.Figure(go.Waterfall(
        orientation="v",
        measure=["relative", "relative", "relative", "relative", "total"],
        x=xs,
        y=vals,
        text=[f"{v:+.1f}%" for v in vals],
        textposition="outside",
        cliponaxis=False,
        increasing=dict(marker=dict(color=GREEN)),
        decreasing=dict(marker=dict(color=RED)),
        totals=dict(marker=dict(color=BLUE)),
        connector=dict(line=dict(color="rgba(148,163,184,0.6)", width=1, dash="dot")),
    ))
    return _base(fig, height=255, hovermode=False, showlegend=False,
                 margin=dict(l=52, r=24, t=28, b=40),
                 yaxis=dict(title="pp contrib.", zeroline=True))


def gold_fv_level(gfv: dict) -> go.Figure | None:
    ser = gfv.get("series") or {}
    if not ser.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=ser["dates"], y=ser["actual"], name="Gold (real $/oz)", line=dict(color=ORANGE, width=2))
    fig.add_scatter(x=ser["dates"], y=ser["benchmark"], name="2010–21 benchmark", line=dict(color=BLUE, width=2, dash="dash"))
    end_dt = ser["dates"][-1]
    if end_dt > "2021-12-31":
        fig.add_vrect(x0="2022-01-01", x1=end_dt, fillcolor="rgba(148,163,184,0.12)", line_width=0,
                      annotation_text="OOS (2022+)", annotation_position="top left")
    return _base(fig, height=375, margin=dict(l=54, r=24, t=28, b=78),
                 legend=dict(orientation="h", y=-0.22, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
                 yaxis=dict(title="Constant latest-$ per oz"))


def gold_dxy(gfv: dict) -> go.Figure | None:
    ser = gfv.get("series") or {}
    if not ser.get("dates"):
        return None
    dates = ser["dates"][-208:]
    gold_v = ser["actual"][-208:]
    dxy_v = ser["dxy"][-208:]
    fig = go.Figure()
    fig.add_scatter(x=dates, y=gold_v, name="Gold (CPI-adj. $/oz)", line=dict(color=ORANGE, width=2))
    fig.add_scatter(x=dates, y=dxy_v, name="DXY (inv.)", yaxis="y2", line=dict(color=BLUE, width=2))
    return _base(
        fig, height=300,
        yaxis=dict(title="Constant latest-$ per oz"),
        yaxis2=dict(title="DXY (inverted)", overlaying="y", side="right", showgrid=False, autorange="reversed"),
    )


def vol_panel(vc: dict | None) -> go.Figure | None:
    """Vol Surface & VRP: VIX vs RV20 (VRP shaded) + optional MOVE (dual axis) + VIX/VIX3M strip."""
    if not isinstance(vc, dict):
        return None
    ser = vc.get("series") or {}
    dates = ser.get("dates") or []
    vix = ser.get("vix") or []
    rv20 = ser.get("rv20") or []
    move = ser.get("move") or []
    ratio = ser.get("vix_vix3m") or (vc.get("vix_vix3m") or {}).get("values") or []
    r_dates = ser.get("ratio_dates") or (vc.get("vix_vix3m") or {}).get("dates") or dates
    has_top = bool(dates and (vix or rv20))
    has_bot = bool(r_dates and ratio)
    if not has_top and not has_bot:
        return None

    if has_top and has_bot:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09,
                            row_heights=[0.66, 0.34], specs=[[{"secondary_y": True}], [{"secondary_y": False}]])
    else:
        fig = go.Figure()

    extra_layout: dict = {}
    has_move = bool(move and any(_finite(m) for m in move))
    if has_top:
        kw = {"row": 1, "col": 1, "secondary_y": False} if has_bot else {}
        if rv20:
            fig.add_scatter(x=dates, y=rv20, name="SPX RV20", line=dict(color=TEAL, width=1.8), **kw)
        if vix:
            fig.add_scatter(x=dates, y=vix, name="VIX (spread fill)" if rv20 else "VIX",
                            line=dict(color=ORANGE, width=2),
                            fill="tonexty" if rv20 else None,
                            fillcolor="rgba(148,163,184,0.16)", **kw)
        if has_move:
            mkw = {"row": 1, "col": 1, "secondary_y": True} if has_bot else {"yaxis": "y2"}
            fig.add_scatter(x=dates, y=move, name="MOVE (right)", line=dict(color=PURPLE, width=1.5, dash="dot"), **mkw)
        if has_bot:
            fig.update_yaxes(title_text="Vol pts", row=1, col=1, secondary_y=False)
            if has_move:
                fig.update_yaxes(title_text="MOVE", showgrid=False, row=1, col=1, secondary_y=True)
        else:
            extra_layout["yaxis"] = dict(title="Vol pts")
            if has_move:
                extra_layout["yaxis2"] = dict(title="MOVE", overlaying="y", side="right", showgrid=False)

    if has_bot:
        kw = {"row": 2, "col": 1} if has_top else {}
        fig.add_scatter(x=r_dates, y=ratio, name="VIX / VIX3M", line=dict(color=RED, width=1.7), **kw)
        fig.add_hline(y=1.0, line=dict(color="rgba(239,68,68,0.6)", dash="dash", width=1),
                      annotation_text="1.0 backwardation", annotation_position="top left", **kw)
        if has_top:
            fig.update_yaxes(title_text="Ratio", row=2, col=1)

    return _base(fig, height=395 if (has_top and has_bot) else 315,
                 margin=dict(l=48, r=46, t=28, b=88),
                 legend=dict(orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
                 **extra_layout)


def corr_regimes(cb: dict | None) -> go.Figure | None:
    """Rolling correlation-regime panel: corr(SPX, UST10), corr(Gold, Real10), and rolling β(GDX, Gold)."""
    if not isinstance(cb, dict):
        return None
    roll = cb.get("rolling") or cb.get("series") or {}
    if not isinstance(roll, dict):
        return None
    dates = roll.get("dates") or []
    c_su = roll.get("spx_ust10_26w") or roll.get("spx_ust10") or roll.get("corr_spx_ust10") or []
    c_gr = roll.get("gold_real10_26w") or roll.get("gold_real10") or roll.get("corr_gold_real10") or []
    beta = roll.get("gdx_gold_beta_52w") or roll.get("beta_gdx_gold") or roll.get("gdx_gold_beta") or []
    r2_s = roll.get("gdx_gold_r2_52w") or []
    has_corr = bool(dates and (c_su or c_gr))
    has_beta = bool(dates and beta)
    if not has_corr and not has_beta:
        return None

    if has_corr and has_beta:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09, row_heights=[0.58, 0.42])
    else:
        fig = go.Figure()

    if has_corr:
        kw = {"row": 1, "col": 1} if has_beta else {}
        if c_su:
            fig.add_scatter(x=dates, y=c_su, name="ρ(SPX, UST10) 26w", line=dict(color=BLUE, width=2), **kw)
        if c_gr:
            fig.add_scatter(x=dates, y=c_gr, name="ρ(Gold, Real10) 26w", line=dict(color=ORANGE, width=2), **kw)
        fig.add_hline(y=0, line=dict(color="#94a3b8", width=1, dash="dot"), **kw)
        if has_beta:
            fig.update_yaxes(title_text="ρ (26w)", range=[-1.05, 1.05], row=1, col=1)
    if has_beta:
        kw = {"row": 2, "col": 1} if has_corr else {}
        if r2_s and len(r2_s) == len(beta):
            fig.add_scatter(
                x=dates, y=beta, name="β(GDX, Gold) 52w", line=dict(color=TEAL, width=2),
                customdata=[v if _finite(v) else float("nan") for v in r2_s],
                hovertemplate="%{x}<br>β = %{y:.2f}x (R² %{customdata:.2f})<extra></extra>",
                **kw,
            )
        else:
            fig.add_scatter(x=dates, y=beta, name="β(GDX, Gold) 52w", line=dict(color=TEAL, width=2), **kw)
        fig.add_hline(y=1.0, line=dict(color="#94a3b8", width=1, dash="dot"), **kw)
        if has_corr:
            fig.update_yaxes(title_text="β (52w)", row=2, col=1)

    if has_corr and has_beta:
        fig.update_xaxes(tickformat="%b '%y", nticks=4, row=2, col=1)
    else:
        fig.update_xaxes(tickformat="%b '%y", nticks=4)
    return _base(fig, height=385 if (has_corr and has_beta) else 305,
                 margin=dict(l=48, r=24, t=28, b=84),
                 legend=dict(orientation="h", y=-0.20, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)))


def breadth_internals(bi: dict | None) -> go.Figure | None:
    """Breadth internals: 12w sector % > 200d / > 50d + bucket snapshot bars (sectors / industries / megacaps)."""
    if not isinstance(bi, dict):
        return None
    hist = bi.get("history_12w") or bi.get("history") or {}
    buckets = bi.get("buckets") or bi.get("groups") or {}
    has_hist = bool(
        isinstance(hist, dict)
        and hist.get("dates")
        and (hist.get("pct_200d") or hist.get("pct_above_200d") or hist.get("values"))
    )
    b_order = [("sectors", "Sectors"), ("industries", "Industries"), ("megacaps", "Mega-caps"), ("megacap_tech", "Mega-caps")]
    bar_items = [(k, lbl) for k, lbl in b_order if isinstance(buckets.get(k), dict)]
    if not has_hist and not bar_items:
        return None

    h200 = hist.get("pct_200d") or hist.get("pct_above_200d") or hist.get("values")
    h50 = hist.get("pct_50d") or hist.get("pct_above_50d")

    def _bv(d: dict, primary: str, alt: str):
        return d.get(primary) if primary in d else d.get(alt)

    if has_hist and bar_items:
        fig = make_subplots(rows=1, cols=2, column_widths=[0.56, 0.44], horizontal_spacing=0.12)
        fig.add_scatter(x=hist["dates"], y=h200, name="Sectors >200d (%)", line=dict(color=BLUE, width=2), row=1, col=1)
        if h50:
            fig.add_scatter(x=hist["dates"], y=h50, name="Sectors >50d (%)",
                            line=dict(color=TEAL, width=1.6, dash="dot"), row=1, col=1)
        fig.update_yaxes(title_text="% above MA", range=[0, 105], row=1, col=1)
        x_b = [lbl for _, lbl in bar_items]
        fig.add_bar(
            x=x_b, y=[_bv(buckets[k], "pct_50d", "pct_above_50d") for k, _ in bar_items],
            name="> 50d", marker_color=TEAL, row=1, col=2,
        )
        fig.add_bar(
            x=x_b, y=[_bv(buckets[k], "pct_200d", "pct_above_200d") for k, _ in bar_items],
            name="> 200d", marker_color=BLUE, row=1, col=2,
        )
        fig.update_yaxes(range=[0, 105], row=1, col=2)
        return _base(
            fig, height=335, barmode="group", margin=dict(l=46, r=20, t=28, b=88),
            legend=dict(orientation="h", y=-0.24, yanchor="top", x=0, xanchor="left", bgcolor="rgba(0,0,0,0)", font=dict(size=10.5)),
        )

    fig = go.Figure()
    if has_hist:
        fig.add_scatter(x=hist["dates"], y=h200, name="Sectors >200d (%)", line=dict(color=BLUE, width=2))
        if h50:
            fig.add_scatter(x=hist["dates"], y=h50, name="Sectors >50d (%)", line=dict(color=TEAL, width=1.6, dash="dot"))
        return _base(fig, height=260, yaxis=dict(title="% above MA", range=[0, 105]))
    x_b = [lbl for _, lbl in bar_items]
    fig.add_bar(x=x_b, y=[_bv(buckets[k], "pct_50d", "pct_above_50d") for k, _ in bar_items], name="> 50d", marker_color=TEAL)
    fig.add_bar(x=x_b, y=[_bv(buckets[k], "pct_200d", "pct_above_200d") for k, _ in bar_items], name="> 200d", marker_color=BLUE)
    return _base(fig, height=260, barmode="group", yaxis=dict(title="% above MA", range=[0, 105]))


def build_all(snapshot: dict, weekly: pd.DataFrame, events: list[dict] | None = None) -> dict[str, go.Figure]:
    labels = {r["key"]: r["label"] for r in snapshot["instruments"]}
    figs = {
        "week_context": recent_annotated(snapshot.get("recent_daily", {}), ["spx", "ndx", "gold", "gdx", "nifty"],
                                         labels, events or []),
        "equities": rebased(weekly, ["spx", "ndx", "rut", "nifty", "sx5e", "n225"], labels),
        "breadth": single_line(weekly, "rsp_spy", labels, title="RSP / SPY × 100"),
        "tech_1w": bar_1w(snapshot["instruments"], "megacap_tech"),
        "tech_1y": rebased(weekly, ["nvda", "msft", "aapl", "googl", "amzn", "meta"], labels),
        "rotation": rotation(snapshot["instruments"], snapshot.get("screen", []), snapshot.get("rotation_trails")),
        "miners": rebased(weekly, ["gdx", "gdxj", "gold"], labels),
        "gdx_gold": single_line(weekly, "gdx_gold", labels, title="GDX / gold × 1000"),
        "gold_real": dual_axis(weekly, "gold", "real10", labels, left_title="Gold, $/oz",
                               right_title="10y real yield, %", invert_right=True),
        "gold_silver": single_line(weekly, "gold_silver", labels, title="Ratio"),
        "copper_gold": dual_axis(weekly, "copper_gold", "ust10", labels, left_title="Copper/gold × 1000",
                                 right_title="10y yield, %"),
        "curve": curve(snapshot["curve"]),
        "decomp": decomp_10y(snapshot["decomp_10y"]),
        "credit": credit(weekly, labels),
        "corr": correlation(snapshot["correlation"], labels),
    }
    if snapshot.get("fed_path"):
        figs["fed_path"] = fed_path(snapshot["fed_path"])
    if snapshot.get("regime_history"):
        figs["regime_history"] = regime_history(snapshot["regime_history"])
        rhm = regime_heatmap(snapshot["regime_history"], snapshot.get("liquidity"))
        if rhm is not None:
            figs["regime_heatmap"] = rhm
    zd = z_dist(snapshot.get("z_dist"), snapshot.get("instruments"))
    if zd is not None:
        figs["z_dist"] = zd
    for pos in snapshot.get("positioning", []):
        figs["cot_" + pos["key"]] = cot_line(pos)
    cp = cot_phase(snapshot.get("positioning", []))
    if cp is not None:
        figs["cot_phase"] = cp
    liq = snapshot.get("liquidity")
    if isinstance(liq, dict):
        # Allow top-level snapshot["sofr_rates"] to pass through into funding() cleanly without mutating snapshot.
        liq_view = liq if ("sofr_rates" in liq or not snapshot.get("sofr_rates")) else (liq | {"sofr_rates": snapshot["sofr_rates"]})
        for name, fn in (
            ("funding", funding),
            ("reserves_gdp", reserves_gdp),
            ("net_liquidity", net_liquidity),
            ("curve_2s10s", curve_2s10s),
        ):
            f = fn(liq_view)
            if f is not None:
                figs[name] = f
    gfv = snapshot.get("gold_fv")
    if isinstance(gfv, dict):
        for name, fn in (
            ("gold_fv", gold_fv),
            ("gold_waterfall", gold_waterfall),
            ("gold_fv_level", gold_fv_level),
            ("gold_dxy", gold_dxy),
        ):
            f = fn(gfv)
            if f is not None:
                figs[name] = f
    vp = vol_panel(snapshot.get("vol") or snapshot.get("vol_context"))
    if vp is not None:
        figs["vol_panel"] = vp
    cr = corr_regimes(snapshot.get("corr_breaks"))
    if cr is not None:
        figs["corr_regimes"] = cr
    bi = breadth_internals(snapshot.get("breadth_internals"))
    if bi is not None:
        figs["breadth_internals"] = bi
    return figs


def dynamic(spec: str, snapshot: dict, weekly: pd.DataFrame) -> go.Figure | None:
    """Narrative shortcodes: 'rebased:orcl,googl[:weeks]' or 'line:hy_oas[:weeks]'."""
    labels = {r["key"]: r["label"] for r in snapshot["instruments"]}
    units = {r["key"]: r["unit"] for r in snapshot["instruments"]}
    parts = spec.split(":")
    if len(parts) < 2 or parts[0] not in ("rebased", "line"):
        return None
    keys = [k.strip() for k in parts[1].split(",") if k.strip() in weekly]
    if not keys:
        return None
    if len(parts) > 2:
        if not parts[2].isdigit() or int(parts[2]) <= 0:
            return None
        weeks = int(parts[2])
    else:
        weeks = 53 if parts[0] == "rebased" else 105
    if parts[0] == "rebased":
        return rebased(weekly, keys, labels, weeks)
    unit_set = {units.get(k) for k in keys if k in units}
    if len(unit_set) > 1:
        return None
    scale = 100.0 if all(units.get(k) == "spread" for k in keys) else 1.0
    title = "bp" if scale == 100.0 else ("%" if all(units.get(k) == "yield" for k in keys) else "")
    return line_keys(weekly, keys, labels, weeks, scale, title)


EDITORIAL_PALETTE = {
    "paper": "#F8F9FA",
    "surface": "#F1F3F5",
    "stone": "#E5E7EB",
    "card": "#FFFFFF",
    "rule": "#E5E7EB",
    "ink": "#111827",
    "muted": "#5B6270",
    "accent": "#2F5D50",
    "deviation": "#A64632",
    # Calm neutral 6-color archival series palette (distinct light tones; lifted in dark mode).
    "sage": "#2F5D50",
    "steel": "#355C7D",
    "terracotta": "#A64632",
    "ochre": "#8B5E26",
    "plum": "#6B4C6E",
    "slate": "#5B6270",
    # Legacy aliases.
    "teal": "#2F5D50",
    "amber": "#8B5E26",
}

_EDITORIAL_COLOR_MAP = {
    BLUE.lower(): EDITORIAL_PALETTE["steel"],
    "#60a5fa": EDITORIAL_PALETTE["steel"],
    TEAL.lower(): EDITORIAL_PALETTE["sage"],
    GREEN.lower(): EDITORIAL_PALETTE["sage"],
    "#059669": EDITORIAL_PALETTE["sage"],
    "#34d399": "#4A8070",
    ORANGE.lower(): EDITORIAL_PALETTE["ochre"],
    RED.lower(): EDITORIAL_PALETTE["terracotta"],
    "#dc2626": EDITORIAL_PALETTE["terracotta"],
    "#f87171": "#C46B57",
    "#9f1239": "#7D2E22",
    PURPLE.lower(): EDITORIAL_PALETTE["plum"],
    SLATE.lower(): EDITORIAL_PALETTE["slate"],
    "#9ca3af": "#808488",
    "#94a3b8": "#808488",
}

_RGB_RE = re.compile(
    r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9.]+))?\s*\)$",
    re.IGNORECASE,
)

_EDITORIAL_RGB_MAP: dict[tuple[int, int, int], tuple[int, int, int]] = {
    (59, 130, 246): (53, 92, 125),   # BLUE -> #355C7D (Steel)
    (96, 165, 250): (53, 92, 125),   # #60a5fa -> #355C7D (Steel)
    (13, 148, 136): (47, 93, 80),    # TEAL -> #2F5D50 (Sage)
    (16, 185, 129): (47, 93, 80),    # GREEN -> #2F5D50 (Sage)
    (5, 150, 105): (47, 93, 80),     # #059669 -> #2F5D50 (Sage)
    (52, 211, 153): (74, 128, 112),  # #34d399 -> #4A8070
    (239, 68, 68): (166, 70, 50),    # RED -> #A64632 (Terracotta)
    (220, 38, 38): (166, 70, 50),    # #dc2626 -> #A64632
    (248, 113, 113): (196, 107, 87), # #f87171 -> #C46B57
    (159, 18, 57): (125, 46, 34),    # #9f1239 -> #7D2E22
    (217, 119, 6): (139, 94, 38),    # ORANGE -> #8B5E26 (Ochre)
    (139, 92, 246): (107, 76, 110),  # PURPLE -> #6B4C6E (Plum)
    (100, 116, 139): (91, 98, 112),  # SLATE -> #5B6270
    (148, 163, 184): (128, 132, 136),# #94a3b8 -> #808488
    (156, 163, 175): (128, 132, 136),# #9ca3af -> #808488
    (127, 127, 127): (91, 98, 112),
}


def _rewrite_rgba(raw: str) -> str:
    m = _RGB_RE.match(raw.strip())
    if not m:
        return raw
    rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    alpha = m.group(4)
    if rgb == (0, 0, 0) and alpha is not None and float(alpha) == 0.0:
        return raw
    mapped = _EDITORIAL_RGB_MAP.get(rgb)
    if mapped is None:
        return raw
    mr, mg, mb = mapped
    return f"rgba({mr},{mg},{mb},{alpha})" if alpha is not None else f"rgb({mr},{mg},{mb})"


def _map_editorial_color(val):
    if isinstance(val, str):
        low = val.strip().lower()
        if low in _EDITORIAL_COLOR_MAP:
            return _EDITORIAL_COLOR_MAP[low]
        if low.startswith(("rgb(", "rgba(")):
            return _rewrite_rgba(val)
        return val
    if isinstance(val, (list, tuple)):
        return [_map_editorial_color(v) for v in val]
    return val


def apply_editorial_theme(fig: go.Figure) -> go.Figure:
    """Return a copy of `fig` restyled with the v3.1 calm sage/stone/rust palette and Lato font.

    Preserves line dashes, marker shapes, direct labels, and annotations.
    """
    data = json.loads(pio.to_json(fig, validate=False))
    for trace in data.get("data") or []:
        if isinstance(trace.get("line"), dict) and "color" in trace["line"]:
            trace["line"]["color"] = _map_editorial_color(trace["line"]["color"])
        if isinstance(trace.get("marker"), dict):
            if "color" in trace["marker"]:
                trace["marker"]["color"] = _map_editorial_color(trace["marker"]["color"])
            if isinstance(trace["marker"].get("line"), dict) and "color" in trace["marker"]["line"]:
                trace["marker"]["line"]["color"] = _map_editorial_color(trace["marker"]["line"]["color"])
        if "fillcolor" in trace and isinstance(trace["fillcolor"], str):
            trace["fillcolor"] = _map_editorial_color(trace["fillcolor"])
        for wf_key in ("increasing", "decreasing", "totals"):
            wf_part = trace.get(wf_key)
            if isinstance(wf_part, dict) and isinstance(wf_part.get("marker"), dict) and "color" in wf_part["marker"]:
                wf_part["marker"]["color"] = _map_editorial_color(wf_part["marker"]["color"])
        if isinstance(trace.get("connector"), dict) and isinstance(trace["connector"].get("line"), dict):
            if "color" in trace["connector"]["line"]:
                trace["connector"]["line"]["color"] = _map_editorial_color(trace["connector"]["line"]["color"])
        if trace.get("type") == "heatmap":
            raw_cs = trace.get("colorscale") or []
            low_col = str(raw_cs[0][1]).lower() if raw_cs and len(raw_cs[0]) >= 2 else ""
            if low_col in ("#60a5fa", BLUE.lower()):
                # Diverging correlation heatmap: negative = Steel, zero = Stone, positive = Terracotta.
                trace["colorscale"] = [
                    [0.0, EDITORIAL_PALETTE["steel"]],
                    [0.5, EDITORIAL_PALETTE["stone"]],
                    [1.0, EDITORIAL_PALETTE["terracotta"]],
                ]
            else:
                # Signal heatmap (-1 caution -> Terracotta, 0 neutral -> Stone, +1 supportive -> Sage).
                trace["colorscale"] = [
                    [0.0, EDITORIAL_PALETTE["terracotta"]],
                    [0.5, EDITORIAL_PALETTE["stone"]],
                    [1.0, EDITORIAL_PALETTE["sage"]],
                ]
            tf = trace.get("textfont") if isinstance(trace.get("textfont"), dict) else {}
            tf["color"] = EDITORIAL_PALETTE["ink"]
            trace["textfont"] = tf
        elif isinstance(trace.get("textfont"), dict) and "color" in trace["textfont"]:
            trace["textfont"]["color"] = _map_editorial_color(trace["textfont"]["color"])

    layout = data.get("layout") or {}
    layout.pop("template", None)
    layout["paper_bgcolor"] = "rgba(0,0,0,0)"
    layout["plot_bgcolor"] = "rgba(0,0,0,0)"
    layout["font"] = {
        **(layout.get("font") or {}),
        "family": "Lato, system-ui, -apple-system, sans-serif",
        "color": EDITORIAL_PALETTE["ink"],
    }
    for k, ax in list(layout.items()):
        if isinstance(ax, dict) and (k.startswith("xaxis") or k.startswith("yaxis")):
            ax["gridcolor"] = EDITORIAL_PALETTE["rule"]
            ax["zerolinecolor"] = EDITORIAL_PALETTE["muted"]
            ax["linecolor"] = EDITORIAL_PALETTE["rule"]
            if isinstance(ax.get("title"), dict):
                ax["title"]["font"] = {**(ax["title"].get("font") or {}), "color": EDITORIAL_PALETTE["muted"]}
            elif isinstance(ax.get("title"), str):
                ax["title"] = {"text": ax["title"], "font": {"color": EDITORIAL_PALETTE["muted"]}}
    for shp in layout.get("shapes") or []:
        if isinstance(shp, dict):
            if isinstance(shp.get("line"), dict) and "color" in shp["line"]:
                shp["line"]["color"] = _map_editorial_color(shp["line"]["color"])
            if "fillcolor" in shp and isinstance(shp["fillcolor"], str):
                shp["fillcolor"] = _map_editorial_color(shp["fillcolor"])
    for ann in layout.get("annotations") or []:
        if isinstance(ann, dict):
            ann["font"] = {**(ann.get("font") or {}), "color": EDITORIAL_PALETTE["ink"]}
            if "bgcolor" in ann and isinstance(ann["bgcolor"], str):
                ann["bgcolor"] = _map_editorial_color(ann["bgcolor"])
            if "arrowcolor" in ann and isinstance(ann["arrowcolor"], str):
                ann["arrowcolor"] = _map_editorial_color(ann["arrowcolor"])
    return go.Figure(data=data.get("data"), layout=layout)


def to_json(fig: go.Figure) -> str:
    # Strip Plotly's bulky default layout.template (~7 KB/fig) and compact JSON before HTML-escaping.
    payload = json.loads(pio.to_json(fig, validate=False))
    layout = payload.get("layout")
    if isinstance(layout, dict):
        layout.pop("template", None)
    return (
        json.dumps(payload, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
