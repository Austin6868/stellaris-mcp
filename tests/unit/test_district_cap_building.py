"""District-cap buildings at the total district cap (minister 2224.05: Earth's finished building_generator_districts_1,
400 minerals, added no district: the colony was at "This Colony can only support N Districts"). building_defs reports
district_max_add; list_build_options warns, build kind=building refuses unless accept_district_cap."""
import pytest

from stellaris_mcp import actions_planets as ap
from stellaris_mcp import building_defs

TOTAL_CAP = 'game rejected the district: This Colony can only support 19 Districts'
TYPE_CAP = 'game rejected the district: This Colony can only support 0 District(s) of this type'


def _game(tmp_path):
    c = tmp_path / 'common'
    (c / 'buildings').mkdir(parents=True, exist_ok=True)
    (c / 'scripted_variables').mkdir(exist_ok=True)
    (c / 'buildings' / '00_b.txt').write_text('''
@b1_max_districts_add = 2
building_generator_districts_1 = {
	resources = { upkeep = { energy = 2 } }
	planet_modifier = { district_generator_max_add = @b1_max_districts_add }
}
building_cap_total = { planet_modifier = { planet_max_districts_add = 2 } }
building_lab = { planet_modifier = { job_researcher_add = 100 district_mining_max_add = 1 } }
''', encoding='utf-8')
    (c / 'scripted_variables' / '00_v.txt').write_text('', encoding='utf-8')
    return tmp_path


def test_defs_report_district_max_add(tmp_path):
    r = building_defs.describe(['building_generator_districts_1', 'building_cap_total'], _game(tmp_path))
    assert r['building_generator_districts_1']['district_max_add'] == {'district_generator': 2}
    assert r['building_generator_districts_1']['adds_jobs'] is False
    assert 'district_max_add' not in r['building_cap_total']   # planet_max_districts_add is the total cap, not a type


def test_useless_only_at_total_cap():
    info = {'district_max_add': {'district_generator': 2}, 'adds_jobs': False}
    w = ap._district_cap_useless(info, {'district_generator': TOTAL_CAP})
    assert w and '19' in w and 'district_generator' in w
    assert ap._district_cap_useless(info, {'district_generator': TYPE_CAP}) is None    # the type cap is what it raises
    assert ap._district_cap_useless(info, {'district_generator': 'ok'}) is None
    assert ap._district_cap_useless(info, {}) is None
    jobs = {'district_max_add': {'district_mining': 1}, 'adds_jobs': True}
    assert ap._district_cap_useless(jobs, {'district_mining': TOTAL_CAP}) is None      # it still adds jobs


class _Pipe:
    def __init__(self, msg):
        self.msg, self.built = msg, []

    def build_dry_batch(self, kind, types, planet_id=None, **kw):
        assert kind == 'district'
        return {'results': {t: {'msg': self.msg} for t in types}}

    def build_building(self, *a, **kw):
        self.built.append(a)
        return {'game_ok': True, 'output': 'ok'}


class _Snap:
    def _section(self, name):
        return {'1': {'zone': 7}} if name == 'zone_slots' else {}


def _ctx(tmp_path, pipe, monkeypatch):
    monkeypatch.setattr(ap, '_planet_zone_layout',
                        lambda s, pid: ({}, [{'district_id': 3, 'district_type': 'district_generator',
                                              'slots': [{'slot_id': 1, 'zone_type': 'zone_energy'}]}]))
    monkeypatch.setattr(ap, '_empire_for_jobs', lambda s: None)

    class Cfg:
        GAME_DIR = _game(tmp_path)

    class C:
        config = Cfg

        def pipe(self):
            return pipe

        def snapshot(self, age):
            return _Snap()
    return C()


@pytest.mark.parametrize('dry', [True, False])
def test_build_refuses_at_total_cap(tmp_path, monkeypatch, dry):
    p = _Pipe(TOTAL_CAP)
    ctx = _ctx(tmp_path, p, monkeypatch)
    monkeypatch.setattr(ap, '_queued_count', lambda *a: 0)
    with pytest.raises(ValueError, match='accept_district_cap'):
        ap._build(ctx, 'building', planet_id=5, zone_id=7, type='building_generator_districts_1', dry_run=dry)
    assert p.built == []


def test_build_allowed_below_cap_or_accepted(tmp_path, monkeypatch):
    p = _Pipe(TYPE_CAP)
    ctx = _ctx(tmp_path, p, monkeypatch)
    assert ap._build(ctx, 'building', planet_id=5, zone_id=7, type='building_generator_districts_1', dry_run=True)['ok']
    p2 = _Pipe(TOTAL_CAP)
    ctx2 = _ctx(tmp_path, p2, monkeypatch)
    assert ap._build(ctx2, 'building', planet_id=5, zone_id=7, type='building_generator_districts_1', dry_run=True,
                     accept_district_cap=True)['ok']
    assert len(p.built) == 1 and len(p2.built) == 1
