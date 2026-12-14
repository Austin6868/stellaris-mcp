"""Hook output gating (watchlist worktree / stale / dedupe gates) and compact_hooks role + sessionstart handling."""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'mcp_server'))

import compact_hooks as CH  # noqa: E402
import watchlist as W  # noqa: E402  (tools/watchlist.py: imports stellaris_mcp config only, no pipe connection)

WT = {'cwd': 'C:\\Repo\\.Claude\\Worktrees\\x'.replace('Worktrees', 'worktrees').replace('.Claude', '.claude')}


def test_worktree_gate():
    assert W.is_worktree_session(WT, env={})
    assert W.is_worktree_session({'cwd': 'C:/a/.claude/worktrees/b'}, env={})
    assert not W.is_worktree_session({'cwd': 'C:/a/stellaris-mcp'}, env={})
    assert not W.is_worktree_session({}, env={})
    assert not W.is_worktree_session(WT, env={'STELLARIS_WATCHLIST_HOOK': 'always'})


def test_stale_gate(tmp_path):
    now = time.time()
    assert 'missing' in W.stale_notice(tmp_path / 'none.txt', now)
    f = tmp_path / 'dump.txt'
    f.write_text('x')
    assert W.stale_notice(f, now) is None
    old = now - 7 * 3600
    os.utime(f, (old, old))
    assert 'stale' in W.stale_notice(f, now)


def test_dedupe(tmp_path):
    first = W.dedupe_text('line one\nline two', 's1', tmp_path)
    assert first == 'line one\nline two'
    second = W.dedupe_text('line one\nline two', 's1', tmp_path)
    assert second.startswith('[watchlist] unchanged') and 'line one' in second
    assert W.dedupe_text('changed', 's1', tmp_path) == 'changed'
    assert W.dedupe_text('line one\nline two', None, tmp_path) == 'line one\nline two'
    assert W.dedupe_text('line one\nline two', None, tmp_path) == 'line one\nline two'


def test_role_selection():
    assert CH.role_of(WT) == 'toolmaker'
    assert CH.role_of({'cwd': 'C:/a/stellaris-mcp'}) == 'minister'
    assert CH.role_of({}) == 'minister'
    assert len(CH.precompact_text({}, Path('h'))) < 900


def test_sessionstart(tmp_path):
    hd = tmp_path / 'handoff'
    hd.mkdir()
    marker = tmp_path / 'stellaris_watchlist_last_s9.txt'
    marker.write_text('abc')
    assert CH.sessionstart_text({'source': 'startup', 'session_id': 's9'}, hd, tmp_path) == ''
    assert marker.exists()
    out = CH.sessionstart_text({'source': 'compact', 'session_id': 's9', 'cwd': 'C:/a'}, hd, tmp_path)
    assert 'minister.md' in out and 'does not exist' in out and not marker.exists()
    (hd / 'minister.md').write_text('X' * 7000, encoding='utf-8')
    out = CH.sessionstart_text({'source': 'compact', 'cwd': 'C:/a'}, hd, tmp_path)
    assert out.endswith('...[truncated]') and len(out) < 6300


def test_handoff_dir_from_payload_cwd(tmp_path):
    assert CH.handoff_dir_of({'cwd': str(tmp_path)}) == tmp_path / '.claude' / 'handoff'
    assert CH.handoff_dir_of({}) == Path(os.getcwd()) / '.claude' / 'handoff'
    (tmp_path / '.claude' / 'handoff').mkdir(parents=True)
    (tmp_path / '.claude' / 'handoff' / 'minister.md').write_text('hello', encoding='utf-8')
    out = CH.sessionstart_text({'source': 'compact', 'cwd': str(tmp_path)}, tmpdir=tmp_path)
    assert 'hello' in out and str(tmp_path) in out


def test_registered_role_beats_the_cwd(tmp_path):
    roles = tmp_path / 'state' / 'roles.json'
    home = tmp_path / 'main'
    pm = {**WT, 'session_id': 'pm-1'}
    assert CH.role_of(pm, roles) == 'toolmaker' and W.is_worktree_session(pm, env={}, roles=roles)
    CH.set_role('pm-1', 'minister', home, roles)
    assert CH.role_of(pm, roles) == 'minister'
    assert not W.is_worktree_session(pm, env={}, roles=roles)
    assert CH.handoff_dir_of(pm, roles) == home / '.claude' / 'handoff'
    # other sessions in the same worktree keep the cwd rule, and so does a broken registry entry
    assert CH.role_of({**WT, 'session_id': 'tm-1'}, roles) == 'toolmaker'
    roles.write_text('{"pm-1": {"role": "emperor"}}', encoding='utf-8')
    assert CH.role_of(pm, roles) == 'toolmaker'
    CH.set_role('pm-1', 'toolmaker', None, roles)
    assert W.is_worktree_session({'cwd': 'C:/a/stellaris-mcp', 'session_id': 'pm-1'}, env={}, roles=roles)
    assert CH.set_role('pm-1', 'clear', None, roles) == {}
    roles.write_text('not json', encoding='utf-8')
    assert CH.load_roles(roles) == {} and CH.role_of(pm, roles) == 'toolmaker'
