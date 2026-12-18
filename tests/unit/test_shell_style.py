"""The Electron shell's strip, lock overlay and chat styling: text checks for what must not regress (no Electron)."""
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
CSP = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'self\'; script-src \'self\'">'


def read(name):
    return (APP / name).read_text(encoding="utf-8")


def test_every_handled_command_has_a_button():
    main = read("main.js")
    handled = set(re.findall(r"cmd === '(\w+)'", main))
    assert {"launch", "dock", "back", "home", "reload", "lock", "mute", "min", "close"} <= handled
    strip = set(re.findall(r'data-cmd="(\w+)"', read("index.html")))
    assert handled - {"unlock"} <= strip
    assert 'data-cmd="unlock"' in read("overlay.html")


def test_strip_script_ids_exist():
    html = read("index.html")
    for name in re.findall(r"getElementById\('(\w+)'\)", read("strip.js")):
        assert f'id="{name}"' in html, name


def test_csp_unchanged():
    assert CSP in read("index.html")
    assert CSP in read("overlay.html")


def test_no_inline_styles_or_scripts():
    for name in ("index.html", "overlay.html"):
        html = read(name)
        assert not re.search(r"\sstyle\s*=", html, re.I), name
        assert not re.search(r"<style\b", html, re.I), name
        for script in re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I):
            assert "src=" in script[0] and not script[1].strip(), name
        assert "data:" not in html and "http" not in re.sub(CSP, "", html).replace("http-equiv", ""), name


def test_no_external_resources_in_css():
    for name in ("strip.css", "overlay.css"):
        css = read(name)
        assert "url(" not in css and "@import" not in css, name


def test_chat_styling_is_called_wherever_sessions_are_filtered():
    main = read("main.js")
    assert re.search(r"^function styleChat\(chat\)", main, re.M)
    calls = [m.start() for m in re.finditer(r"^\s+filterSessions\(chat\)", main, re.M)]
    assert calls
    for pos in calls:
        assert "styleChat(chat)" in main[pos : pos + 120]


def test_chat_styling_reads_and_styles_only():
    main = read("main.js")
    body = main[main.index("function styleChat(chat)") :]
    body = body[: body.index("\n}\n\n")]
    assert "insertCSS" in body
    for banned in ("executeJavaScript", "loadURL", "cookies", "localStorage", "fetch(", ".click("):
        assert banned not in body, banned


def test_chat_styling_never_hides_the_work_area():
    main = read("main.js")
    body = main[main.index("function styleChat(chat)") :]
    for kept in ("textarea", "contenteditable", "form", "dialog", "main", "composer", "stop"):
        hides = re.findall(r"([^{}]*)\{[^}]*display:\s*none", body)
        assert not any(kept in h.lower() for h in hides), kept


def test_strip_height_matches_css():
    main = read("main.js")
    height = int(re.search(r"^const STRIP = (\d+)", main, re.M).group(1))
    css = read("strip.css")
    assert re.search(rf"#strip\s*\{{[^}}]*height:\s*{height}px", css)
