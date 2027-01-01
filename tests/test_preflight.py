import urllib.request

from market_research import preflight


def test_local_server_and_dead_links(tmp_path):
    (tmp_path / "w").mkdir()
    (tmp_path / "w/a.html").write_text("hi")
    (tmp_path / "index.html").write_text("home")
    with preflight.serve(tmp_path) as base:
        assert urllib.request.urlopen(base + "/w/a.html").read() == b"hi"
        dead = [preflight.missing_page(tmp_path, base, base + x) for x in ("/w/a.html#s", "/", "/w/a", "/w/none.html")]
        # cleanUrls is false in vercel.json, so extensionless /w/a must be flagged as missing.
        assert dead == [False, False, True, True] and not preflight.missing_page(tmp_path, base, "https://example.com/x")
