"""Minister 2476.05: research_project on GRIMACING_PLANET_PROJECT (planet-scoped, in a subject's system with open borders)
came back only with the game's "We have no way to reach this project". The tool now adds likely_reason: our route search
tells a border / path refusal from the game's other checks (static reading, re_notes 2026-12-24). At 2476.11 the same ship
was accepted from 5 jumps away, idle: so the hint is 'retry when idle', not 'fly into the project's system'."""
from stellaris_mcp import actions_expansion as ax
from stellaris_mcp import actions_war

_REFUSAL = 'game rejected the research order: We have no way to reach this project'


class _Snap:
    date = '2476.11.01'

    def __init__(self, fleet_at='171'):
        self.fleet_at = fleet_at

    def _section(self, key):
        if key == 'fleet':
            return {'5': {'movement_manager': {'coordinate': {'origin': self.fleet_at}}}}
        return {}

    def country(self, cid):
        if cid is None:
            return '0', {'events': {'special_project': [{'id': '41', 'scope': {'type': 'planet'},
                                                         'coordinate': {'type': '2', 'id': '3418'}}]}}
        return cid, {'name': {'key': 'Closed Ones'}}


_ROW = {'project_id': 41, 'what': 'GRIMACING_PLANET_PROJECT', 'system_id': 291, 'system': 'Uxplorix',
        'planet': 'Uxplorix IIIa'}


class _Pipe:
    def request(self, op, **kw):
        return {'ok': True, 'game_ok': False, 'output': _REFUSAL}


class _Ctx:
    def __init__(self, snap):
        self.s = snap

    def pipe(self):
        return _Pipe()

    def snapshot(self, max_age_s):
        return self.s


def test_route_exists_names_the_location_check(monkeypatch):
    monkeypatch.setattr(ax, '_special_projects', lambda s: [_ROW])
    monkeypatch.setattr(actions_war, '_route', lambda s, a, b: (['171', '399', '291'], {}, {}))
    r = ax._research_project(_Ctx(_Snap()), 5, 41, dry_run=True)
    lr = r['likely_reason']
    assert r['ok'] is False and r['output'] == _REFUSAL  # the game's own words stay
    assert lr['check'] == 'not_borders' and lr['route_jumps'] == 2
    assert lr['project_scope'] == 'planet' and 'not borders' in lr['verdict']
    # minister 2476.11: the same ship was accepted from 5 jumps away once idle - the hint must not send it to the system
    assert 'idle' in lr['try'] and 'does not need to be in the project' in lr['try'] and 'inference' in lr['source']


def test_no_route_names_the_blocking_borders(monkeypatch):
    monkeypatch.setattr(ax, '_special_projects', lambda s: [_ROW])
    monkeypatch.setattr(actions_war, '_route', lambda s, a, b: (None, {'7': ['399']}, {}))
    lr = ax._reach_reason(_Snap(), 5, 41)
    assert lr['check'] == 'path' and lr['blocked_by'] == {'Closed Ones (7)': ['399']}


def test_ship_on_a_hyperlane_and_unknown_project(monkeypatch):
    monkeypatch.setattr(ax, '_special_projects', lambda s: [_ROW])
    assert ax._reach_reason(_Snap(fleet_at='4294967295'), 5, 41)['check'] == 'fleet_position'
    assert ax._reach_reason(_Snap(), 5, 99)['check'] == 'project'


def test_other_refusals_get_no_diagnosis():
    assert ax._out_of_reach(_REFUSAL) and ax._out_of_reach('SPECIAL_PROJECT_OUT_OF_REACH')
    assert not ax._out_of_reach('game rejected the research order: Requires a science ship')
    assert not ax._out_of_reach(None)
