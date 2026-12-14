"""list_factions: only our factions, fields mapped, no factions -> empty list."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_factions  # noqa: E402


class Snap:
    date = '2211.01.13'

    def __init__(self, factions):
        self._f = factions

    def player_country_id(self):
        return '0'

    def _section(self, key):
        return self._f if key == 'pop_factions' else {}


class Ctx:
    def __init__(self, snap):
        self._s = snap

    def snapshot(self, max_age_s=None):
        return self._s


def _fac(country, ftype='progressive'):
    return {'country': country, 'type': ftype, 'name': {'key': 'Free_Thought'}, 'support_percent': '0.513',
            'support_power': '42.99935', 'faction_approval': '0.95', 'members': ['1', '2', '3'],
            'last_month_pops': '16', 'pops_change': '16'}


def test_only_player_factions_and_fields(monkeypatch):
    monkeypatch.setattr(actions_factions, '_type_demands',
                        lambda t: ({'title': 'X', 'fulfilled_effect': 10.0, 'unfulfilled_effect': -15.0, 'met': None},))
    out = actions_factions._list_factions(Ctx(Snap({'9': _fac('0'), '1': _fac('16777218', 'imperialist')})))
    assert [r['faction_id'] for r in out['factions']] == [9]
    r = out['factions'][0]
    assert r['type'] == 'progressive' and r['support_percent'] == 0.513 and r['approval'] == 0.95
    assert r['member_pop_groups'] == 3 and r['pops_change'] == 16.0
    assert r['demands'][0]['met'] is None and 'not evaluated' not in out['note'] and 'met is null' in out['note']
    assert out['snapshot_date'] == '2211.01.13'


def test_no_factions_is_empty():
    assert actions_factions._list_factions(Ctx(Snap({})))['factions'] == []
