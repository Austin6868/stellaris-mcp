"""The unit tests run as on CI, where no game is installed: the game folder is hidden from every test, so one that leans
on the installed game's files fails here too, not only after the push. A test that is about the real files says so with
`@pytest.mark.game_files`; it is skipped where the game is not installed."""
import pytest

from stellaris_mcp import config, console, localisation

_REAL_GAME_DIR = config.GAME_DIR
_table = localisation.table      # the cached function itself: tests put their own table in its place


@pytest.fixture(autouse=True)
def _no_live_export(monkeypatch):
    """A unit test never makes the running game export its state (the watcher and list_popups do that by themselves)."""
    def refuse(self, *a, **kw):
        raise RuntimeError('a unit test asked the live game for an export')
    monkeypatch.setattr(console.GameConsole, 'dump_gamestate', refuse)
    # colonize asks the console for today's date (2205.11: the snapshot's date was months old); never the live game here
    from stellaris_mcp import actions_expansion
    monkeypatch.setattr(actions_expansion, 'live_game_date', lambda: None)


def pytest_collection_modifyitems(items):
    # last, so that nothing they leave in the modules' caches reaches a test that must not see the game
    items.sort(key=lambda i: i.get_closest_marker('game_files') is not None)


@pytest.fixture(autouse=True)
def _no_local_state(monkeypatch, tmp_path):
    """Local state files (LOCALAPPDATA/stellaris_mcp: naval history, speed calibration, ...) go to a per-test folder, never
    the user's."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'localappdata'))
    # the research cost tracker (sampled by watchlist collect, get_research, research_advice) writes next to the skill
    from stellaris_mcp import actions_alerts, actions_reports
    # every read of the monthly trade fills brings the order amounts up to date
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_AMOUNTS', tmp_path / 'trade_order_amounts.json')
    track = tmp_path / 'research_cost_track.json'
    monkeypatch.setattr(actions_reports, '_research_track_path', lambda: track)


@pytest.fixture(autouse=True)
def _game_folder(request, monkeypatch, tmp_path_factory):
    if request.node.get_closest_marker('game_files') is None:
        hidden = tmp_path_factory.getbasetemp() / 'no-game-installed'
        monkeypatch.setattr(config, 'GAME_DIR', hidden)
        monkeypatch.setenv('STELLARIS_GAME_DIR', str(hidden))      # programs a test starts
        return
    if not (_REAL_GAME_DIR / 'common').is_dir():
        pytest.skip('game files not installed')
    _table.cache_clear()
