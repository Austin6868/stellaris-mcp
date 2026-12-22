"""Minister 2390.04: naval capacity fell sharply and nothing said why. The cause was the empty defence council seat
(commander): 00_defines NAVAL_CAPACITY_NO_LEADER_PENALTY = -0.25. The tools must show that themselves:
(a) every vacant council seat names what it costs (naval capacity / research / diplomatic weight);
(b) empire_stats and the tick NAVAL line say the cap carries the empty-seat penalty and what it would be when filled;
(c) the tick delta flags a cap drop of more than 5% and names a seat that went vacant in the same month;
(d) naval_capacity_breakdown lists base, modifier total (probed), jobs, the seat penalty and the month-over-month change."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

from stellaris_mcp import actions_leaders, actions_war  # noqa: E402

import tick_lib  # noqa: E402


# ---------------------------------------------------------------- (a)
def test_each_vacant_seat_names_its_cost():
    assert 'naval capacity -25%' in actions_leaders._seat_cost('councilor_defense')
    assert 'naval capacity -25%' in actions_leaders._seat_cost('councilor_defense_nomadic')
    assert 'research' in actions_leaders._seat_cost('councilor_research')
    assert 'diplomatic weight' in actions_leaders._seat_cost('councilor_state')
    assert actions_leaders._seat_cost('councilor_anglers') is None


def test_council_vacant_tick_line_and_alert_carry_the_cost():
    data = {'idle_report': {'todo': [{'what': 'council_vacant', 'position_id': 7, 'type': 'councilor_defense',
                                      'cost': 'naval capacity -25% (NAVAL_CAPACITY_NO_LEADER_PENALTY)'}]}}
    line = [x for x in tick_lib._colonies(data) if x.startswith('COUNCIL VACANT')][0]
    assert 'naval capacity -25%' in line, line
    alerts = [a for a in tick_lib.alerts(data) if a['key'] == 'council:7']
    assert alerts and 'naval capacity -25%' in alerts[0]['text'], alerts


# ---------------------------------------------------------------- (b)
class _Snap:
    date = '2390.04.27'

    def __init__(self, leader=None, seat='councilor_defense', jobs=None):
        self._cp = {'11': {'type': seat, 'leader': leader}}
        self._jobs = jobs or {}

    def player_country_id(self):
        return 0

    def country(self, _cid):
        return '0', {'government': {'council_positions': [11]}, 'used_naval_capacity': 460.0}

    def _section(self, name):
        if name == 'council_positions':
            return {'council_positions': self._cp}
        if name == 'pop_jobs':
            return self._jobs
        if name == 'planets':
            return {'planet': {'5': {'owner': 0, 'colony': 50}}}
        if name == 'colony':
            return {'50': {}}
        return {}


def test_defense_seat_status():
    st = actions_leaders._defense_seat(_Snap())
    assert st['vacant'] is True and st['penalty'] == -0.25 and st['position_id'] == 11
    assert actions_leaders._defense_seat(_Snap(leader=3))['vacant'] is False
    assert actions_leaders._defense_seat(_Snap(seat='councilor_research')) is None  # no such seat (gestalt etc.)


def test_tick_naval_line_shows_the_empty_seat_penalty():
    data = {'stats': {'naval_capacity_used': 460.0, 'naval_capacity_max': 546,
                      'naval_defense_seat': {'vacant': True, 'position_id': 11, 'penalty': -0.25, 'max_if_filled_est': 728}}}
    line = [x for x in tick_lib._fleet(data) if x.startswith('NAVAL')][0]
    assert 'commander seat EMPTY' in line and '728' in line, line
    assert any(a['key'] == 'naval_seat_penalty' for a in tick_lib.alerts(data))


# ---------------------------------------------------------------- (c)
def test_tick_delta_flags_a_cap_drop_and_names_the_seat():
    old = tick_lib.facts({'stats': {'naval_capacity_max': 728, 'naval_defense_seat': {'vacant': False}}})
    new = tick_lib.facts({'stats': {'naval_capacity_max': 546, 'naval_defense_seat': {'vacant': True}}})
    L = tick_lib.diff_facts(old, new)
    hit = [x for x in L if 'naval capacity cap' in x]
    assert hit and '728 -> 546' in hit[0] and 'defence council seat' in hit[0], L
    # a small change is not flagged
    small = tick_lib.facts({'stats': {'naval_capacity_max': 720, 'naval_defense_seat': {'vacant': False}}})
    assert not [x for x in tick_lib.diff_facts(old, small) if 'naval capacity cap' in x]


# ---------------------------------------------------------------- (d)
def test_job_naval_values_come_from_the_game_files(monkeypatch, tmp_path):
    from stellaris_mcp import config
    d = tmp_path / 'common' / 'pop_jobs'
    d.mkdir(parents=True)
    (d / 'x.txt').write_text('@v = 6\nsoldier = { country_modifier = { country_naval_cap_add = 4 } }\n'
                             'bio = { country_modifier = { country_naval_cap_add = @v } }\n'
                             'clerk = { triggered_country_modifier = { country_naval_cap_add = 1 } }\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    actions_war._job_naval_values.cache_clear()
    assert actions_war._job_naval_values() == {'soldier': 4.0, 'bio': 6.0}
    actions_war._job_naval_values.cache_clear()


class _Console:
    def __init__(self, add):
        self.add, self.lines = add, []

    def exec_lines(self, lines):
        import re
        self.lines += lines
        outs = []
        for ln in lines:
            ok = True
            for op, k in re.findall(r'value ([<>]) (-?\d+)', ln):
                v = self.add > int(k) if op == '>' else self.add < int(k)
                ok = ok and v
            if 'NOR' in ln:
                ok = not any((self.add > int(k)) if op == '>' else (self.add < int(k))
                             for op, k in re.findall(r'value ([<>]) (-?\d+)', ln))
            outs.append('Trigger returned: TRUE' if ok else 'Trigger returned: FALSE')
        return type('R', (), {'outputs': outs})()


class _Pipe:
    def request(self, op, **_):
        assert op == 'empire_stats'
        return {'naval_capacity_max': 546, 'wars': 0}


class _Ctx:
    def __init__(self, snap, add):
        self.s, self.console = snap, _Console(add)

    def snapshot(self, _age=60):
        return self.s

    def pipe(self):
        return _Pipe()


def test_breakdown_lists_the_parts_and_the_seat_penalty(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_war, '_naval_history_path', lambda: tmp_path / 'naval_history.json')
    monkeypatch.setattr(actions_war, '_job_naval_values', lambda: {'soldier': 4.0})
    actions_war._naval_add_cache.clear()
    jobs = {'1': {'type': 'soldier', 'planet': 50, 'workforce': 1000}, '2': {'type': 'farmer', 'planet': 50, 'workforce': 500}}
    r = actions_war._naval_capacity_breakdown(_Ctx(_Snap(jobs=jobs), 678.4))
    assert r['max'] == 546 and r['used'] == 460.0
    assert r['base'] == 50
    assert r['modifier_add_total'] == 679  # integer ceiling from `value > k` probes
    assert r['jobs']['total'] == 40.0 and r['jobs']['by_job'] == {'soldier': {'filled': 10.0, 'per_job': 4.0, 'adds': 40.0}}
    assert r['other_add_est'] == 639.0
    assert r['defense_seat']['vacant'] is True and r['max_if_seat_filled_est'] == 728
    assert any('defence council seat' in x for x in r['explain'])
    # second call in another month: the change since last month is reported
    snap2 = _Snap(leader=3, jobs=jobs)
    snap2.date = '2390.05.27'
    monkeypatch.setattr(_Pipe, 'request', lambda self, op, **_: {'naval_capacity_max': 728, 'wars': 0})
    r2 = actions_war._naval_capacity_breakdown(_Ctx(snap2, 678.4))
    ch = r2['since_last_record']
    assert ch['from'] == '2390.04' and ch['max'] == [546, 728] and ch['defense_seat_vacant'] == [True, False]
