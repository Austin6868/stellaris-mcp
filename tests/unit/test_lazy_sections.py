"""Lazily parsed id-keyed sections (clausewitz.LazyMap) must read exactly like the eager parse.
Speed change 2026-12-04 (game_alerts 17 s -> ~1 s on a 53 MB late-game dump)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import clausewitz  # noqa: E402

DUMP = (b'date="2500.01.01"\n'
        b'country=\n{\n\t0=\n\t{\n\t\tname="A"\n\t\towned_planets={ 1 2 }\n\t\tbudget=\n\t\t{\n\t\t\tx=1\n\t\t}\n\t}\n'
        b'\t7=\n\t{\n\t\tname="B"\n\t}\n\t9=none\n}\n'
        b'planets=\n{\n\tplanet=\n\t{\n\t\t1=\n\t\t{\n\t\t\towner=0\n\t\t\tcolony=11\n\t\t}\n'
        b'\t\t2=\n\t\t{\n\t\t\towner=7\n\t\t\tcolony=12\n\t\t\tsub=\n\t\t\t{\n\t\t\t\towner=0\n\t\t\t}\n\t\t}\n\t}\n}\n'
        b'fleet=\n{\n\t5=\n\t{\n\t\tname="F"\n\t}\n}\n')


def _load(tmp_path):
    p = tmp_path / 'dump.txt'
    p.write_bytes(DUMP)
    return clausewitz.GamestateFile.load(p)


def _eager(gs, key):
    b, e = gs.index[key][0]
    return clausewitz._drop_gone(clausewitz.parse_bytes(gs.data[b:e])[key])


def test_lazy_equals_eager(tmp_path):
    gs = _load(tmp_path)
    for key in ('country', 'fleet'):
        lazy, ref = gs.section(key), _eager(gs, key)
        assert isinstance(lazy, clausewitz.LazyMap)
        last = list(ref)[-1]
        assert lazy.get(last) == ref[last]        # sparse access first (out of file order)
        assert last in lazy and len(lazy) == len(ref)
        assert list(lazy.keys()) == list(ref.keys())  # file order kept after a sparse load
        assert dict(lazy.items()) == ref
    planets, ref = gs.section('planets'), _eager(gs, 'planets')
    assert isinstance(planets['planet'], clausewitz.LazyMap)
    assert dict(planets['planet'].items()) == ref['planet']


def test_keys_matching_prefilters_on_the_entry_depth(tmp_path):
    import re
    gs = _load(tmp_path)
    P = gs.section('planets')['planet']
    # owner=0 also appears nested (4 tabs) inside planet 2; only the 3-tab field counts
    assert P.keys_matching(re.compile(rb'\n\t\t\towner=0\r?\n')) == ['1']


def test_destroyed_objects_are_left_out(tmp_path):
    """`<id>=none` = a destroyed object. As the string 'none' it is truthy, so `section.get(id) or {}` crashed
    (get_diplomacy after a country was destroyed, 2361.04)."""
    p = tmp_path / 'dump.txt'
    p.write_bytes(DUMP + b'truce=\n{\n\t1=none\n\t2=\n\t{\n\t\tname="T"\n\t\tsize=none\n\t}\n}\n'
                         b'leaders=\n{\n\t4=none\n}\n')
    gs = clausewitz.GamestateFile.load(p)
    country = gs.section('country')                     # lazy
    assert '9' not in country and country.get('9') is None and list(country) == ['0', '7']
    assert gs.section('truce') == {'2': {'name': 'T', 'size': 'none'}}  # eager; a named field keeps its none
    assert not gs.section('leaders')


def test_diplomacy_survives_a_destroyed_country(tmp_path):
    from stellaris_mcp.gamestate import Snapshot
    rel = b'\t\t\trelation=\n\t\t\t{\n\t\t\t\towner=0\n\t\t\t\tcountry=%d\n\t\t\t\tcontact=yes\n\t\t\t\tcommunications=yes\n\t\t\t}\n'
    p = tmp_path / 'dump.txt'
    p.write_bytes(
        b'date="2361.04.01"\nplayer=\n{\n\t{\n\t\tname="p"\n\t\tcountry=0\n\t}\n}\n'
        b'country=\n{\n\t0=\n\t{\n\t\tname="A"\n\t\tmilitary_power=10\n\t\trelations_manager=\n\t\t{\n'
        + rel % 7 + rel % 9 +
        b'\t\t}\n\t}\n\t7=\n\t{\n\t\tname="B"\n\t\ttype="default"\n\t\tmilitary_power=5\n\t}\n\t9=none\n}\n')
    d = Snapshot(p).diplomacy()
    assert [r['country_id'] for r in d['relations']] == ['7']
    assert d['destroyed_country_ids'] == ['9']
