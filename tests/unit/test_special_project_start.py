"""start_special_project (minister request, 2026-12-18): start a special project that needs no ship, as the situation log's
Research button does. The game's validator for that command does not check the ship requirement, so the action must: a project
whose definition has a non-empty `requirements` block (or a debris project) goes through research_project with a ship.
Save facts (2242.05 dump): country events.special_project records {id, special_project="KEY", coordinate, status=completed
once done}; finished projects stay in the list."""
import pytest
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


QUEUES = {}   # tech_status.<area>_queue of the fake country, set per test


class _Snap:
    date = '2242.05.03'

    def country(self, _cid):
        return '0', {'events': {'special_project': PROJECTS}, 'tech_status': dict(QUEUES),
                     'budget': {'current_month': {'income': {'x': {'physics_research': '78'}}}}}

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


def _patch(monkeypatch, queues=None):
    monkeypatch.setattr(ax, '_project_defs', lambda: DEFS)
    QUEUES.clear()
    QUEUES.update(queues or {})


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


@pytest.mark.game_files
def test_definitions_are_read_from_the_game_files():
    ax._PROJECT_DEFS.clear()
    d = ax._project_defs()
    a = d['AMOEBAS_PACIFICATION_PROJECT']
    assert a['needs_ship'] is False and a['cost'] == 3000.0 and a['department'] == 'physics_technology'
    assert any(v['needs_ship'] for v in d.values()) and len(d) > 500
    assert d['AUTOMATED_SHIPYARD_PROJECT']['requirements'] == ['shipclass_constructor']


# Save facts (92 saves scanned 2026-12-18, and followed through campaign 9's autosaves 2240.01 - 2242.06): a shipless project
# under research is the FIRST item of tech_status.<area>_queue ({progress= special_project=<id> date=}); the technology stays
# behind it, its progress frozen (tech_ftl_inhibitor 324.43896 in four consecutive half-year saves), and advances again once
# the project is gone (657.48756 five months later).
TECH = {'progress': '1650.08418', 'technology': 'tech_volatile_motes', 'date': '2241.03.02'}


def test_dry_run_says_which_technology_the_project_suspends(monkeypatch):
    _patch(monkeypatch, {'physics_queue': [TECH]})
    out = ax._start_special_project(_Ctx(), project_id=6, dry_run=True)
    eff = out['research_effect']
    assert eff['area'] == 'physics'
    assert eff['suspends'] == {'technology': 'tech_volatile_motes', 'progress': 1650.1}
    assert 'kept' in eff['note'] and 'resumes' in eff['note']
    assert 'not verified' in eff['switch_back']          # nobody has tried set_research with a project queued


def test_dry_run_with_an_idle_field_suspends_nothing(monkeypatch):
    _patch(monkeypatch)
    eff = ax._start_special_project(_Ctx(), project_id=6, dry_run=True)['research_effect']
    assert eff['area'] == 'physics' and eff['suspends'] is None


def test_project_already_in_the_queue_is_reported_as_in_research(monkeypatch):
    _patch(monkeypatch, {'physics_queue': [{'progress': '137.35196', 'special_project': '6', 'date': '2242.02.22'}, TECH]})
    rows = {r['project_id']: r for r in ax._special_projects(_Snap())}
    assert rows[6]['in_research'] == {'area': 'physics', 'progress': 137.4, 'since': '2242.02.22'}
    assert 'in_research' not in rows[5]
    ctx = _Ctx()
    out = ax._start_special_project(ctx, project_id=6)
    assert out['ok'] is False and out['refused_by_tool'] is True and 'already' in out['output']
    assert ctx._pipe.calls == []


def test_research_queue_lists_the_project_in_front_and_marks_the_waiting_technology():
    from stellaris_mcp import gamestate
    c = {'events': {'special_project': PROJECTS},
         'tech_status': {'physics_queue': [{'progress': '137.35196', 'special_project': '6', 'date': '2242.02.22'}, TECH],
                         'society_queue': [{'progress': '12', 'technology': 'tech_cloning', 'date': '2242.02.02'}]}}
    q = gamestate.research_queue(c)
    assert q['engineering'] is None
    assert q['society'][0]['key'] == 'tech_cloning' and 'waiting_behind_special_project' not in q['society'][0]
    front, tech = q['physics']
    assert front['key'] == 'special_project:6' and front['kind'] == 'special_project' and front['special_project_id'] == 6
    assert front['name'] == 'AMOEBAS_PACIFICATION_PROJECT' and front['progress'] == 137.4
    assert tech['key'] == 'tech_volatile_motes' and tech['waiting_behind_special_project'] is True and tech['progress'] == 1650.1


def test_research_advice_reports_a_project_at_the_front_of_a_field(monkeypatch):
    """research_advice read q[0] as a technology: with a project in front it reported tech None and the frozen
    technology's ETA was computed from the project's progress."""
    from stellaris_mcp import actions_reports as rep
    _patch(monkeypatch, queues={'physics_queue': [
        {'progress': '137.4', 'special_project': '6', 'date': '2242.02.22'},
        {'progress': '1650.1', 'technology': 'tech_volatile_motes', 'date': '2241.07.01'}]})
    monkeypatch.setattr(rep, '_tech_defs', lambda: {'tech_volatile_motes': {
        'prereqs': [], 'cost': 4000, 'repeatable': False, 'tier': 2, 'category': 'x', 'area': 'physics'}})
    monkeypatch.setattr(rep, '_tech_kind', lambda k: {'kind': 'economy', 'unlock_refs': []})
    monkeypatch.setattr(rep, 'research_cost_mult', lambda: {'mult': None})

    class Ctx:
        def snapshot(self, _age):
            return _Snap()
    phys = rep._research_advice(Ctx())['areas']['physics']
    assert phys['researching'] == ['tech_volatile_motes']          # no None for the project
    cur = phys['current']
    assert cur['special_project'] == 'AMOEBAS_PACIFICATION_PROJECT' and cur['special_project_id'] == 6
    assert cur['progress'] == 137 and cur['points_per_month'] == 78.0
    assert cur['suspended_tech'] == {'tech': 'tech_volatile_motes', 'progress': 1650}
    assert 'tech' not in cur and 'eta_months' not in cur


