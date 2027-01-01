"""Open the built site in a real browser and list every fault a reader would see."""

from __future__ import annotations

import functools
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

WIDTHS = (1280, 390)
CHECK = Path(__file__).with_name("preflight.js")


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        pass


@contextmanager
def serve(folder: Path) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def missing_page(site: Path, base: str, href: str) -> bool:
    """True when a link to our own site has no file behind it. Links to other sites are not checked here."""
    if not href.startswith(base + "/"):
        return False
    site_root = site.resolve()
    target = (site_root / unquote(urlsplit(href).path).lstrip("/")).resolve()
    try:
        target.relative_to(site_root)
    except ValueError:
        return True
    return not (target.is_file() or (target / "index.html").is_file())


def check_site(site: Path, pages: list[str], shots: Path) -> dict[str, list[str]]:
    """{page: [fault, ...]}, with an empty list for a clean page. `pages` are paths such as '2026-W53/rates.html'."""
    from playwright.sync_api import Error, sync_playwright

    found: dict[str, list[str]] = {p: [] for p in pages}
    shots.mkdir(parents=True, exist_ok=True)
    with serve(site) as base, sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in WIDTHS:
            tab = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce").new_page()
            page_faults: list[str] = []
            tab.on("console", lambda m, f=page_faults: (
                f.append(f"console: {m.text[:160]}")
                if m.type == "error" and "Failed to load resource" not in m.text
                else None
            ))
            tab.on("pageerror", lambda e, f=page_faults: f.append(f"script error: {str(e)[:160]}"))
            tab.on("requestfailed", lambda r, f=page_faults: f.append(f"{'outside' if not r.url.startswith(base) else 'own'} file failed: {r.url[:160]}"))
            tab.on("response", lambda r, f=page_faults: (
                f.append(f"{'outside' if not r.url.startswith(base) else 'own'} file failed ({r.status}): {r.url[:160]}")
                if r.status >= 400 and not r.url.endswith("/favicon.ico")
                else None
            ))
            for page in pages:
                for _attempt in range(3):
                    page_faults.clear()
                    try:
                        tab.goto(f"{base}/{page}", wait_until="networkidle", timeout=45_000)
                        tab.evaluate("window.scrollTo(0, document.body.scrollHeight)")  # charts that draw when scrolled to
                        tab.wait_for_timeout(800)
                        page_faults += [f"{x['rule']}: {x['detail']}" for x in tab.evaluate(CHECK.read_text(encoding="utf-8"))]
                        links = tab.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
                        page_faults += [f"dead link: {h}" for h in sorted(set(links)) if missing_page(site, base, h)]
                    except Error as exc:
                        page_faults.append(f"page did not load: {str(exc)[:160]}")
                    if not any("outside file failed" in f or "did not load" in f for f in page_faults):
                        break  # only trouble on the network is worth another try
                tab.screenshot(path=str(shots / f"{page.replace('/', '_')}-{width}.png"), full_page=True)
                found[page] += [f"{width}px: {f}" for f in dict.fromkeys(page_faults)]
        browser.close()
    return found
