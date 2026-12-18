"""demolish_district (minister gap, 2026-12-18): remove one level of a district, as the planet view's demolish button does.

Game facts (static, 4.6.2, docs/re_notes.md): the command's validator only asks "does this colony have a district of this
type" - it takes no reason argument and checks neither ownership nor `can_demolish = no` (common/districts), and it calls
a virtual on the type pointer, so a null type crashes. The filters the UI applies therefore live here and in the bridge.
Save facts (2239 dump): districts.<id> = {type, level, zone_slots}; one entry per type on a colony, level = how many."""
import re
from pathlib import Path

import pytest

from stellaris_mcp import actions_planets as ap

ROOT = Path(__file__).resolve().parents[2]


class _Snap:
    def player_country_id(self):
        return 0

    def _section(self, name):
        return {'planets': {'planet': {'7': {'owner': '0', 'colony': '70'}, '8': {'owner': '3', 'colony': '80'},
                                       '9': {'owner': '0'}}},
                'colony': {'70': {'districts': ['1', '2', '3']}, '80': {'districts': ['4']}},
                'districts': {'1': {'type': 'district_city', 'level': '3', 'zone_slots': []},
                              '2': {'type': 'district_mining', 'level': '0', 'zone_slots': []},
                              '3': {'type': 'district_crashed_slaver_ship', 'level': '1', 'zone_slots': []},
                              '4': {'type': 'district_city', 'level': '2', 'zone_slots': []}},
                'zone_slots': {}, 'zones': {}}.get(name)


class _Pipe:
    def __init__(self):
        self.calls = []

    def demolish_district(self, planet_id, district_type, dry_run=False):
        self.calls.append((planet_id, district_type, dry_run))
        return {'ok': True, 'game_ok': True, 'output': 'game accepts demolishing one district_city'}


class _Ctx:
    def __init__(self):
        self._p = _Pipe()

    def snapshot(self, *_a, **_k):
        return _Snap()

    def pipe(self):
        return self._p


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(ap, '_no_demolish_types', lambda *_a, **_k: {'district_crashed_slaver_ship'})
    return _Ctx()


def test_no_demolish_types_come_from_the_definition_files(tmp_path):
    (tmp_path / '00_DOCUMENTATION.txt').write_text('# district_example = {\n# \tcan_demolish = no\n# }\n', encoding='utf-8')
    (tmp_path / 'a.txt').write_text(
        'district_city = {\n\tbase_buildtime = 480\n}\n\n'
        'district_wreck = {\n\tcan_demolish = no\t\t# stays\n}\n\n'
        'district_farm = {\n\t# can_demolish = no\n\tcan_demolish = yes\n}\n', encoding='utf-8')
    assert ap._no_demolish_types(tmp_path) == {'district_wreck'}


def test_dry_run_asks_the_game_and_reports_the_level(ctx):
    out = ap._demolish_district(ctx, 7, 'district_city', dry_run=True)
    assert ctx._p.calls == [(7, 'district_city', True)]
    assert out['ok'] is True and out['dry_run'] is True
    assert out['level_before'] == 3
    assert 'one level' in out['note']


@pytest.mark.parametrize(('planet', 'dtype', 'needle'), [
    (8, 'district_city', 'not ours'),                 # another empire's colony: the game's validator would accept it
    (9, 'district_city', 'not ours'),                 # ours but no colony
    (7, 'district_generator', 'no district_generator'),   # type not on the planet
    (7, 'district_mining', 'no district_mining'),     # entry exists at level 0
    (7, 'district_crashed_slaver_ship', 'can_demolish'),  # the UI shows no demolish button
])
def test_refused_before_the_game_is_asked(ctx, planet, dtype, needle):
    with pytest.raises(ValueError, match=needle):
        ap._demolish_district(ctx, planet, dtype, dry_run=True)
    assert ctx._p.calls == []


def test_action_is_registered_as_a_write():
    src = (ROOT / 'mcp_server/stellaris_mcp/actions_planets.py').read_text(encoding='utf-8')
    m = re.search(r"@action\('demolish_district',\s*'([^']*)'", src)
    assert m and '会改动游戏' in m.group(1)


class _SeqCtx(_Ctx):
    """The snapshot after the command shows `after` levels of district_city."""
    def __init__(self, after):
        super().__init__()
        self._after, self._n = after, 0

    def snapshot(self, *_a, **_k):
        self._n += 1
        snap = _Snap()
        if self._n > 1:
            base = snap._section
            snap._section = lambda name: ({**base('districts'), '1': {'type': 'district_city', 'level': str(self._after)}}
                                          if name == 'districts' else base(name))
        return snap


def test_real_call_reports_the_level_after(monkeypatch):
    monkeypatch.setattr(ap, '_no_demolish_types', lambda *_a, **_k: set())
    out = ap._demolish_district(_SeqCtx(2), 7, 'district_city')
    assert out['ok'] is True and out['level_before'] == 3 and out['level_after'] == 2 and out['demolished'] is True


def test_real_call_that_changes_nothing_is_not_reported_as_done(monkeypatch):
    # "orders that silently do nothing": the validator said yes but the level did not move
    monkeypatch.setattr(ap, '_no_demolish_types', lambda *_a, **_k: set())
    out = ap._demolish_district(_SeqCtx(3), 7, 'district_city')
    assert out['ok'] is False and out['demolished'] is False and 'nothing was' in out['output']


# ---- native side: static checks on the bridge source ----
def _raw_body():
    src = (ROOT / 'native/src/planet_build.cpp').read_text(encoding='utf-8')
    i = src.index('int demolish_district_raw(')
    return src[i:src.index('\nint ', i + 10)] if '\nint ' in src[i + 10:] else src[i:i + 4000]


def test_bridge_never_hands_the_validator_a_null_type_or_a_foreign_planet():
    body = _raw_body()
    assert '__try' in body and '__except' in body
    owner, find, null, vt = (body.find(s) for s in ('pi.owner != player', 'db_find(G.district_db', 'if (!dtype)', 'G.demolish_vtbl'))
    assert -1 < owner < find < null < vt, 'order must be: ownership, type lookup, null check, then build the command'
    assert 'delete_obj' not in body and 'G.alloc(0x18)' not in body, 'the command owns no buildable object: nothing to construct or free'


def test_signature_op_and_health_check_are_wired():
    sig = (ROOT / 'native/src/signatures.h').read_text(encoding='utf-8')
    assert 'kDistrictDemolishUi' in sig and re.search(r'kDduVtbl\s*=\s*0x0?f\b', sig)
    cpp = (ROOT / 'native/src/planet_build.cpp').read_text(encoding='utf-8')
    assert 'find_one("DistrictDemolishUi"' in cpp or 'kDistrictDemolishUi' in cpp
    assert '"demolish_district"' in (ROOT / 'native/src/ipc.cpp').read_text(encoding='utf-8')
    assert "'demolish_district'" in (ROOT / 'mcp_server/stellaris_mcp/pipe.py').read_text(encoding='utf-8')
    assert 'demolish_district: bogus planet rejected' in (ROOT / 'tools/health_check.py').read_text(encoding='utf-8')
