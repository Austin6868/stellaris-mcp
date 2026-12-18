"""start_special_project (minister request, 2026-12-18): start a special project that needs no ship, as the situation log's
Research button does. The game's validator for that command does not check the ship requirement, so the action must: a project
whose definition has a non-empty `requirements` block (or a debris project) goes through research_project with a ship.
Save facts (2242.05 dump): country events.special_project records {id, special_project="KEY", coordinate, status=completed
once done}; finished projects stay in the list."""
from stellaris_mcp import actions_expansion as ax

DEFS = {
    'AMOEBAS_PACIFICATION_PROJECT': {'cost': 3000.0, 'department': 'physics_technology', 'days_to_research': None,
                                     'needs_ship': False, 'requirements': []},
    'MASSEX_4_PROJECT': {'cost': None, 'department': None, 'days_to_research': 60.0, 'needs_ship': True,
                         'requirements': ['shipclass_science_ship', 'leader']},
}
PROJECTS = [
    {'id': '1', 'special_project': 'MASSEX_4_PROJECT', 'coordinate': {'type': '2', 'id': '77'}, 'status': 'completed'},
    {'id': '5', 'special_project': 'MASSEX_4_PROJECT', 'coordinate': {'type': '2', 'id': '77'}},
    {'id': '6', 'special_project': 'AMOEBAS_PACIFICATION_PROJECT', 'coordinate': {'type': '2', 'id': '77'}},
    {'id': '7', 'special_project': 'MOD_PROJECT_NOT_IN_FILES', 'coordinate': {'type': '2', 'id': '77'}},
    {'id': '8', 'debris': '40', 'coordinate': {'type': '4294967295', 'id': '4294967295'}},
]


class _Snap:
    date = '2242.05.03'

    def country(self, _cid):
        return '0', {'events': {'special_project': PROJECTS}}

    def countries(self):
        return {'0': {}}

    def player_country_id(self):
        return 0

    def fleets_of(self, _cid):
        return []

    def _section(self, name):
        return {'debris': {'40': {'coordinate': {'origin': '12'}, 'from_country': '9'}},
                'planets': {'planet': {'77': {'coordinate': {'origin': '12'}}}}, 'fleet': {}}.get(name)

    def _system_name(self, sysid):
        return f'System {sysid}'


class _Pipe:
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply or {'game_ok': True, 'output': 'accepted'}

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return dict(self.reply)


class _Ctx:
    def __init__(self, pipe=None):
        self._pipe = pipe or _Pipe()

    def snapshot(self, _age=None):
        return _Snap()

    def pipe(self):
        return self._pipe


def _patch(monkeypatch):
    monkeypatch.setattr(ax, '_project_defs', lambda: DEFS)


def test_rows_say_whether_a_ship_is_needed_and_skip_finished_projects(monkeypatch):
    _patch(monkeypatch)
    rows = {r['project_id']: r for r in ax._special_projects(_Snap())}
    assert 1 not in rows                                  # status=completed stays in the save but is not open
    assert rows[5]['needs_ship'] is True and rows[5]['requirements'] == ['shipclass_science_ship', 'leader']
    assert rows[6]['needs_ship'] is False and rows[6]['cost'] == 3000.0 and rows[6]['department'] == 'physics_technology'
    assert rows[7]['needs_ship'] is None                  # definition not found: unknown, never guessed
    assert rows[8]['needs_ship'] is True                  # debris is researched by a science ship


def test_shipless_project_is_sent_to_the_game(monkeypatch):
    _patch(monkeypatch)
    ctx = _Ctx()
    out = ax._start_special_project(ctx, project_id=6, dry_run=True)
    assert ctx._pipe.calls == [('start_special_project', {'project_id': 6, 'dry_run': True})]
    assert out['ok'] is True and out['dry_run'] is True and out['cost'] == 3000.0 and out['department'] == 'physics_technology'


def test_project_that_needs_a_ship_is_refused_before_the_game_is_asked(monkeypatch):
    _patch(monkeypatch)
    for pid in (5, 8):
        ctx = _Ctx()
        out = ax._start_special_project(ctx, project_id=pid)
        assert out['ok'] is False and out['refused_by_tool'] is True and 'research_project' in out['output']
        assert ctx._pipe.calls == []


def test_unknown_finished_and_foreign_projects_are_refused(monkeypatch):
    _patch(monkeypatch)
    for pid in (7, 1, 999):
        ctx = _Ctx()
        out = ax._start_special_project(ctx, project_id=pid)
        assert out['ok'] is False and out['refused_by_tool'] is True
        assert ctx._pipe.calls == []


def test_a_refusal_without_text_gets_a_hint(monkeypatch):
    _patch(monkeypatch)
    ctx = _Ctx(_Pipe({'game_ok': False, 'output': 'game rejected starting special project 6'}))
    out = ax._start_special_project(ctx, project_id=6)
    assert out['ok'] is False and 'already' in out['hint']
    ctx = _Ctx(_Pipe({'game_ok': False, 'output': 'special project start not available (signature missing)'}))
    assert 'hint' not in ax._start_special_project(ctx, project_id=6)


def test_definitions_are_read_from_the_game_files():
    from stellaris_mcp import config
    if not (config.GAME_DIR / 'common' / 'special_projects').is_dir():
        import pytest
        pytest.skip('game files not installed')
    ax._PROJECT_DEFS.clear()
    d = ax._project_defs()
    a = d['AMOEBAS_PACIFICATION_PROJECT']
    assert a['needs_ship'] is False and a['cost'] == 3000.0 and a['department'] == 'physics_technology'
    assert any(v['needs_ship'] for v in d.values()) and len(d) > 500
