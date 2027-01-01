() => {
  const faults = [];
  const add = (rule, detail) => faults.push({ rule, detail: String(detail).slice(0, 160) });
  const shown = (el) => !el.closest("details:not([open]), [hidden], [popover]") && el.getClientRects().length > 0;
  const name = (el) => el.id || el.closest("[id]")?.id || (typeof el.className === "string" ? el.className : el.className?.baseVal) || el.tagName;

  for (const g of document.querySelectorAll(".plotly-graph-div, .js-plotly-plot, [data-fig]")) {
    if (!shown(g)) continue;
    if (g.hasAttribute("data-fig") && g.querySelector(".plotly-graph-div, .js-plotly-plot")) continue;
    const marks = ".scatterlayer path.js-line, .scatterlayer .point, .barlayer .point, .waterfalllayer path, .heatmaplayer image, .pielayer path, .boxlayer path, .indicatorlayer *";
    if (!g.querySelector(marks)) add("empty chart", name(g));
  }
  for (const m of document.querySelectorAll(".mermaid")) if (shown(m) && !m.querySelector("svg")) add("diagram not drawn", name(m));
  for (const i of document.images) if (shown(i) && i.complete && !i.naturalWidth) add("missing image", i.getAttribute("src"));
  const wide = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  if (wide > 1) add("sideways scrolling", `${wide}px too wide`);
  for (const a of document.querySelectorAll('a[href^="#"]')) {
    let id = "";
    try { id = decodeURIComponent(a.getAttribute("href").slice(1)); } catch { continue; }
    if (id && !document.getElementById(id) && !document.getElementsByName(id).length) add("dead section link", `#${id}`);
  }
  for (const el of document.querySelectorAll("body *:not(script):not(style):not(noscript)")) {
    const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(" ").trim();
    if (own && shown(el) && (/^(NaN|null|undefined)$/.test(own) || /\bNaN\b|\{\{|\}\}|\{%|\[object /.test(own))) add("raw value shown", own);
  }
  for (const svg of document.querySelectorAll('figure svg, .schematic-section svg, svg[role="img"]')) {
    if (!shown(svg) || svg.closest(".js-plotly-plot")) continue;
    const frame = svg.getBoundingClientRect();
    const texts = [...svg.querySelectorAll("text")].filter((t) => t.textContent.trim())
      .map((t) => ({ t: t.textContent.trim(), r: t.getBoundingClientRect() })).filter((x) => x.r.width > 1);
    texts.forEach(({ t, r }, i) => {
      if (r.left < frame.left - 2 || r.right > frame.right + 2 || r.top < frame.top - 2 || r.bottom > frame.bottom + 2) add("text cut off", `${name(svg)}: ${t}`);
      for (const o of texts.slice(i + 1)) {
        const w = Math.min(r.right, o.r.right) - Math.max(r.left, o.r.left), h = Math.min(r.bottom, o.r.bottom) - Math.max(r.top, o.r.top);
        if (w > 0 && h > 0 && w * h > 0.2 * Math.min(r.width * r.height, o.r.width * o.r.height)) add("text overlaps", `${name(svg)}: "${t}" and "${o.t}"`);
      }
    });
  }
  return faults;
}
