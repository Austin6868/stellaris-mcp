"""Minister 2256: 1) survey_system {append: true} replaced the whole queue and still came back confirmed: the survey command
keeps `append` at +0x3c (the build command has its kind byte there and append at +0x3d); 2) a queued special project had no
name in the order list; 3) the dropped-order line advised to re-issue an outpost in a system another empire had taken."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_alerts as A  # noqa: E402
from stellaris_mcp import actions_core as core  # noqa: E402
from stellaris_mcp import actions_expansion as ax  # noqa: E402
from stellaris_mcp.gamestate import Snapshot  # noqa: E402


def test_survey_and_build_keep_append_in_different_fields():
    src = (ROOT / 'native' / 'src' / 'fleet.cpp').read_text(encoding='utf-8')
    body = src[src.index('int target_raw('):src.index('int stance_raw(')]
    assert re.search(r'c\[0x3c\] = survey \? \(append \? 1 : 0\) : kind;', body)
    assert re.search(r'c\[0x3d\] = !survey && append \? 1 : 0;', body)


def _snap_with_queue(ids):
    class S:
        def _section(self, name):
            return {'7': {'order': {'survey_planet_order': [{'order_id': str(i)} for i in ids]}}} if name == 'fleet' else {}
    return S()


def test_an_append_that_dropped_the_queue_is_reported():
    before = core._queued_order_ids(_snap_with_queue([3, 4, 5]), 7)
    assert before == {'3', '4', '5'}
    assert core._append_lost_orders(before, _snap_with_queue([3, 4, 5, 6]), 7) is None
    assert '3 order(s)' in core._append_lost_orders(before, _snap_with_queue([9]), 7)
    assert core._append_lost_orders(set(), _snap_with_queue([9]), 7) is None


def test_queued_project_is_named(monkeypatch):
    monkeypatch.setattr(ax, '_special_projects', lambda s: [
        {'project_id': 19, 'what': 'AUTOMATED_SHIPYARD_PROJECT', 'title': 'Repair Automated Shipyard', 'system': 'Zoldiore'}])

    class S(Snapshot):
        def __init__(self):
            pass

    row = S()._order_row('collect_data_fleet_order', {'special_project': '19', 'order_id': '117'})
    assert row == {'order': 'collect_data_fleet_order', 'project_id': 19, 'project': 'Repair Automated Shipyard', 'system': 'Zoldiore'}
    assert S()._order_row('collect_data_fleet_order', {'special_project': '4'}) == {'order': 'collect_data_fleet_order', 'project_id': 4}


class _Map:
    def __init__(self, owner, known=('406',), contacts=('0', '12')):
        self._o, self._k, self._c = owner, set(known), set(contacts)

    def player_country_id(self):
        return '0'

    def system_owner_map(self):
        return {'406': self._o} if self._o else {}

    def known_system_ids(self):
        return self._k

    def known_country_ids(self):
        return self._c

    def countries(self):
        return {'12': {'name': {'key': 'Nharr Cooperative', 'literal': 'yes'}}}

    def _section(self, name):
        return {'planet': {'99': {'coordinate': {'origin': '406'}}}} if name == 'planets' else {}


def test_dropped_order_names_the_empire_that_took_the_system():
    d = {'fleet_id': '1', 'fleet': 'Mekong', 'planet_id': '99', 'system': 'Vhallas', 'class': 'shipclass_starbase', 'kind': 'outpost',
         'last_queued': '2256.02.08', 'noticed': '2256.03.20', 'influence_when_noticed': 262.0}
    r = A._with_present_owner(_Map('12'), [d])[0]
    assert r['taken_by'] == 'Nharr Cooperative' and 'taken_by' not in d
    t = A.dropped_order_text(r)
    assert 'now belongs to Nharr Cooperative' in t and 'influence' not in t
    assert 're-check with outpost' not in t
    # ours, unclaimed, or not on our map: nothing is said about an owner
    for m in (_Map('0'), _Map(None), _Map('12', known=())):
        assert 'taken_by' not in A._with_present_owner(m, [d])[0]
    # an empire without communications is not named
    assert 'Nharr' not in A._with_present_owner(_Map('12', contacts=('0',)), [d])[0]['taken_by']
    # an owner from an earlier report is not kept once the system is free again
    assert 'taken_by' not in A._with_present_owner(_Map(None), [dict(d, taken_by='X')])[0]


def test_the_cut_off_part_of_a_long_queue_is_summed_up():
    """A 43-order survey queue showed its first 8 orders only: an appended survey could not be checked (minister, 2256.06)."""
    from stellaris_mcp.gamestate import Snapshot
    rows = ([{'order': 'survey_planet_order', 'system': 'Lothandra', 'planet_id': i} for i in range(3)]
            + [{'order': 'research_anomaly_order', 'system': 'Zed'}]
            + [{'order': 'survey_planet_order', 'system': 'Elissa', 'planet_id': i} for i in range(21)]
            + [{'order': 'build_orbital_station_order', 'class': 'shipclass_starbase', 'system': 'Elissa'}, {'order': 'move_order'}])
    assert Snapshot._queue_rest(rows) == ['3x survey_planet_order in Lothandra', '1x research_anomaly_order in Zed',
                                          '21x survey_planet_order in Elissa',
                                          '1x build_orbital_station_order (shipclass_starbase) in Elissa', '1x move_order']
    assert Snapshot._queue_rest([]) == []