# Minister, 2245 on: projects 14 and 15 stayed on hold because the rows only said ABANDONED_TERRAFORMING_1_PROJECT / _2_PROJECT.
TERRA = {'ABANDONED_TERRAFORMING_1_PROJECT': {'cost': 1000.0, 'department': 'society_technology', 'days_to_research': None,
                                              'needs_ship': False, 'requirements': []},
         'ABANDONED_TERRAFORMING_2_PROJECT': {'cost': 1000.0, 'department': 'engineering_technology', 'days_to_research': None,
                                              'needs_ship': False, 'requirements': [],
                                              'same_option_group_as': ['ABANDONED_TERRAFORMING_1_PROJECT']}}
TEXTS = {'ABANDONED_TERRAFORMING_1_PROJECT': 'Resume Process',
         'ABANDONED_TERRAFORMING_1_PROJECT_DESC': '$SHARED_DESC$',
         'SHARED_DESC': '[From.GetName] was partially terraformed; the equipment is on the [From.GetPlanetMoon].\\n[Root.GetName]',
         'ABANDONED_TERRAFORMING_2_PROJECT': 'Dismantle Equipment'}


def test_rows_carry_the_situation_logs_text_and_the_alternative(monkeypatch):
    from stellaris_mcp import localisation
    monkeypatch.setattr(ax, '_project_defs', lambda: TERRA)
    monkeypatch.setattr(localisation, 'table', lambda *a: TEXTS)
    at = {'type': '2', 'id': '77'}
    monkeypatch.setattr(_Snap, 'country', lambda self, _c: ('0', {'tech_status': {}, 'events': {'special_project': [
        {'id': '14', 'special_project': 'ABANDONED_TERRAFORMING_1_PROJECT', 'coordinate': at},
        {'id': '15', 'special_project': 'ABANDONED_TERRAFORMING_2_PROJECT', 'coordinate': at},
        {'id': '16', 'special_project': 'ABANDONED_TERRAFORMING_2_PROJECT', 'coordinate': {'type': '2', 'id': '78'}}]}}))
    planets = {'planet': {'77': {'name': {'key': 'Mirfak', 'literal': 'yes'}, 'moon_of': '70', 'coordinate': {'origin': '12'}},
                          '78': {'name': {'key': 'Other', 'literal': 'yes'}, 'coordinate': {'origin': '12'}}}}
    monkeypatch.setattr(_Snap, '_section', lambda self, n: {'planets': planets}.get(n, {}))
    rows = {r['project_id']: r for r in ax._special_projects(_Snap())}
    assert rows[14]['title'] == 'Resume Process' and rows[15]['title'] == 'Dismantle Equipment'
    assert rows[14]['planet_id'] == 77 and rows[14]['planet'] == 'Mirfak'
    # the project's own location fills From; another scope is not known here and stays as written
    assert rows[14]['description'] == 'Mirfak was partially terraformed; the equipment is on the moon. [Root.GetName]'
    assert 'description' not in rows[15]                     # no text in the files: nothing made up
    assert rows[14]['alternative_to'] == [15] and rows[15]['alternative_to'] == [14]
    assert 'alternative_to' not in rows[16]                  # the same choice on another planet is another choice


@pytest.mark.game_files
def test_option_groups_are_read_from_the_game_files():
    ax._PROJECT_DEFS.clear()
    d = ax._project_defs()
    assert d['ABANDONED_TERRAFORMING_2_PROJECT']['same_option_group_as'] == ['ABANDONED_TERRAFORMING_1_PROJECT']
    assert 'same_option_group_as' not in d['AMOEBAS_PACIFICATION_PROJECT']


def test_a_triggered_requirement_needs_a_ship_too(monkeypatch, tmp_path):
    """AUTOMATED_SHIPYARD_PROJECT and 39 others on 4.6.2 ask for a construction ship in `triggered_requirement` blocks and
    have no `requirements`: they were listed as needs_ship false, so start_special_project would have started them."""
    from stellaris_mcp import config
    d = tmp_path / 'common' / 'special_projects'
    d.mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_variables').mkdir()
    (d / 'a.txt').write_text('''special_project = { key = "YARD" cost = 0
        triggered_requirement = { text = CONSTRUCTOR_PROJECT_REQUIREMENTS count = 1
            trigger = { OR = { is_ship_class = shipclass_constructor is_arkship_fleet = yes } } } }
    special_project = { key = "RAID" requirements = { leader = commander }
        triggered_requirement = { text = RAID_A trigger = { OR = { is_ship_class = shipclass_military is_ship_class = shipclass_starbase } } }
        triggered_requirement = { text = RAID_B trigger = { always = yes } } }
    special_project = { key = "DESK" cost = 10 }''', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(ax, '_PROJECT_DEFS', {})
    defs = ax._project_defs()
    assert defs['YARD']['needs_ship'] is True and defs['YARD']['requirements'] == ['shipclass_constructor']
    assert defs['RAID']['requirements'] == ['leader', 'shipclass_military or shipclass_starbase', 'RAID_B']
    assert defs['DESK']['needs_ship'] is False and defs['DESK']['requirements'] == []
