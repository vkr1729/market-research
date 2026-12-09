"""Plotly figure builders. Figures are serialised to JSON and drawn client-side by plotly.js,
which recolours fonts/grids from the page's CSS tokens so they follow light/dark theme."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

PLOTLYJS_VERSION = "4.1.1"
PLOTLYJS_URL = f"https://cdn.jsdelivr.net/npm/plotly.js-dist-min@{PLOTLYJS_VERSION}/plotly.min.js"
PLOTLYJS_SRI = "sha384-AFNp2MtSm5/oZbEs/J19F/Ah57MEiVsoed8nE3fq2Wnccdl1u/EkyJ9XKKU8rt7+"

BLUE, ORANGE, GREEN, RED, PURPLE, TEAL = "#3b82f6", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#14b8a6"
PALETTE = [BLUE, ORANGE, GREEN, PURPLE, RED, TEAL]


def _base(fig: go.Figure, height: int = 300, **overrides) -> go.Figure:
    layout = dict(
        height=height,
        margin=dict(l=48, r=48, t=28, b=36),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", y=1.12, x=0, bgcolor="rgba(0,0,0,0)"),
        hovermode="x unified",
        font=dict(family="system-ui, -apple-system, Segoe UI, Roboto, sans-serif", size=12),
    )
    fig.update_layout(**(layout | overrides))
    return fig


def _window(weekly: pd.DataFrame, cols: list[str], weeks: int) -> pd.DataFrame:
    cols = [c for c in cols if c in weekly and weekly[c].notna().any()]
    return weekly[cols].dropna(how="all").tail(weeks)


def rebased(weekly: pd.DataFrame, cols: list[str], labels: dict[str, str], weeks: int = 53) -> go.Figure:
    df = _window(weekly, cols, weeks).ffill()
    fig = go.Figure()
    for i, col in enumerate(df):
        s = df[col].dropna()
        if s.empty:
            continue
        fig.add_scatter(x=s.index, y=s / s.iloc[0] * 100, name=labels.get(col, col), line=dict(color=PALETTE[i % 6], width=2))
    return _base(fig, yaxis=dict(title="Rebased = 100"))


def bar_1w(rows: list[dict], group: str) -> go.Figure:
    rows = sorted((r for r in rows if r["group"] == group and r["chg_1w"] is not None), key=lambda r: r["chg_1w"])
    fig = go.Figure(go.Bar(
        x=[r["chg_1w"] for r in rows],
        y=[r["label"] for r in rows],
        orientation="h",
        marker_color=[GREEN if r["chg_1w"] >= 0 else RED for r in rows],
        text=[f"{r['chg_1w']:+.2f}%" for r in rows],
        textposition="outside",
        cliponaxis=False,
    ))
    return _base(fig, height=max(240, 30 * len(rows) + 50), margin=dict(l=170, r=56, t=12, b=32), hovermode=False,
                 xaxis=dict(title="1-week change, %", zeroline=True))


SETUP_COLORS = {"Breaking out": GREEN, "Coiled near highs": TEAL, "Basing, RS turning up": BLUE,
                "Coiled near lows": ORANGE, "Uptrend": PURPLE, "Breaking down": RED}


def rotation(rows: list[dict], keys: list[str]) -> go.Figure:
    """Relative-rotation style map: 13-week vs 4-week return relative to the S&P 500."""
    by_key = {r["key"]: r for r in rows}
    pts = [r for k in keys if (r := by_key.get(k)) and r.get("rs_13w") is not None and r.get("rs_4w") is not None]
    fig = go.Figure()
    for setup in dict.fromkeys(r["setup"] for r in pts):
        grp = [r for r in pts if r["setup"] == setup]
        fig.add_scatter(
            x=[r["rs_13w"] for r in grp], y=[r["rs_4w"] for r in grp], mode="markers+text", name=setup,
            text=[r["symbol"] for r in grp], textposition="top center", textfont=dict(size=10),
            marker=dict(size=10, color=SETUP_COLORS.get(setup, "#9ca3af")),
            customdata=[[r["label"], r.get("range_pctile") if r.get("range_pctile") is not None else float("nan")] for r in grp],
            hovertemplate="%{customdata[0]}<br>13w vs SPX %{x:+.1f} pts<br>4w vs SPX %{y:+.1f} pts"
                          "<br>50d range tightness pctile %{customdata[1]:.0f}<extra></extra>",
        )
    for x, y, txt, anchor in ((1, 1, "Leading", ("right", "top")), (1, 0, "Weakening", ("right", "bottom")),
                              (0, 0, "Lagging", ("left", "bottom")), (0, 1, "Improving", ("left", "top"))):
        fig.add_annotation(xref="paper", yref="paper", x=x, y=y, text=txt, showarrow=False,
                           xanchor=anchor[0], yanchor=anchor[1], font=dict(size=11), opacity=0.6)
    return _base(fig, height=460, hovermode="closest",
                 legend=dict(orientation="h", y=-0.18, x=0, bgcolor="rgba(0,0,0,0)"),
                 margin=dict(l=48, r=20, t=20, b=90),
                 xaxis=dict(title="13-week return vs S&P 500, % pts", zeroline=True),
                 yaxis=dict(title="4-week return vs S&P 500, % pts", zeroline=True))


def dual_axis(weekly: pd.DataFrame, left: str, right: str, labels: dict[str, str], weeks: int = 105,
              left_title: str = "", right_title: str = "", invert_right: bool = False) -> go.Figure:
    df = _window(weekly, [left, right], weeks)
    fig = go.Figure()
    if left in df:
        fig.add_scatter(x=df.index, y=df[left], name=labels.get(left, left), line=dict(color=ORANGE, width=2))
    if right in df:
        fig.add_scatter(x=df.index, y=df[right], name=labels.get(right, right) + (" (inverted)" if invert_right else ""),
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
    fig = go.Figure()
    styles = {"Now": (BLUE, 3, "solid"), "1W ago": (ORANGE, 2, "dot"), "1M ago": (GREEN, 2, "dash"), "1Y ago": (PURPLE, 2, "dashdot")}
    x = [lbl.replace("-year", "Y").replace("-month", "M") for lbl in snapshot_curve["labels"]]
    for name, values in snapshot_curve["series"].items():
        color, width, dash = styles.get(name, (TEAL, 2, "solid"))
        fig.add_scatter(x=x, y=values, name=name, mode="lines+markers", line=dict(color=color, width=width, dash=dash))
    return _base(fig, hovermode="x", yaxis=dict(title="Yield, %"), xaxis=dict(type="category"))


def decomp_10y(decomp: dict) -> go.Figure:
    names = ["Nominal 10y", "Real yield (TIPS)", "Breakeven inflation"]
    vals = [decomp.get("nominal_bp"), decomp.get("real_bp"), decomp.get("breakeven_bp")]
    fig = go.Figure(go.Bar(
        x=names, y=vals, marker_color=[BLUE, PURPLE, ORANGE],
        text=[f"{v:+.0f} bp" if v is not None and not pd.isna(v) else "n/a" for v in vals],
        textposition="outside", cliponaxis=False,
    ))
    return _base(fig, height=260, hovermode=False, showlegend=False, yaxis=dict(title="1-week change, bp", zeroline=True))


def credit(weekly: pd.DataFrame, labels: dict[str, str]) -> go.Figure:
    df = _window(weekly, ["ig_oas", "hy_oas"], 105) * 100
    fig = go.Figure()
    if "ig_oas" in df:
        fig.add_scatter(x=df.index, y=df["ig_oas"], name=labels.get("ig_oas", "IG OAS"), line=dict(color=BLUE, width=2))
    if "hy_oas" in df:
        fig.add_scatter(x=df.index, y=df["hy_oas"], name=labels.get("hy_oas", "HY OAS"), yaxis="y2", line=dict(color=RED, width=2))
    return _base(fig, yaxis=dict(title="IG OAS, bp"), yaxis2=dict(title="HY OAS, bp", overlaying="y", side="right", showgrid=False))


def correlation(corr: dict, labels: dict[str, str]) -> go.Figure:
    names = [labels.get(k, k).split(" (")[0] for k in corr["keys"]]
    fig = go.Figure(go.Heatmap(
        z=corr["matrix"], x=names, y=names, zmin=-1, zmax=1,
        colorscale=[[0, "#2563eb"], [0.5, "#e5e7eb"], [1, "#dc2626"]],
        texttemplate="%{z:.2f}", textfont=dict(size=10, color="#111827"),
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
    return _base(fig, hovermode="x", yaxis=dict(title="Implied avg. fed funds, %"), xaxis=dict(type="category"))


def regime_history(hist: list[dict]) -> go.Figure:
    x = [h["week_end"] for h in hist]
    scores = [h["score"] for h in hist]
    fig = go.Figure()
    fig.add_bar(x=x, y=scores, name="Regime score", marker_color=[GREEN if s >= 3 else RED if s <= -3 else "#9ca3af"
                                                                  for s in scores], opacity=0.8)
    fig.add_scatter(x=x, y=[h.get("spx") for h in hist], name="S&P 500", yaxis="y2", line=dict(color=BLUE, width=2))
    return _base(fig, yaxis=dict(title="Score (−8…+8)", range=[-8.5, 8.5], zeroline=True),
                 yaxis2=dict(title="S&P 500", overlaying="y", side="right", showgrid=False), bargap=0.15)


def cot_line(pos: dict) -> go.Figure:
    s = pos["series"]
    fig = go.Figure()
    fig.add_scatter(x=s["dates"], y=s["values"], name=pos["label"], line=dict(color=ORANGE, width=2), fill="tozeroy",
                    fillcolor="rgba(245,158,11,0.12)")
    return _base(fig, height=260, showlegend=False, yaxis=dict(title="Net position, % of open interest", zeroline=True))


def recent_annotated(rd: dict, keys: list[str], labels: dict[str, str], events: list[dict]) -> go.Figure:
    """Last ~6 weeks daily, rebased to the first day, with dated story events marked."""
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
        fig.add_scatter(x=df.index, y=df[k], name=labels.get(k, k), line=dict(color=PALETTE[i % 6], width=2))
    return _base(fig, yaxis=dict(title=title), showlegend=len(df.columns) > 1)


def build_all(snapshot: dict, weekly: pd.DataFrame, events: list[dict] | None = None) -> dict[str, go.Figure]:
    labels = {r["key"]: r["label"] for r in snapshot["instruments"]}
    figs = {
        "week_context": recent_annotated(snapshot.get("recent_daily", {}), ["spx", "ndx", "gold", "gdx", "nifty"],
                                         labels, events or []),
        "equities": rebased(weekly, ["spx", "ndx", "rut", "nifty", "sx5e", "n225"], labels),
        "breadth": single_line(weekly, "rsp_spy", labels, title="RSP / SPY x100 (rising = broader market)"),
        "tech_1w": bar_1w(snapshot["instruments"], "megacap_tech"),
        "tech_1y": rebased(weekly, ["nvda", "msft", "aapl", "googl", "amzn", "meta"], labels),
        "rotation": rotation(snapshot["instruments"], snapshot.get("screen", [])),
        "miners": rebased(weekly, ["gdx", "gdxj", "gold"], labels),
        "gdx_gold": single_line(weekly, "gdx_gold", labels, title="GDX / gold x1000"),
        "gold_real": dual_axis(weekly, "gold", "real10", labels, left_title="Gold, $/oz",
                               right_title="10y real yield, %", invert_right=True),
        "gold_silver": single_line(weekly, "gold_silver", labels, title="Ratio"),
        "copper_gold": dual_axis(weekly, "copper_gold", "ust10", labels, left_title="Copper/gold x1000",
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
    for pos in snapshot.get("positioning", []):
        figs["cot_" + pos["key"]] = cot_line(pos)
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


def to_json(fig: go.Figure) -> str:
    # Escape HTML-significant characters so labels can never break out of <script type="application/json">.
    return (
        pio.to_json(fig, validate=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
