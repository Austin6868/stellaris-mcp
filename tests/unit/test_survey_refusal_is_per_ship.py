"""survey_system on Cervantes (221) told one science ship "Already surveyed!" while the game accepted the same order from three
others (2261.08). That ship had no route to any open survey target, so the text speaks about the ship as much as about the
system: one ship's answer must neither mark a system as finished nor be handed on without saying which ships can go."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_expansion as E  # noqa: E402

ACCEPTS = {'game_ok': True, 'output': 'accepted'}
DONE = {'game_ok': False, 'output': 'game rejected the survey order: Already surveyed!'}
NO_ROUTE = {'game_ok': False, 'output': 'game rejected the survey order: There is no route for the selected fleet to reach this system'}


def _ctx(by_ship, snapshot_fails=False):
    """by_ship: {fleet id: answer}, in the order the save lists the science ships."""
    sent = []

    def request(op, **k):
        assert op == 'fleet_target_order' and k['order'] == 'survey'
        sent.append((str(k['fleet_id']), k['dry_run']))
        return by_ship[str(k['fleet_id'])]
    s = SimpleNamespace(player_country_id=lambda: '0')
    s.fleets_of = lambda *a, **k: [{'fleet_id': f, 'class': 'shipclass_science_ship', 'name': 'Ship ' + f} for f in by_ship]

    def snapshot(*a):
        if snapshot_fails:
            raise RuntimeError('no save')
        return s
    return SimpleNamespace(snapshot=snapshot, pipe=lambda: SimpleNamespace(request=request)), s, sent


def _status(by_ship):
    ctx, s, _ = _ctx(by_ship)
    return E._game_survey_status(ctx, s, ['221'])['221']


def test_a_cut_off_first_ship_does_not_finish_the_system():
    assert _status({'372': DONE, '2599': ACCEPTS}) is False
    assert _status({'372': NO_ROUTE, '2599': ACCEPTS}) is False


def test_the_system_is_finished_only_when_every_ship_says_so():
    assert _status({'372': DONE, '2599': DONE}) is True
    assert _status({'372': DONE, '2599': NO_ROUTE}) is None
    assert _status({'372': NO_ROUTE}) is None


def test_asking_stops_at_the_first_ship_that_is_accepted():
    ctx, s, sent = _ctx({'1': ACCEPTS, '2': ACCEPTS})
    E._game_survey_status(ctx, s, ['221'])
    assert sent == [('1', True)]


def test_a_refused_order_names_the_ships_the_game_would_accept():
    ctx, _, sent = _ctx({'372': DONE, '2599': ACCEPTS, '7': NO_ROUTE})
    out = E._survey_system(ctx, '372', 221)
    assert out['ok'] is False and 'Already surveyed' in out['output']
    assert [x['fleet_id'] for x in out['ships_the_game_would_accept']] == ['2599']
    assert 'not finished' in out['note']
    assert sent == [('372', False), ('2599', True), ('7', True)]      # the other ships are only asked, never ordered


def test_a_system_refused_to_every_ship_gets_no_such_claim():
    out = E._survey_system(_ctx({'372': DONE, '2599': DONE})[0], '372', 221)
    assert out['ships_the_game_would_accept'] == [] and 'note' not in out


def test_an_accepted_order_asks_nobody_else_and_a_missing_save_changes_nothing():
    ctx, _, sent = _ctx({'372': ACCEPTS, '2599': ACCEPTS})
    out = E._survey_system(ctx, '372', 221)
    assert out['ok'] is True and 'ships_the_game_would_accept' not in out and sent == [('372', False)]
    out = E._survey_system(_ctx({'372': DONE}, snapshot_fails=True)[0], '372', 221)
    assert out['ok'] is False and 'Already surveyed' in out['output'] and 'ships_the_game_would_accept' not in out
