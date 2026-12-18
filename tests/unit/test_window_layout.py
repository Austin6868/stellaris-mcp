"""tools/window_layout.py: the pure geometry and settings-text helpers behind `launch_game.py --layout`."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))

import window_layout as WL  # noqa: E402

SETTINGS = ('language="l_english"\r\ngraphics=\r\n{\r\n\tsize=\r\n\t{\r\n\t\tx=3440\r\n\t\ty=1440\r\n\t}\r\n\r\n'
            '\tgui_scale=1.000000\r\n\tfullScreen=no\r\n\tborderless=yes\r\n\tdisplay_index=0\r\n}\r\n'
            'last_x=17\r\n')
PDX = ('"display_mode"=\n{\n\tvalue="borderless_fullscreen"\n\tversion=0\n}\n'
       '"fullscreen_resolution"=\n{\n\tvalue="3440x1440"\n\tversion=0\n}\n'
       '"windowed_resolution"=\n{\n\tvalue="3440x1440"\n\tversion=0\n}\n')


def test_split_work_area():
    game, chat = WL.split_work_area((0, 0, 3440, 1392))
    assert game == (0, 0, 2000, 1392) and chat == (2000, 0, 3440, 1392)
    game, chat = WL.split_work_area((0, 0, 3440, 1392), 1200)
    assert game[2] == chat[0] == 2240
    with pytest.raises(ValueError):                       # nothing sensible left for the game
        WL.split_work_area((0, 0, 1920, 1040), 1440)
    with pytest.raises(ValueError):
        WL.split_work_area((0, 0, 3440, 1392), 100)


def test_chat_rect_follows_the_game_size():
    work = (0, 0, 3440, 1392)
    assert WL.chat_rect_for(work, (2000, 1392)) == (2000, 0, 3440, 1392)
    assert WL.chat_rect_for(work, (3440, 1440)) is None   # full-screen game: the chat app is left alone
    assert WL.chat_rect_for(work, (3200, 1392)) is None


def test_settings_txt_roundtrip():
    assert WL.read_settings_size(SETTINGS) == (3440, 1440)
    out = WL.set_settings_txt(SETTINGS, 2000, 1392, windowed=True)
    assert WL.read_settings_size(out) == (2000, 1392)
    assert 'fullScreen=no' in out and 'borderless=no' in out
    assert 'last_x=17' in out and out.count('\r\n') == SETTINGS.count('\r\n')   # nothing else touched
    back = WL.set_settings_txt(out, 3440, 1440, windowed=False)
    assert back == SETTINGS
    with pytest.raises(ValueError):
        WL.set_settings_txt('graphics={ }', 1, 1, True)


def test_pdx_settings():
    out = WL.set_pdx_settings(PDX, 2000, 1392, windowed=True)
    assert 'value="windowed"' in out and out.count('value="2000x1392"') == 1
    assert '"fullscreen_resolution"=\n{\n\tvalue="3440x1440"' in out    # the full-screen size is kept
    assert WL.set_pdx_settings(out, 3440, 1440, windowed=False) == PDX
    with pytest.raises(ValueError):
        WL.set_pdx_setting(PDX, 'no_such_key', 'x')


def test_apply_display_settings_writes_both_files(tmp_path):
    (tmp_path / 'settings.txt').write_bytes(SETTINGS.encode())
    (tmp_path / 'pdx_settings.txt').write_bytes(PDX.encode())
    assert WL.apply_display_settings(tmp_path, 2000, 1392, True) is True
    assert WL.current_game_size(tmp_path) == (2000, 1392)
    assert b'\r\n\tborderless=no\r\n' in (tmp_path / 'settings.txt').read_bytes()   # CRLF preserved
    assert WL.apply_display_settings(tmp_path, 2000, 1392, True) is False           # idempotent


def test_dock_mode():
    assert WL.dock_mode(chat_visible=True, chat_minimised=False) == 'docked'
    assert WL.dock_mode(chat_visible=True, chat_minimised=True) == 'hidden'
    assert WL.dock_mode(chat_visible=False, chat_minimised=False) == 'free'


GAME, CHAT = (0, 0, 2000, 1392), (2000, 0, 3440, 1392)


def test_game_follows_the_chat_window():
    f = lambda old, new, g=GAME: WL.follow_left(old, new, g, WL.MIN_GAME_WIDTH, WL.MIN_GAME_HEIGHT)  # noqa: E731
    assert f(CHAT, CHAT) == GAME
    # chat moved: the game keeps its size and stays glued to the chat's left edge, tops aligned
    assert f(CHAT, (2300, 40, 3740, 1432)) == (300, 40, 2300, 1432)
    # the chat's left edge alone = the splitter: the game keeps its left edge and changes width
    assert f(CHAT, (1700, 0, 3440, 1392)) == (0, 0, 1700, 1392)
    assert f(CHAT, (2400, 0, 3440, 1392)) == (0, 0, 2400, 1392)
    # ... never below the minimum width: then the game is pushed left instead
    assert f(CHAT, (1000, 0, 3440, 1392)) == (-280, 0, 1000, 1392)
    # the chat's right edge / height changed: the game keeps its width and takes the new height (minimum 720)
    assert f(CHAT, (2000, 0, 3000, 1000)) == (0, 0, 2000, 1000)
    assert f(CHAT, (2000, 100, 3440, 500)) == (0, 100, 2000, 820)


def test_chat_follows_the_game_window():
    f = lambda old, new, c=CHAT: WL.follow_right(old, new, c, WL.MIN_CHAT_WIDTH)  # noqa: E731
    # game moved (Alt-drag): the chat keeps its size and comes along
    assert f(GAME, (100, 50, 2100, 1442)) == (2100, 50, 3540, 1442)
    # the game's right edge alone = the splitter: the chat keeps its right edge
    assert f(GAME, (0, 0, 1700, 1392)) == (1700, 0, 3440, 1392)
    assert f(GAME, (0, 0, 3300, 1392)) == (3300, 0, 3700, 1392)          # minimum chat width: pushed right
    # the game's left / top / bottom edge: the chat stays where it is and takes the game's top and height
    assert f(GAME, (300, 100, 2000, 1200)) == (2000, 100, 3440, 1200)


def test_dock_plan():
    assert WL.dock_plan((GAME, CHAT), GAME, CHAT, False) == ('none', None)
    # just docked, game somewhere else: it is glued to the chat window and keeps its size
    assert WL.dock_plan(None, (466, 0, 2166, 1200), CHAT, False) == ('game', (300, 0, 2000, 1200))
    # chat dragged: the game moves along at once, even while the button is down
    moved = (2100, 10, 3540, 1402)
    assert WL.dock_plan((GAME, CHAT), GAME, moved, True) == ('game', (100, 10, 2100, 1402))
    # the chat's left edge dragged or its height changed: the game is moved, never resized
    split = (1800, 0, 3440, 1392)
    assert WL.dock_plan((GAME, CHAT), GAME, split, True) == ('game', (-200, 0, 1800, 1392))
    assert WL.dock_plan((GAME, CHAT), GAME, (2000, 100, 3440, 900), False) == ('game', (0, 100, 2000, 1492))
    # the user dragged the game (Alt-drag): the chat follows, live
    assert WL.dock_plan((GAME, CHAT), (100, 50, 2100, 1442), CHAT, True) == ('chat', (2100, 50, 3540, 1442))
    # a window that refused its target (settled = the facts) is not pushed again and again
    stuck = ((0, 0, 1800, 1392), (1900, 0, 3440, 1392))
    assert WL.dock_plan(stuck, stuck[0], stuck[1], False) == ('none', None)


def test_dock_lifetime():
    # docked to the Claude app: ends once the game has been gone for longer than the grace period
    assert WL.dock_continues(True, True, False, 0.0, 90.0)
    assert WL.dock_continues(False, True, False, 30.0, 90.0)
    assert not WL.dock_continues(False, True, False, 91.0, 90.0)
    assert WL.dock_continues(True, False, False, 0.0, 90.0)          # Claude closed: the game stays, undocked
    # started by the shell app: lives exactly as long as the app's window, through game restarts
    assert WL.dock_continues(False, True, True, 3600.0, 90.0)
    assert not WL.dock_continues(True, False, True, 0.0, 90.0)


def test_app_window_is_told_by_title_and_class():
    assert WL.is_app_window('Stellaris Minister', 'Chrome_WidgetWin_1')
    assert not WL.is_app_window('Stellaris Minister', 'CabinetWClass')          # an Explorer folder of that name
    assert not WL.is_app_window('Claude', 'Chrome_WidgetWin_1')
    title = re.search(r"const TITLE = '([^']+)'", (ROOT / 'app' / 'main.js').read_text('utf-8')).group(1)
    assert title == WL.APP_WINDOW_TITLE


def test_dock_never_leaves_the_game_stretched():
    """2026-12-14: the game keeps its launch back buffer; a window of another size shows a stretched picture and
    hit-tests beside the buttons. The dock gives the render size back and never plans another size."""
    size, work = (2000, 1392), (0, 0, 3440, 1392)
    shrunk, chat = (1134, 102, 2759, 1257), (2759, 102, 3440, 1257)
    # wrong size: corrected when the mouse button is up; moved up so that it does not reach below the work area
    assert WL.dock_plan(None, shrunk, chat, True, size, work) == ('wait', None)
    assert WL.dock_plan(None, shrunk, chat, False, size, work) == ('game', (759, 0, 2759, 1392))
    # a game whose size changed is never taken as "the user dragged it" (the chat does not adapt to a wrong size)
    assert WL.dock_plan((GAME, CHAT), (0, 0, 1800, 1392), CHAT, False, size, work) == ('game', GAME)
    for chat_now in ((1800, 0, 3440, 1392), (2000, 0, 3000, 1000), (2300, 40, 3740, 900)):
        who, target = WL.dock_plan((GAME, CHAT), GAME, chat_now, False, size, work)
        assert who == 'none' or (who == 'game' and WL.size_of(target) == size), chat_now
    assert WL.beside_left((2000, 500, 3440, 900), size, work) == (0, 0, 2000, 1392)
    assert WL.beside_left((2000, 500, 3440, 900), size) == (0, 500, 2000, 1892)


def test_render_size_from_system_log():
    from stellaris_mcp import game_ui
    log = '[x] Resolution=1920x1080\n\tsomething\n\tResolution=2000x1392\n\tMultisampling=0\n'
    assert game_ui.parse_render_size(log) == (2000, 1392)
    assert game_ui.parse_render_size('no such line') is None


def test_game_resize_skips_sdl_size_veto():
    """SDL forces a captioned-window size back in WM_WINDOWPOSCHANGING: every game SetWindowPos must skip it."""
    import inspect
    for fn in (WL.place_game, WL.set_game_rect):
        assert 'SWP_NOSENDCHANGING' in inspect.getsource(fn), fn.__name__


def test_dock_strips_a_caption_the_game_took_back():
    # 2026-12-17: a cold start was still on the 1024x768 loading window when the launcher placed it; the game then
    # made its real window with a title bar (2016x1431 around a 2000x1392 client) and nothing took it off again.
    assert WL.caption_to_strip(True, (2000, 1392), (2000, 1392))
    assert not WL.caption_to_strip(False, (2000, 1392), (2000, 1392))      # already bare
    assert not WL.caption_to_strip(True, (1024, 768), (2000, 1392))        # loading window: not the real one yet
    assert not WL.caption_to_strip(True, (2000, 1392), None)               # render size unknown: hands off


def test_pinned_plan_keeps_the_shell_layout_on_screen():
    """Shell app (2026-12-17): the pair was found at game (-673, 0), chat (1327, 302) - the follow rules of the
    two-window dock let one stray move carry both off the screen. In the app the layout is fixed."""
    work, size = (0, 0, 3440, 1392), (2000, 1392)
    home = ((0, 0, 2000, 1392), (2000, 0, 3440, 1392))
    assert WL.pinned_plan(work, size, home[0], home[1], False) == (None, None)
    assert WL.pinned_plan(work, size, (-673, 0, 1327, 1392), (1327, 302, 2767, 1694), False) == home
    assert WL.pinned_plan(work, size, (-673, 0, 1327, 1392), home[1], False) == (home[0], None)
    assert WL.pinned_plan(work, size, (-673, 0, 1327, 1392), home[1], True) == (None, None)     # mouse button down
    # the game leaves no room for a chat column: the game is pinned, the chat window is left alone
    assert WL.pinned_plan((0, 0, 2200, 1392), size, (50, 0, 2050, 1392), (900, 0, 2200, 1392), False) == (
        (0, 0, 2000, 1392), None)


def test_the_shell_strip_cannot_be_dragged():
    css = (Path(__file__).resolve().parents[2] / 'app' / 'strip.css').read_text(encoding='utf-8')
    assert 'app-region: drag' not in css, 'a drag region moves the chat column out of its fixed place'


def test_foreground_kind_tells_our_windows_from_other_programs():
    """User, 2026-12-17: "when i switch to another window please do not show me stellaris"."""
    ours = {10, 20}
    assert WL.foreground_kind(10, 'SDL_app', ours) == 'ours'
    assert WL.foreground_kind(20, 'Chrome_WidgetWin_1', ours) == 'ours'
    assert WL.foreground_kind(99, 'Chrome_WidgetWin_1', ours) == 'other'
    assert WL.foreground_kind(0, '', ours) == 'neutral'                       # nothing in front: mid switch
    for cls in ('Shell_TrayWnd', 'XamlExplorerHostIslandWindow', 'MultitaskingViewFrame', 'Progman'):
        assert WL.foreground_kind(5, cls, ours) == 'neutral', cls            # taskbar, Alt-Tab list, desktop


def test_away_needs_another_program_in_front_for_a_moment():
    assert WL.away_step(False, 'other', 0.1, 0.25) is False                   # a flicker is not a switch
    assert WL.away_step(False, 'other', 0.3, 0.25) is True
    assert WL.away_step(True, 'neutral', 0.0, 0.25) is True                   # taskbar click: stays as it was
    assert WL.away_step(False, 'neutral', 9.0, 0.25) is False
    assert WL.away_step(True, 'ours', 0.0, 0.25) is False                     # back at once


def test_dock_mode_hides_the_game_while_the_user_is_elsewhere():
    assert WL.dock_mode(chat_visible=True, chat_minimised=False, away=True) == 'hidden'
    assert WL.dock_mode(chat_visible=True, chat_minimised=False, away=False) == 'docked'
    assert WL.dock_mode(chat_visible=False, chat_minimised=False, away=True) == 'free'   # no chat window: ordinary


def test_dock_state_file_is_replaced_whole(tmp_path):
    path = tmp_path / 'sub' / 'dock_state.json'
    WL.write_dock_state(path, 'docked', (0, 0, 2000, 1392))
    assert json.loads(path.read_text(encoding='utf-8')) == {'mode': 'docked', 'game': [0, 0, 2000, 1392]}
    WL.write_dock_state(path, 'off', None)
    assert json.loads(path.read_text(encoding='utf-8')) == {'mode': 'off', 'game': None}
    assert [p.name for p in path.parent.iterdir()] == ['dock_state.json']    # no half-written leftovers
    assert WL.dock_state_file({'STELLARIS_MCP_STATE': str(tmp_path)}) == tmp_path / 'dock_state.json'


def test_the_lock_overlay_never_takes_the_keyboard():
    """The overlay covers the game so the user's clicks do not reach it. It must not become the active window
    (typing in the chat would stop) and nothing in the app may activate the game."""
    app = Path(__file__).resolve().parents[2] / 'app'
    main = (app / 'main.js').read_text(encoding='utf-8')
    block = main[main.index('overlay = new BrowserWindow('):]
    block = block[:block.index('})')]
    for needed in ('focusable: false', 'transparent: true', 'parent: win', 'skipTaskbar: true'):
        assert needed in block, needed
    assert 'overlay.show()' not in main and 'overlay.focus()' not in main, 'showInactive only'
    html = (app / 'overlay.html').read_text(encoding='utf-8')
    assert "default-src 'none'" in html and 'data-cmd="unlock"' in html
    strip = (app / 'index.html').read_text(encoding='utf-8')
    assert 'data-cmd="lock"' in strip and 'data-cmd="mute"' in strip, 'lock and mute sit on the strip, outside the glow'


def test_shell_app_starts_the_camera_watcher():
    """2026-12-17 ("and we are focused on the empire?"): the game was already running when the shell app opened, so
    launch_game.py never ran and no watcher framed the territory. The app starts it with its dock; a second watcher
    exits by itself (camera_home's mutex)."""
    main = (ROOT / 'app' / 'main.js').read_text(encoding='utf-8')
    assert re.search(r"tool\('camera_home\.py'\), '--watch'", main)
