"""The dock hides the game while the user works in another program (2026-12-17). Tools must still find the hidden
window (posted keys and WM_CLOSE reach it), and a tool that reads the game's pixels (a hidden window prints black)
asks the dock to keep it shown for a while."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

import window_layout as WL  # noqa: E402
from stellaris_mcp import keyboard  # noqa: E402

GAME = 'stellaris.exe'


def row(hwnd, shown, exe=GAME, titled=True, cls='SDL_app'):
    return (hwnd, shown, exe, titled, cls)


def test_a_hidden_game_window_is_still_found():
    assert keyboard.pick_game_window([row(7, shown=False)], GAME) == 7


def test_a_shown_window_wins_over_a_hidden_one():
    assert keyboard.pick_game_window([row(7, shown=False), row(9, shown=True, cls='Launcher')], GAME) == 9


def test_hidden_helper_windows_of_the_game_are_not_the_game():
    rows = [row(3, shown=False, cls='IME'), row(4, shown=False, cls='MSCTFIME UI'), row(5, True, exe='other.exe')]
    assert keyboard.pick_game_window(rows, GAME) is None


def test_the_hidden_fallback_is_for_the_game_only():
    """`find_game_window('claude.exe')` is how the dock finds the chat app: a hidden window of it is no chat."""
    assert keyboard.pick_game_window([row(7, shown=False, exe='claude.exe')], 'claude.exe') is None


def test_hold_keeps_the_game_shown_until_it_expires(tmp_path):
    env = {'STELLARIS_MCP_STATE': str(tmp_path)}
    assert keyboard.hold_left(now=100.0, env=env) == 0.0
    keyboard.hold_shown(30.0, now=100.0, env=env)
    assert json.loads(keyboard.hold_file(env).read_text())['until'] == 130.0
    assert keyboard.hold_left(now=110.0, env=env) == 20.0
    assert keyboard.hold_left(now=131.0, env=env) == 0.0
    keyboard.hold_shown(0.0, now=110.0, env=env)
    assert keyboard.hold_left(now=110.0, env=env) == 0.0


def test_hold_file_sits_beside_the_dock_state(tmp_path):
    env = {'STELLARIS_MCP_STATE': str(tmp_path)}
    assert keyboard.hold_file(env).parent == WL.dock_state_file(env).parent


def test_a_hold_beats_away_but_not_a_minimised_chat():
    assert WL.dock_mode(chat_visible=True, chat_minimised=False, away=True, hold=True) == 'docked'
    assert WL.dock_mode(chat_visible=True, chat_minimised=True, away=True, hold=True) == 'hidden'
    assert WL.dock_mode(chat_visible=True, chat_minimised=False, away=True) == 'hidden'


def test_the_dock_reads_the_hold():
    src = (ROOT / 'tools' / 'window_dock.py').read_text(encoding='utf-8')
    assert 'hold_left(' in src


def test_whatever_reads_the_games_pixels_asks_for_a_hold_first():
    """PrintWindow of a hidden window is black: `grab` callers outside game_ui.py's helpers must hold first."""
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'game_ui.py').read_text(encoding='utf-8')
    body = src[src.index('def new_game_from_menu'):]
    assert 'hold_shown(' in body and body.index('hold_shown(') < body.index('grab(')
    assert 'wait_shown(' in body and body.index('wait_shown(') < body.index('grab(')
