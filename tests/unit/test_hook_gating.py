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
    assert second.startswith('[watchlist] unchanged') and '2 lines' in second
    changed = W.dedupe_text('changed', 's1', tmp_path)  # new line shown, the two old lines named as cleared
    assert changed.startswith('changed') and 'cleared' in changed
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
    (hd / 'minister.md').write_text('TITLE' + 'X' * 7000 + '## newest state', encoding='utf-8')
    out = CH.sessionstart_text({'source': 'compact', 'cwd': 'C:/a'}, hd, tmp_path)
    # handoffs that append dated sections keep the newest state at the end: head and tail both survive
    assert 'TITLE' in out and out.endswith('## newest state') and 'chars cut' in out and len(out) < 6400


def test_registered_handoff_file(tmp_path, monkeypatch):
    # 2026-12-23: the minister (cwd = a worktree) cannot write the main checkout and keeps its handoff elsewhere
    monkeypatch.setenv('STELLARIS_MCP_STATE', str(tmp_path / 'state'))
    f = tmp_path / 'notes' / 'minister_handoff.md'
    f.parent.mkdir()
    f.write_text('real minister state', encoding='utf-8')
    CH.set_role('pm-2', 'minister', tmp_path / 'main', file=f)
    pm = {**WT, 'session_id': 'pm-2', 'source': 'compact'}
    assert CH.handoff_file_of(pm, 'minister') == f
    assert 'real minister state' in CH.sessionstart_text(pm, tmpdir=tmp_path) and str(f) in CH.precompact_text(pm)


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


def test_hook_cache_is_per_checkout(tmp_path):
    """2026-12-18: a hook run from a worktree (old campaign-6 watchlist.json) wrote its text into the one cache file every
    checkout shared; the minister's next hook could serve it as 'the previous snapshot'. Cache and lock carry the checkout."""
    a = W.cache_file(Path('C:/Repos/x'), tmp_path)
    b = W.cache_file(Path('C:/Repos/x/.claude/worktrees/y'), tmp_path)
    assert a != b and a.parent == tmp_path == b.parent
    assert a == W.cache_file(Path('c:\\repos\\X\\'), tmp_path)  # same checkout, other spelling
    assert W.cache_file(Path('C:/Repos/x'), tmp_path, 'refresh.lock') != W.cache_file(Path('C:/Repos/x/w'), tmp_path, 'refresh.lock')
    src = (ROOT / 'tools' / 'watchlist.py').read_text(encoding='utf-8')
    assert "'stellaris_watchlist_cache.json'" not in src and "'stellaris_watchlist_refresh.lock'" not in src


def test_subagent_reminders_do_not_consume_the_parents(tmp_path):
    """A tool call inside a subagent carries agent_id (Claude Code hooks reference, common input fields). Whether it also
    carries the parent's session_id is not documented, so the dedupe state is keyed by both: a steward subagent's first
    reminder is full, and it leaves the top level's diff untouched."""
    assert W.dedupe_key({'session_id': 's1'}) == 's1'
    assert W.dedupe_key({'session_id': 's1', 'agent_id': 'a9'}) != W.dedupe_key({'session_id': 's1'})
    assert W.dedupe_key({'session_id': 's1', 'agent_id': 'a9'}) != W.dedupe_key({'session_id': 's1', 'agent_id': 'b2'})
    assert W.dedupe_key({}) is None and W.dedupe_key({'agent_id': 'a9'}) is None
    text = '【关注清单】\n  ⚠ [w1] 采矿站：到期 2232.03.01\n  · [w2] 研究协议：2240.01.01'
    first = W.dedupe_text(text, W.dedupe_key({'session_id': 's1'}), tmp_path)
    assert first == text
    sub = W.dedupe_text(text, W.dedupe_key({'session_id': 's1', 'agent_id': 'a9'}), tmp_path)
    assert sub == text  # the subagent's first reminder is the full one
    again = W.dedupe_text(text, W.dedupe_key({'session_id': 's1'}), tmp_path)
    assert again != text and 'w2' not in again  # the top level still gets only its diff
    src = (ROOT / 'tools' / 'watchlist.py').read_text(encoding='utf-8')
    assert "dedupe_text(text, payload.get('session_id')" not in src
