"""tools/window_layout.py: the pure geometry and settings-text helpers behind `launch_game.py --layout`."""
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


def test_dock_mode_and_glue():
    assert WL.dock_mode(chat_visible=True, chat_minimised=False) == 'docked'
    assert WL.dock_mode(chat_visible=True, chat_minimised=True) == 'hidden'
    assert WL.dock_mode(chat_visible=False, chat_minimised=False) == 'free'
    # the game's right edge touches the chat window's left edge, tops aligned
    assert WL.glued_origin((2000, 0, 3440, 1392), (2000, 1392)) == (0, 0)
    assert WL.glued_origin((2300, 40, 3440, 1392), (2000, 1392)) == (300, 40)


def test_game_resize_skips_sdl_size_veto():
    """SDL forces a captioned-window size back in WM_WINDOWPOSCHANGING: every game SetWindowPos must skip it."""
    import inspect
    for fn in (WL.place_game, WL.move_game):
        assert 'SWP_NOSENDCHANGING' in inspect.getsource(fn), fn.__name__
