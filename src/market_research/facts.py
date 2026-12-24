"""`mr facts`: a compact, citation-ready text sheet of a week's numbers (for writers and agents)."""

from __future__ import annotations


def _f(v, fmt="{:+.2f}", none="–"):
    return none if v is None else fmt.format(v)


def chg(v, unit):
    if v is None:
        return "–"
    return f"{v:+.2f}%" if unit == "price" else f"{v:+.0f}bp"


def level(r):
    v = r.get("last")
    if v is None:
        return "–"
    return {"yield": f"{v:.2f}%", "spread": f"{v * 100:.0f}bp"}.get(r["unit"], f"{v:,.2f}")


def facts_text(s: dict) -> str:
    out = [f"# FACTS {s['week']} (week ending {s['asof']}) — quote numbers exactly as written here",
           "units: prices change in %, yields/spreads change in bp; 'P'=preliminary Treasury.gov value",
           "[keys] in brackets are for watch.json, map.json and chart shortcodes ONLY — in the story write plain names "
           "('the 2-year yield', 'Nasdaq 100') and never use backticks",
           ""]
    groups: dict[str, list] = {}
    for r in s["instruments"]:
        groups.setdefault(r["group"], []).append(r)
    order = s["groups"]["order"] + [g for g in groups if g not in s["groups"]["order"]]
    for g in order:
        if g not in groups:
            continue
        out.append(f"## {s['groups']['labels'].get(g, g)}")
        for r in groups[g]:
            bits = [f"{r['label']} [{r['key']}]", f"last {level(r)}{' P' if r.get('prelim') else ''}",
                    f"1W {chg(r.get('chg_1w'), r['unit'])}", f"z {_f(r.get('z_1w'), '{:+.1f}')}",
                    f"1M {chg(r.get('chg_1m'), r['unit'])}", f"YTD {chg(r.get('chg_ytd'), r['unit'])}",
                    f"1Y {chg(r.get('chg_1y'), r['unit'])}", f"vs52wHi {chg(r.get('from_hi'), r['unit'])}"]
            if r.get("vs_200d") is not None:
                bits += [f"vs50d {_f(r.get('vs_50d'), '{:+.1f}%')} (50d {_f(r.get('sma50'), '{:,.2f}')})",
                         f"vs200d {_f(r.get('vs_200d'), '{:+.1f}%')} (200d {_f(r.get('sma200'), '{:,.2f}')})",
                         f"RSI {_f(r.get('rsi14'), '{:.0f}')}"]
            if r.get("setup"):
                bits += [f"setup {r['setup']}", f"range {_f(r.get('range_lo'), '{:,.2f}')}–{_f(r.get('range_hi'), '{:,.2f}')}",
                         f"tightness pctile {_f(r.get('range_pctile'), '{:.0f}')}", f"RS13w {_f(r.get('rs_13w'), '{:+.1f}')}",
                         f"RS4w {_f(r.get('rs_4w'), '{:+.1f}')}"]
                if r.get("quadrant") and r["quadrant"] != "n/a":
                    bits.append(r["quadrant"])
            if r["last_date"] != s["asof"]:
                bits.append(f"last print {r['last_date']}")
            out.append("- " + " | ".join(bits))
        out.append("")

    reg = s.get("regime") or {}
    out.append(f"## Regime: {reg.get('label')} score {reg.get('score')} (of ±{reg.get('max')})")
    for g in reg.get("signals", []):
        out.append(f"- {g['name']}: {g['status']} — {g['reading']} | flips if: {g['flip']}")
    if s.get("regime_flips"):
        out.append("- flipped vs last week: " + ", ".join(f"{f['name']} {f['from']}→{f['to']}" for f in s["regime_flips"]))
    hist = s.get("regime_history") or []
    if hist:
        out.append("- score history (last 8 weeks): " + ", ".join(f"{h['week_end'][5:]} {h['score']:+d}" for h in hist[-8:]))
    out.append("")

    d = s.get("decomp_10y", {})
    out.append(f"## 10y decomposition (1W): nominal {chg(d.get('nominal_bp'), 'yield')} = real {chg(d.get('real_bp'), 'yield')}"
               f" + breakeven {chg(d.get('breakeven_bp'), 'yield')}")
    c = s.get("curve", {})
    if c:
        out.append("## Curve (tenor: now / 1W ago / 1M ago / 1Y ago)")
        for i, lbl in enumerate(c.get("labels", [])):
            out.append(f"- {lbl}: " + " / ".join(_f(c['series'][k][i], '{:.2f}') for k in c["series"]))
    out.append("")

    fp = s.get("fed_path")
    if fp:
        out.append(f"## Fed path (fed funds futures, monthly avg implied rate; EFFR {_f(fp.get('effr'), '{:.2f}')}%)")
        for i, m in enumerate(fp["labels"]):
            out.append(f"- {m}: {_f(fp['series']['now'][i], '{:.3f}')}% | hikes vs EFFR {_f(fp['hikes_priced'][i], '{:+.2f}')}"
                       f" | 1W change {_f(fp['chg_1w_bp'][i], '{:+.1f}')}bp")
        out.append("")
    if s.get("macro"):
        out.append("## Macro pulse (FRED)")
        for m in s["macro"]:
            dg = m.get("digits", 1)
            out.append(f"- {m['label']}: {m['last']:.{dg}f} ({m['period']}), prior {m['prev']:.{dg}f}, 12-print avg {m['avg_12']:.{dg}f}")
        out.append("")
    if s.get("positioning"):
        out.append("## Positioning (CFTC)")
        for p in s["positioning"]:
            out.append(f"- {p['label']}: {p['net_pct_oi']:+.1f}% of OI ({p['chg_1w_pct_oi']:+.1f} pts w/w), "
                       f"3y percentile {p['pctile_3y']:.0f}, as of {p['date']}")
        out.append("")
    liq = s.get("liquidity")
    if isinstance(liq, dict):
        missing = liq.get("missing") or []
        unavail_n = liq.get("unavailable") or len(missing)
        miss_txt = (f"; {unavail_n} unavailable" + (f" ({', '.join(missing)})" if missing else "")) if unavail_n else ""
        if liq.get("score") is not None:
            sc_txt = f"score {liq['score']:+d} of ±{liq['max']}{miss_txt}"
        else:
            sc_txt = f"{liq.get('available', 0)}/4 available{miss_txt}"
        cr = liq.get("curve_regime") or {}
        cr_txt = f" | Curve: {cr['label']} ({_f(cr.get('spread_bp'), '{:.0f}')}bp, 3M {_f(cr.get('d3m_bp'), '{:+.0f}')}bp)" if cr else ""
        out.append(f"## Liquidity & funding: {liq.get('label')} ({sc_txt}){cr_txt}")
        out.append("(Non-instrument metrics — do NOT use these names as watch.json/map.json keys; only real [keys] above are valid.)")
        for g in liq.get("signals", []):
            turn_txt = f" ({g['turn']})" if g.get("turn") else ""
            out.append(f"- {g['name']}: {g['status']} — {g['reading']}{turn_txt}")
        h8 = liq.get("history_8w") or []
        if any(h.get("score") is not None for h in h8):
            out.append("- 8w score path: " + ", ".join(
                f"{h['week_end'][5:]} {h['score']:+d}" if h.get("score") is not None else f"{h['week_end'][5:]} n/a" for h in h8))
        out.append("")
    gfv = s.get("gold_fv")
    if isinstance(gfv, dict):
        lf = gfv.get("level_fit") or {}
        out.append(f"## Gold macro benchmark (2010–2021 real-price OLS, CPI through {gfv.get('cpi_date')})")
        c26 = gfv.get("chg26w_fit")
        if c26:
            out.append(f"- Δ26w check (R² {_f(c26.get('r2'), '{:.2f}')}, OOS RMSE {_f(c26.get('oos_rmse_pct'), '{:.1f}')}%):"
                       f" actual {_f(c26.get('actual_26w_pct'), '{:+.2f}')}%"
                       f" vs model {_f(c26.get('pred_26w_pct'), '{:+.2f}')}% (residual {_f(c26.get('residual_26w_pct'), '{:+.2f}')}%)")
        ood = (f" [OUT OF DOMAIN: real 10Y {_f(lf.get('current_real10'), '{:.2f}')}% outside 2010–2021 range "
               f"{_f(lf.get('train_real10_min'), '{:.2f}')}%..{_f(lf.get('train_real10_max'), '{:.2f}')}%]"
               if lf.get("out_of_domain") else "")
        out.append(f"- Constant-$ gold ${_f(lf.get('current_actual_real'), '{:,.0f}')} vs benchmark ${_f(lf.get('current_benchmark'), '{:,.0f}')}"
                   f" | residual {_f(lf.get('residual_pct'), '{:+.2f}')}% (R² {_f(lf.get('r2'), '{:.2f}')}, ρ₁ {_f(lf.get('rho1'), '{:.2f}')},"
                   f" in-sample autocorr. SD {_f(lf.get('resid_sd_pct'), '{:.1f}')}%, OOS RMSE {_f(lf.get('oos_rmse_pct'), '{:.1f}')}%){ood}")
        ginr = gfv.get("gold_inr")
        if ginr:
            out.append(f"- Gold in INR: 1W {_f(ginr.get('inr_1w'), '{:+.2f}')}% (USD {_f(ginr.get('usd_1w'), '{:+.2f}')}%)"
                       f" | YTD {_f(ginr.get('inr_ytd'), '{:+.2f}')}% (USD {_f(ginr.get('usd_ytd'), '{:+.2f}')}%)")
        out.append("")
    dv = s.get("diversification") or {}
    if dv.get("rows"):
        out.append("## Diversification lens (52w weekly corr vs " + ", ".join(dv["base_labels"]) + ")")
        for r in dv["rows"]:
            cs = ", ".join(f"{b}:{_f(r['corr'].get(b), '{:.2f}')}" for b in dv["base"])
            out.append(f"- {r['label']}: corr {cs} | vol {_f(r['vol_ann'], '{:.1f}')}% | maxDD2y {_f(r['max_dd_2y'], '{:.1f}')}%"
                       f" | from 2y peak {_f(r['from_peak_2y'], '{:+.1f}')}% | 1Y {_f(r['ret_1y'], '{:+.1f}')}%")
        out.append("")
    if s.get("miners_beta"):
        out.append("## Miner beta to gold (52w): " + ", ".join(f"{k} {v:.2f}x" for k, v in s["miners_beta"].items() if v is not None))
    b = s.get("breadth", {})
    out.append(f"## Sector breadth: {b.get('sectors_up')} of {b.get('sectors_total')} sectors up on the week")
    out.append("## Notable (|z|>=2): " + ", ".join(s.get("notable", [])))
    out.append("## Surprises (top |z| outside sectors): " + ", ".join(s.get("surprises", [])))
    out.append("")
    out.append("## Day by day")
    for dd in s.get("week_days", []):
        if not dd.get("open"):
            out.append(f"- {dd['dow']} {dd['date']}: closed")
            continue
        out.append(f"- {dd['dow']} {dd['date']}: S&P {_f(dd.get('spx'), '{:+.2f}%')}, NDX {_f(dd.get('ndx'), '{:+.2f}%')}, "
                   f"10y {_f(dd.get('ust10'), '{:+.0f}bp')}, gold {_f(dd.get('gold'), '{:+.2f}%')}, VIX {_f(dd.get('vix'), '{:.1f}')}")
    sc = (s.get("watch_scorecard") or {}).get("items", [])
    if sc:
        out.append("")
        out.append(f"## Last week's watch-list ({s['watch_scorecard'].get('week')}) results")
        for w in sc:
            unit = w.get("unit", "price")
            fmt_lvl = "{:,.2f}" if unit == "price" else ("{:.2f}%" if unit == "yield" else "{:.0f}bp")
            lvl_s = _f(w.get("level"), fmt_lvl) if isinstance(w.get("level"), (int, float)) else str(w.get("level"))
            out.append(f"- {w['label']}: {w['result']} (level {lvl_s}, week close {_f(w.get('close'), fmt_lvl)}, "
                       f"extreme {_f(w.get('extreme'), fmt_lvl)})")
    if s.get("warnings"):
        out.append("")
        out.append("## Data warnings")
        out += [f"- {w}" for w in s["warnings"]]
    return "\n".join(out)
