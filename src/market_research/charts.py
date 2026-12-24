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


def funding(liq: dict) -> go.Figure | None:
    """Funding plumbing chart: SOFR − IORB (hollow turn markers) + SRF accepted $B (single-row if only one exists)."""
    from plotly.subplots import make_subplots

    ser = liq.get("series") or {}
    si = ser.get("sofr_iorb") or {}
    srf = ser.get("srf") or {}
    has_si, has_srf = bool(si.get("dates")), bool(srf.get("dates"))
    if not has_si and not has_srf:
        return None
    both = has_si and has_srf
    fig = (
        make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.10, row_heights=[0.60, 0.40])
        if both else go.Figure()
    )
    if has_si:
        dates, vals, turns = si["dates"], si["values"], si.get("turns") or [None] * len(si["dates"])
        kw = {"row": 1, "col": 1} if both else {}
        fig.add_scatter(x=dates, y=vals, name="SOFR − IORB (bp)", line=dict(color=BLUE, width=2), **kw)
        turn_pts = [(d, v, t) for d, v, t in zip(dates, vals, turns) if t and v is not None]
        if turn_pts:
            fig.add_scatter(
                x=[p[0] for p in turn_pts], y=[p[1] for p in turn_pts],
                name="Turn / tax date", mode="markers",
                marker=dict(symbol="circle-open", size=8, color=ORANGE, line=dict(width=2)),
                text=[p[2] for p in turn_pts],
                hovertemplate="%{x}<br>%{y:+.1f} bp (%{text})<extra></extra>",
                **kw,
            )
        fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dot", width=1), **kw)
        fig.add_hline(y=5, line=dict(color="rgba(239,68,68,0.55)", dash="dash", width=1), **kw)
    if has_srf:
        sd, sv, st = srf["dates"], srf["accepted_b"], srf.get("turns") or [None] * len(srf["dates"])
        kw = {"row": 2, "col": 1} if both else {}
        fig.add_bar(
            x=sd, y=sv, name="SRF accepted ($B)",
            marker_color=[ORANGE if t else RED for t in st],
            customdata=[t or "regular session" for t in st],
            hovertemplate="%{x}<br>$%{y:.2f}B (%{customdata})<extra></extra>",
            **kw,
        )
        fig.add_hline(y=10, line=dict(color="rgba(239,68,68,0.45)", dash="dash", width=1), **kw)
    if both:
        fig.update_yaxes(title_text="bp", row=1, col=1)
        fig.update_yaxes(title_text="$B", row=2, col=1)
        return _base(fig, height=380, margin=dict(l=48, r=24, t=52, b=36),
                     legend=dict(orientation="h", y=1.12, x=0, bgcolor="rgba(0,0,0,0)"))
    return _base(fig, height=280, margin=dict(l=48, r=24, t=48, b=36),
                 legend=dict(orientation="h", y=1.15, x=0, bgcolor="rgba(0,0,0,0)"),
                 yaxis=dict(title="bp" if has_si else "$B"))


def reserves_gdp(liq: dict) -> go.Figure | None:
    rg = (liq.get("series") or {}).get("reserves_gdp") or {}
    if not rg.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=rg["dates"], y=rg["values"], name="Reserves / GDP (%)", line=dict(color=TEAL, width=2))
    fig.add_hline(y=10.0, line=dict(color="rgba(16,185,129,0.55)", dash="dash", width=1),
                  annotation_text="10% ample", annotation_position="top left")
    fig.add_hline(y=8.0, line=dict(color="rgba(239,68,68,0.55)", dash="dash", width=1),
                  annotation_text="8% scarce zone", annotation_position="bottom left")
    return _base(fig, height=380, showlegend=False, yaxis=dict(title="% of nominal GDP"))


def net_liquidity(liq: dict) -> go.Figure | None:
    nl = (liq.get("series") or {}).get("net_liquidity") or {}
    if not nl.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=nl["dates"], y=nl["values"], name="WALCL − WDTGAL − WLRRAL", line=dict(color=PURPLE, width=2))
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
    fig.add_scatter(x=ser["dates"], y=ser["pred_pct"], name="2010–21 model (%)", line=dict(color=BLUE, width=2, dash="dash"))
    fig.add_hline(y=0, line=dict(color="#9ca3af", dash="dash", width=1))
    end_dt = ser["dates"][-1]
    if end_dt > "2021-12-31":
        fig.add_vrect(x0="2022-01-01", x1=end_dt, fillcolor="rgba(156,163,175,0.12)", line_width=0,
                      annotation_text="Out-of-sample (2022+)", annotation_position="top left")
    return _base(fig, height=340, margin=dict(l=54, r=24, t=56, b=36), legend=dict(orientation="h", y=1.15, x=0, bgcolor="rgba(0,0,0,0)"),
                 yaxis=dict(title="6-month real-gold move, %"))


def gold_fv_level(gfv: dict) -> go.Figure | None:
    ser = gfv.get("series") or {}
    if not ser.get("dates"):
        return None
    fig = go.Figure()
    fig.add_scatter(x=ser["dates"], y=ser["actual"], name="Gold (real $/oz)", line=dict(color=ORANGE, width=2))
    fig.add_scatter(x=ser["dates"], y=ser["benchmark"], name="2010–21 benchmark", line=dict(color=BLUE, width=2, dash="dash"))
    end_dt = ser["dates"][-1]
    if end_dt > "2021-12-31":
        fig.add_vrect(x0="2022-01-01", x1=end_dt, fillcolor="rgba(156,163,175,0.12)", line_width=0,
                      annotation_text="Out-of-sample (2022+)", annotation_position="top left")
    return _base(fig, height=340, margin=dict(l=54, r=24, t=56, b=36), legend=dict(orientation="h", y=1.15, x=0, bgcolor="rgba(0,0,0,0)"),
                 yaxis=dict(title="Constant latest-$ per oz"))


def gold_dxy(gfv: dict) -> go.Figure | None:
    ser = gfv.get("series") or {}
    if not ser.get("dates"):
        return None
    # Show trailing ~4 years (208 weeks) for clean comparison alongside gold_real (2 years)
    dates = ser["dates"][-208:]
    gold_v = ser["actual"][-208:]
    dxy_v = ser["dxy"][-208:]
    fig = go.Figure()
    fig.add_scatter(x=dates, y=gold_v, name="Gold (CPI-adjusted $/oz)", line=dict(color=ORANGE, width=2))
    fig.add_scatter(x=dates, y=dxy_v, name="US Dollar Index (inverted)", yaxis="y2", line=dict(color=BLUE, width=2))
    return _base(
        fig, height=300,
        yaxis=dict(title="Constant latest-$ per oz"),
        yaxis2=dict(title="DXY (inverted)", overlaying="y", side="right", showgrid=False, autorange="reversed"),
    )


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
    liq = snapshot.get("liquidity")
    if isinstance(liq, dict):
        for name, fn in (("funding", funding), ("reserves_gdp", reserves_gdp), ("net_liquidity", net_liquidity), ("curve_2s10s", curve_2s10s)):
            f = fn(liq)
            if f is not None:
                figs[name] = f
    gfv = snapshot.get("gold_fv")
    if isinstance(gfv, dict):
        for name, fn in (("gold_fv", gold_fv), ("gold_fv_level", gold_fv_level), ("gold_dxy", gold_dxy)):
            f = fn(gfv)
            if f is not None:
                figs[name] = f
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
