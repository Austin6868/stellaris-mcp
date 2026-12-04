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
    return clausewitz.parse_bytes(gs.data[b:e])[key]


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
