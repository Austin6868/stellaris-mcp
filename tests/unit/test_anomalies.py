"""Anomalies (minister 2254.04.14, campaign 9): about eight station sites were blocked by "Planet has an Anomaly", and no
action listed the anomalies, sent a science ship to one or said that they were waiting.
Save facts (2254.04 dump): country events.anomalies = the planet ids of the anomalies we know; planet.anomaly = category;
the scientist is the leader whose location is {type=ship, id=<ship id>}; what a ship's automation may do is in
current_order.automate_fleet_order.settings_* (last_automation_settings is only the last choice made in the UI)."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

import tick_lib as T  # noqa: E402
from stellaris_mcp import actions_anomalies as an  # noqa: E402
from stellaris_mcp import actions_core, actions_fleets, actions_government, actions_reports, config  # noqa: E402

DAYS = [20, 24, 30, 35, 45, 55, 65, 80, 100, 120, 180, 300, 540, 720, 1080, 1440, 2160, 2880, 5760]
LEVELS = {'EASY_CAT': 2, 'MID_CAT': 5, 'PRECURSOR_CAT': 10}


def _auto(anomalies):
    return {'current_order': {'automate_fleet_order': {'settings_explore': 'yes', 'settings_anomalies': anomalies}}}


class _Snap:
    date = '2254.04.14'

    def __init__(self, known=('11', '12', '13', '21'), auto='no'):
        self.known = list(known)
        self.planets = {
            '11': {'anomaly': 'EASY_CAT', 'coordinate': {'origin': '1'}, 'deposits': ['5'], 'name': 'Easy I'},
            '12': {'anomaly': 'PRECURSOR_CAT', 'coordinate': {'origin': '1'}, 'name': 'Old II'},
            '13': {'coordinate': {'origin': '1'}, 'name': 'Done III'},                     # researched since
            '21': {'anomaly': 'MID_CAT', 'coordinate': {'origin': '2'}, 'name': 'Far I'},   # not our system
            '99': {'anomaly': 'EASY_CAT', 'coordinate': {'origin': '1'}, 'name': 'Unseen'},  # exists, but we do not know it
        }
        self.fleet = {'1': _auto(auto), '372': _auto(auto)}
        self.leaders = {'7': {'class': 'scientist', 'level': '3', 'bonus_skill_level': '1', 'location': {'type': 'ship', 'id': '1'}},
                        '8': {'class': 'scientist', 'level': '2', 'location': {'type': 'ship', 'id': '1611'}},
                        '9': {'class': 'official', 'level': '9', 'location': {'type': 'planet', 'id': '1'}}}

    def player_country_id(self):
        return 0

    def country(self, _cid=None):
        return '0', {'events': {'anomalies': self.known}, 'government': {'council_agenda': 'x'}}

    def system_owner_map(self):
        return {'1': '0', '2': '4'}

    def fleets_of(self, _cid):
        return [{'fleet_id': 1, 'name': 'Columbus', 'class': 'shipclass_science_ship', 'system': 'S1'},
                {'fleet_id': 372, 'name': 'Explorer', 'class': 'shipclass_science_ship', 'system': 'S2'},
                {'fleet_id': 5, 'name': 'Navy', 'class': 'shipclass_military', 'system': 'S1'}]

    def _section(self, name):
        return {'planets': {'planet': self.planets}, 'deposit': {'5': {'type': 'd_minerals_3'}}, 'leaders': self.leaders,
                'fleet': {'1': {**self.fleet['1'], 'ships': ['1']}, '372': {**self.fleet['372'], 'ships': ['1611']}}}.get(name, {})

    def _system_name(self, sid):
        return f'System {sid}'

    def _leader_name(self, lid):
        return f'Leader {lid}'


class _Pipe:
    def __init__(self, refuse=()):
        self.calls, self.refuse = [], set(refuse)   # fleet ids, or (fleet id, planet id)

    def request(self, op, **kw):
        self.calls.append((op, kw))
        if kw.get('fleet_id') in self.refuse or (kw.get('fleet_id'), kw.get('planet_id')) in self.refuse:
            # the game adds its difficulty line to any refusal (seen live 2254.09)
            return {'ok': True, 'game_ok': False, 'output': 'game rejected the anomaly order: No route. The current Scientist finds this '
                                                            'Anomaly Hard (-4 levels), so the Anomaly will take 600 more days to research'}
        return {'ok': True, 'game_ok': True, 'output': 'accepted'}


def _ctx(s, pipe=None):
    return SimpleNamespace(snapshot=lambda *_a, **_k: s, pipe=lambda: pipe)


@pytest.fixture(autouse=True)
def _files(monkeypatch):
    monkeypatch.setattr(an, '_anomaly_levels', lambda: LEVELS)
    monkeypatch.setattr(an, '_research_days', lambda: DAYS)


def test_list_shows_known_anomalies_with_level_and_days_per_ship():
    out = an._list_anomalies(_ctx(_Snap(), _Pipe()))
    rows = {r['planet_id']: r for r in out['anomalies']}
    assert set(rows) == {11, 12}, 'ours only by default; a finished one and one we do not know of are left out'
    assert rows[11]['level'] == 2 and rows[11]['blocks_station'] == 'mining' and 'blocks_station' not in rows[12]
    ships = {x['fleet_id']: x['base_days'] for x in rows[11]['ships']}
    assert ships == {1: 80, 372: 120}   # level 3+1 against 2 -> two above; level 2 against 2 -> equal
    assert out['elsewhere'] == 1
    assert 99 not in {r['planet_id'] for r in an._list_anomalies(_ctx(_Snap(), _Pipe()), ours_only=False)['anomalies']}


def test_everywhere_lists_the_ones_outside_our_borders():
    rows = {r['planet_id']: r for r in an._list_anomalies(_ctx(_Snap(), _Pipe()), ours_only=False)['anomalies']}
    assert set(rows) == {11, 12, 21} and rows[21]['ours'] is False


def test_the_games_refusal_is_shown_per_ship_and_only_dry_runs_are_sent():
    p = _Pipe(refuse=[(372, 11)])
    out = an._list_anomalies(_ctx(_Snap(), p))
    row = out['anomalies'][0]
    assert [x['fleet_id'] for x in row['ships']] == [1] and row['refused'] == {'No route.': [372]}
    assert 'refused_everywhere' not in out
    assert p.calls and all(op == 'fleet_research_anomaly' and kw['dry_run'] is True for op, kw in p.calls)


def test_a_ship_refused_everywhere_is_said_once():
    out = an._list_anomalies(_ctx(_Snap(), _Pipe(refuse=[372, (1, 12)])))
    rows = {r['planet_id']: r for r in out['anomalies']}
    assert out['refused_everywhere'] == {372: 'No route.'}
    assert 'refused' not in rows[11] and rows[12]['refused'] == {'No route.': [1]}


def test_station_sites_come_first():
    s = _Snap(known=('12', '11', '14'))
    s.planets['14'] = {'anomaly': 'EASY_CAT', 'coordinate': {'origin': '1'}, 'name': 'Empty IV'}
    s.planets['11']['anomaly'] = 'MID_CAT'
    assert [r['planet_id'] for r in an._known_anomalies(s)] == [11, 14, 12]


def test_days_stay_inside_the_table_and_are_unknown_without_a_level(monkeypatch):
    assert an._base_days(10, 1) == 20 and an._base_days(1, 10) == 5760
    assert an._base_days(30, 1) == 20 and an._base_days(0, 10) == 5760
    assert an._base_days(None, 3) is None and an._base_days(3, None) is None
    monkeypatch.setattr(an, '_research_days', lambda: None)
    assert an._base_days(3, 3) is None


def test_order_passes_append_and_dry_run():
    p = _Pipe()
    r = an._research_anomaly(_ctx(_Snap(), p), 1, 11, append=True, dry_run=True)
    assert r['ok'] and r['dry_run'] is True and r['base_days'] == 80
    assert p.calls == [('fleet_research_anomaly', {'fleet_id': 1, 'planet_id': 11, 'append': True, 'dry_run': True})]


def test_order_for_an_anomaly_we_do_not_know_is_refused_without_asking_the_game():
    p = _Pipe()
    r = an._research_anomaly(_ctx(_Snap(), p), 1, 99)
    assert not r['ok'] and 'list_anomalies' in r['output'] and p.calls == []


def test_an_order_is_compared_before_and_after():
    assert actions_core._FACT_GROUPS_BY_ACTION['research_anomaly'] == ('fleets',)


def test_waiting_anomalies_need_a_ship_that_can_finish_one_in_a_year():
    w = an.anomalies_waiting(_Snap())
    assert w['count'] == 1 and w['blocking_stations'] == 1 and w['planets'][0]['planet_id'] == 11
    assert an.anomalies_waiting(_Snap(known=['12'])) is None    # level 10: 2160 days at best, no yearly nagging
    assert an.anomalies_waiting(_Snap(known=['21'])) is None    # not ours
    assert an.anomalies_waiting(_Snap(known=[])) is None


def test_waiting_anomalies_are_quiet_while_a_ship_works_on_them():
    assert an.anomalies_waiting(_Snap(auto='yes')) is None
    s = _Snap()
    s.fleet['372'] = {'current_order': {'research_anomaly_order': {}}}
    assert an.anomalies_waiting(s) is None


def test_the_last_ui_choice_is_not_the_running_automation():
    s = _Snap()
    s.fleet['1']['last_automation_settings'] = ['AUTOMATION_ANOMALIES']
    assert an.anomalies_waiting(s)['count'] == 1


def test_idle_report_and_peacetime_alerts_say_that_anomalies_wait(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_fleet_orders', lambda ctx, **kw: {'fleets': []})
    monkeypatch.setattr(actions_government, 'agenda_live', lambda ctx: {'ready': 0})
    rep = actions_reports._idle_report(_ctx(_Snap()))
    (item,) = [t for t in rep['todo'] if t['what'] == 'anomalies_waiting']
    assert 'research_anomaly' in item['hint'] and item['name']
    assert not [e for e in rep['errors'] if e.startswith('anomalies')]
    (alert,) = [a for a in T.alerts({'idle_report': {'todo': [item]}}) if 'anomal' in a['key']]
    assert alert['domain'] == 'science' and 'None' not in alert['text'] and 'list_anomalies' in alert['drill']


def test_levels_and_days_are_read_from_the_game_files(monkeypatch, tmp_path):
    monkeypatch.undo()
    (tmp_path / 'common' / 'anomalies').mkdir(parents=True)
    (tmp_path / 'common' / 'defines').mkdir()
    (tmp_path / 'common' / 'anomalies' / '1.txt').write_text(
        '@hard = 10\nA_CAT = { # x\n level = 3 }\nB_CAT = { level = @hard }\nC_CAT = { }\n', encoding='utf-8')
    (tmp_path / 'common' / 'anomalies' / '99_README_ANOMALIES.txt').write_text('# a = { level = 4 }\n', encoding='utf-8')
    (tmp_path / 'common' / 'defines' / '00_defines.txt').write_text(
        'NShip = {\n SCIENCE_SHIP_ANOMALY_RESEARCH_DAYS = { # equal level is middle (count of items / 2)\n'
        + ''.join(f'  {d} #{i} levels above\n' for i, d in enumerate(DAYS)) + ' }\n}\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(an, '_LEVELS', {})
    monkeypatch.setattr(an, '_DAYS', [])
    assert an._anomaly_levels() == {'A_CAT': 3, 'B_CAT': 10}
    assert an._research_days() == DAYS
