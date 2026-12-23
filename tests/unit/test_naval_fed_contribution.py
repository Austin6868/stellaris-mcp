"""Minister 2407.01: naval capacity fell 589 -> 530 and naval_capacity_breakdown could not say why. The cause was the
federation law fleet_contribution_low (common/federation_laws: federation_fleet_contribution_factor = 0.1): members
transfer 10% of their naval capacity to the federation fleet (589 x 0.9 = 530). The breakdown must name the law, the
share, the cap before the transfer and when the law was enacted, and take the share out of implied_mult."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_war  # noqa: E402
from test_naval_capacity_breakdown import _Console, _Snap  # noqa: E402

_LAWS = {'fleet_contribution_none': 0.0, 'fleet_contribution_low': 0.1, 'fleet_contribution_medium': 0.2,
         'fleet_contribution_high': 0.3, '@cooldown': 3600}


class _FedSnap(_Snap):
    date = '2407.04.01'

    def __init__(self, law='fleet_contribution_low', in_fed=True, **kw):
        super().__init__(leader=3, **kw)
        self.law, self.in_fed = law, in_fed

    def country(self, _cid):
        c = {'government': {'council_positions': [11]}, 'used_naval_capacity': 565.0}
        if self.in_fed:
            c['federation'] = 0
        return '0', c

    def _section(self, name):
        if name == 'federation':
            return {'0': {'name': {'key': 'Galactic Concord'}, 'members': [16777221, 0, 16777218],
                          'federation_progression': {
                              'laws': {'law_category_fleet_contribution': self.law, 'law_category_other': 'x'},
                              'timed_modifier': {'items': [
                                  {'modifier': 'something_else', 'days': 10},
                                  {'modifier': 'federation_law_category_fleet_contribution_cooldown', 'days': 3421}]}}}}
        return super()._section(name)


def test_contribution_block(monkeypatch):
    monkeypatch.setattr(actions_war, '_fed_contribution_laws', lambda: _LAWS)
    r = actions_war._fed_contribution(_FedSnap(), _FedSnap().country(0)[1])
    assert r['law'] == 'fleet_contribution_low' and r['factor'] == 0.1 and r['name'] == 'Galactic Concord'
    assert r['members'] == ['16777221', '0', '16777218']
    assert r['law_change_cooldown_days_left'] == 3421
    assert r['enacted_est'] == '2406.10.02'  # 179 days before 2407.04.01
    assert actions_war._fed_contribution(_FedSnap(in_fed=False), {}) is None


class _Pipe530:
    def request(self, op, **_):
        return {'naval_capacity_max': 530, 'wars': 0}


class _Ctx:
    def __init__(self, snap, add):
        self.s, self.console = snap, _Console(add)

    def snapshot(self, _age=60):
        return self.s

    def pipe(self):
        return _Pipe530()


def test_breakdown_names_the_law_and_corrects_implied_mult(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_war, '_naval_history_path', lambda: tmp_path / 'h.json')
    monkeypatch.setattr(actions_war, '_job_naval_values', lambda: {})
    monkeypatch.setattr(actions_war, '_fed_contribution_laws', lambda: _LAWS)
    monkeypatch.setattr(actions_war, '_naval_add_sources', lambda s: {'sources': [], 'total': 0.0, 'unresolved': []})
    actions_war._naval_add_cache.clear()
    r = actions_war._naval_capacity_breakdown(_Ctx(_FedSnap(), 403.5))
    fc = r['federation_contribution']
    assert fc['max_before_contribution_est'] == 589 and fc['transferred_est'] == 59
    assert r['implied_mult'] == round(530 / 0.9 / (50 + 404) - 1, 3)
    line = [x for x in r['explain'] if 'fleet_contribution_low' in x][0]
    assert '10%' in line and 'transferred to the federation' in line and '2406.10.02' in line, line
    # the change is reported month over month
    s2 = _FedSnap(law='fleet_contribution_none')
    s2.date = '2407.05.01'
    r2 = actions_war._naval_capacity_breakdown(_Ctx(s2, 403.5))
    assert r2['since_last_record']['federation_contribution'] == [0.1, 0.0]
    assert 'max_before_contribution_est' not in r2['federation_contribution']
    assert any('no naval capacity transferred' in x for x in r2['explain'])


@pytest.mark.game_files
def test_real_law_file():
    actions_war._fed_contribution_laws.cache_clear()
    d = actions_war._fed_contribution_laws()
    assert d['fleet_contribution_low'] == 0.1 and d['fleet_contribution_none'] == 0.0 and d['@cooldown'] == 3600
