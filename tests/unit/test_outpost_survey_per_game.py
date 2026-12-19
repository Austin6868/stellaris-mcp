"""check_outpost said likely_ok and tick.py listed "OUTPOST ready" for Lothandra (system 164, 2256.11) while the game refused the
outpost as not fully surveyed. The save names only the FIRST surveyor of a body, so a system another empire surveyed first looks
complete. The game's own survey check, which system_survey already used, has to decide in both places."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_expansion as E  # noqa: E402

ACCEPTS = {'game_ok': True, 'output': ''}
DONE = {'game_ok': False, 'output': 'Already surveyed!'}
CANNOT = {'game_ok': False, 'output': 'no route'}


class _Pipe:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def request(self, op, **k):
        assert op == 'fleet_target_order' and k['order'] == 'survey' and k['dry_run'] is True
        self.asked.append(str(k['system_id']))
        return self.answers[str(k['system_id'])]

    def build_outpost(self, *a, **k):
        assert k.get('dry_run') is True
        return {'game_ok': True, 'output': 'ok'}


def _ctx(answers, science=True):
    s = SimpleNamespace(date='2256.11.01')
    s.player_country_id = lambda: '0'
    s.fleets_of = lambda *a, **k: [{'fleet_id': '7', 'class': 'shipclass_science_ship'}] if science else []
    s.outpost_precheck = lambda f, sid: {'fleet_id': f, 'system_id': sid, 'likely_ok': True, 'blockers': [], 'warnings': []}
    pipe = _Pipe(answers)
    return SimpleNamespace(snapshot=lambda *a: s, pipe=lambda: pipe), s, pipe


def test_a_system_the_game_would_still_survey_blocks_the_outpost():
    for fleet in (None, '2441'):
        out = E._check_outpost(_ctx({'164': ACCEPTS})[0], fleet, '164')
        assert out['likely_ok'] is False and out['surveyed_per_game'] is False
        assert any('not fully surveyed' in b for b in out['blockers'])


def test_a_system_the_game_calls_surveyed_stays_ok():
    out = E._check_outpost(_ctx({'164': DONE})[0], None, '164')
    assert out['likely_ok'] is True and out['surveyed_per_game'] is True and out['blockers'] == [] and out['warnings'] == []


def test_no_answer_from_the_game_is_said_and_blocks_nothing():
    for ctx in (_ctx({'164': CANNOT})[0], _ctx({}, science=False)[0]):
        out = E._check_outpost(ctx, None, '164')
        assert out['likely_ok'] is True and out['surveyed_per_game'] is None
        assert any('could not ask the game' in w for w in out['warnings'])


def _rows():
    return [{'system_id': '164', 'fully_surveyed': True}, {'system_id': '9', 'fully_surveyed': True},
            {'system_id': '5', 'fully_surveyed': False}, {'system_id': '6', 'fully_surveyed': True}]


def test_the_target_list_takes_the_games_answer():
    ctx, s, pipe = _ctx({'164': ACCEPTS, '9': DONE, '6': CANNOT})
    rows = {r['system_id']: r for r in E.settle_outpost_surveys(ctx, s, _rows())}
    assert rows['164']['fully_surveyed'] is False and rows['164']['survey_complete_per_game'] is False
    assert rows['9']['fully_surveyed'] is True and rows['9']['survey_complete_per_game'] is True
    assert rows['6']['fully_surveyed'] is True and rows['6']['survey_complete_per_game'] is None
    assert rows['5']['fully_surveyed'] is False
    assert pipe.asked == ['164', '9', '6']      # the save already knows about 5


def test_the_target_list_survives_without_the_pipe():
    ctx, s, _ = _ctx({})

    def broken():
        raise RuntimeError('pipe down')
    ctx.pipe = broken
    rows = E.settle_outpost_surveys(ctx, s, _rows())
    assert len(rows) == 4 and rows[0]['fully_surveyed'] is True and rows[0]['survey_complete_per_game'] is None


def test_the_list_tool_asks_the_game():
    src = (ROOT / 'mcp_server/stellaris_mcp/server.py').read_text(encoding='utf-8')
    body = src.split('def list_outpost_targets')[1].split('@mcp.tool')[0]
    assert 'settle_outpost_surveys' in body
