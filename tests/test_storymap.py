"""Story maps: map.json validation, Mermaid source generation, chain fallback and page wiring."""

import copy
import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from market_research import render, storymap

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"
START, END = pd.Timestamp("2026-11-23"), pd.Timestamp("2026-11-27")
FEATURED = ["gold", "gdx", "spx", "nifty", "googl"]


@pytest.fixture()
def smap_data(sample_w48, sample_bench):
    snap = json.loads((sample_w48 / "snapshot.json").read_text())
    by_key = {r["key"]: r for r in snap["instruments"]}
    smap = json.loads((sample_bench / "map.json").read_text())
    return by_key, smap


def test_benchmark_map_is_valid(smap_data):
    by_key, smap = smap_data
    errors, warnings = storymap.validate(smap, by_key, START, END, "weekly", FEATURED)
    assert errors == [] and warnings == []


@pytest.mark.parametrize("mutate, needle", [
    (lambda m: m["causal"]["nodes"].append({"id": "Bad Id", "type": "asset", "key": "spx", "label": "x y"}), "id must be lowercase"),
    (lambda m: m["causal"]["nodes"].append({"id": "end", "type": "channel", "label": "Reserved"}), "reserved Mermaid keyword"),
    (lambda m: m["causal"]["nodes"][7].update(key="sp500"), "asset needs a 'key'"),
    (lambda m: m["causal"]["edges"].append({"from": "pce", "to": "nowhere"}), "both ends must be node ids"),
    (lambda m: m["causal"]["nodes"][0].update(source="https://vertexaisearch.cloud.google.com/grounding-api-redirect/x"), "grounding redirect"),
    (lambda m: m["causal"]["nodes"][0].update(date="2026-02-31"), "invalid ISO date"),
    (lambda m: m["causal"]["nodes"][3].update(label=None), "label must be 2–40"),
    (lambda m: m["causal"]["nodes"][2].pop("date"), "ISO 'date'"),
    (lambda m: m["mindmap"]["branches"].pop(), "'Your holdings' branch"),
    (lambda m: m["causal"]["nodes"].append({"id": "lonely", "type": "channel", "label": "Alone"}), "has no edges"),
])
def test_validation_catches_mistakes(smap_data, mutate, needle):
    by_key, smap = smap_data
    m = copy.deepcopy(smap)
    mutate(m)
    errors, _ = storymap.validate(m, by_key, START, END, "weekly", FEATURED)
    assert any(needle in e for e in errors), errors


def test_holdings_must_appear_in_graph(smap_data):
    by_key, smap = smap_data
    m = copy.deepcopy(smap)
    m["causal"]["nodes"] = [n for n in m["causal"]["nodes"] if n.get("key") not in ("spx", "gold", "googl")]
    errors, _ = storymap.validate(m, by_key, START, END, "weekly", FEATURED)
    assert any("reader's holdings" in e for e in errors)


def test_causal_source_fills_moves_and_colours(smap_data):
    by_key, smap = smap_data
    src = storymap.causal_source(smap["causal"], by_key, "chg_1w")
    assert src.startswith("flowchart LR") and "classDef event" in src
    gold = by_key["gold"]["chg_1w"]
    assert f"{gold:+.2f}%".replace("-", "−") in src
    assert 'nvda_news(["Nov 23 · Chip demand guidance raised"]):::event' in src
    assert 'pce -->|"sticky inflation"| hikes' in src
    assert ':::up' in src or ':::down' in src


def test_labels_are_sanitised():
    mm = {"center": 'Fed (still) "hiking" [x]', "branches": [{"label": "A:::b", "items": ["x {y} `z` %%dir"]}]}
    src = storymap.mindmap_source(mm)
    assert "root((Fed still hiking x))" in src and "::" not in src.split("\n", 2)[2] and "`" not in src and "%%" not in src
    c = {"nodes": [{"id": "a", "type": "channel", "label": 'say "hi"\n%%{init}%% \\ <b>'}, {"id": "b", "type": "channel", "label": "   "}],
         "edges": [{"from": "a", "to": "b"}, {"from": "a", "to": "zzz"}]}
    out = storymap.causal_source(c, {})
    assert "say 'hi' %{init}% b" in out and "zzz" not in out and "\n%%" not in out and 'b{{"–"}}' in out
    assert storymap.event_sources({"nodes": [{"type": "event", "date": "2026-11-23", "label": "bad", "source": "javascript:alert(1)"}]}) == []


def test_chains_fallback_merges_shared_steps():
    raw = "- Hot PCE → hikes priced → **gold** capped\n- Strong jobs → hikes priced → dollar up\n"
    c = storymap.from_chains(raw)
    labels = [n["label"] for n in c["nodes"]]
    assert labels.count("hikes priced") == 1 and len(c["edges"]) == 4
    assert "gold capped" in labels


def test_page_embeds_diagrams(tmp_path, sample_w48, sample_bench):
    wk = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, wk, ignore=shutil.ignore_patterns("*.html"))
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, wk / f)
    render.render_week(wk, TEMPLATES)
    dash, art = (wk / "dashboard.html").read_text(), (wk / "artifact.html").read_text()
    assert dash.count('<pre class="mermaid">') == 2 and render.MERMAID_URL in dash
    assert art.count('<pre class="mermaid">') == 2 and render.MERMAID_URL not in art  # artifacts render natively
    assert "flowchart LR" in dash and "mindmap" in dash and "The chains in words" in dash
    (wk / "map.json").unlink()  # older weeks: the Transmission chains become the graph
    render.render_week(wk, TEMPLATES)
    dash = (wk / "dashboard.html").read_text()
    assert dash.count('<pre class="mermaid">') == 1 and "The Transmission chains as a graph" in dash
