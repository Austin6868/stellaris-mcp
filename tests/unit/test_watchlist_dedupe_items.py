"""Per-item reminder dedupe (tools/watchlist.py dedupe_text) in the real render formats, and the compaction reset."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'mcp_server'))

import compact_hooks as CH  # noqa: E402
import watchlist as W  # noqa: E402


def block(date='2231.07.27', note13='energy sold 40/mo', stock='2454', extra_up=True, due=True, plan_step=True):
    lines = [f'【盯办清单】快照 {date}：']
    if due:
        lines.append(f'  ⚠ #7 Alloys low - alloys {stock} < 500')
        lines.append('  ⚠ #8 Food - food 10 < 50')
    lines.append(f'  • #13 Economy: {note13}')
    lines.append('  • #24 Capital upgrade queued')
    lines.append('  • #25 Constructors')
    lines.append('  （另有 3 条正常：#1, #2, #3）')
    lines.append(f'【作战 / 施政计划】快照 {date}（plan_show 看全部）')
    lines.append('  #4 Take Gloas（已完成 1 步）')
    if plan_step:
        lines.append('    ▶ 第 2 步到期：move fleet — why')
    lines.append('【可以升级的（只提醒，自己权衡；WATCH = 会吃掉亏损资源的库存）】')
    lines.append(' empty_zone_slots: 5 - Earth 1 [build_zone]')
    if extra_up:
        lines.append(' fleet_upgrades: 2 fleets')
    lines.append(f'【舰队停滞】快照 {date}：1 支该动没动的舰队')
    lines.append('  ⚠ 99 Fleet X 停在 Sol 自 2231.01.01（180 天），指令 none；应在移动：escort')
    return '\n'.join(lines)


def test_first_call_is_full(tmp_path):
    t = block()
    assert W.dedupe_text(t, 's1', tmp_path) == t


def test_nothing_changed_one_line_with_counts(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    out = W.dedupe_text(block(), 's1', tmp_path)
    assert out.count('\n') == 0 and out.startswith('[watchlist] unchanged since the last reminder in this session')
    assert '5 watch items (2 due)' in out  # 2 due + 3 reminders; the quiet-count line is not counted
    assert '1 plan (1 due)' in out and '2 upgrade reminders' in out and '1 stalled fleet' in out


def test_one_item_changed(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    out = W.dedupe_text(block(note13='energy sold 20/mo'), 's1', tmp_path)
    lines = out.split('\n')
    assert lines[0].startswith('【盯办清单】') and 'energy sold 20/mo' in lines[1]
    assert len(lines) == 3
    assert lines[2].startswith('[watchlist] not repeated')
    assert '4 watch items (2 due)' in lines[2] and '1 plan (1 due)' in lines[2]
    assert '2 upgrade reminders' in lines[2] and '1 stalled fleet' in lines[2] and 'watchlist_check' in lines[2]


def test_header_only_volatile_change_is_unchanged(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    out = W.dedupe_text(block(date='2231.08.27'), 's1', tmp_path)
    assert out.startswith('[watchlist] unchanged') and '\n' not in out


def test_stalled_age_counter_is_volatile_but_a_stock_value_is_not(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    t = block().replace('（180 天）', '（210 天）')
    assert W.dedupe_text(t, 's1', tmp_path).startswith('[watchlist] unchanged')
    out = W.dedupe_text(block(stock='400'), 's1', tmp_path)
    assert 'alloys 400 < 500' in out and 'not repeated' in out


def test_removed_item_is_named(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    out = W.dedupe_text(block(extra_up=False), 's1', tmp_path)
    assert '[watchlist] cleared since the last reminder: fleet_upgrades: 2 fleets' in out
    assert '【可以升级的' not in out  # header not repeated without an item
    assert 'not repeated' in out


def test_cleared_cap_and_length(tmp_path):
    big = '\n'.join(['【可以升级的（只提醒）】'] + [f' k{i}: ' + 'x' * 100 for i in range(8)])
    W.dedupe_text(big, 's1', tmp_path)
    out = W.dedupe_text('【稳定度】\n s: 1', 's1', tmp_path)
    cleared = [x for x in out.split('\n') if 'cleared' in x][0]
    assert cleared.count('; ') == 4 and '+3 more' in cleared and len(cleared) < 5 * 62 + 120


def test_due_repeated_on_posttooluse_counted_on_prompt(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    out = W.dedupe_text(block(), 's1', tmp_path, 'PostToolUse')
    assert '⚠ #7' in out and '⚠ #8' in out and '▶ 第 2 步' in out
    assert '#13' not in out and '3 watch items, ' in out
    out2 = W.dedupe_text(block(), 's1', tmp_path, 'UserPromptSubmit')
    assert '⚠' not in out2 and '(2 due)' in out2


def test_old_format_state_and_garbage_mean_full_text(tmp_path):
    f = CH.dedupe_state_path('s1', tmp_path)
    f.write_text('a' * 40, encoding='utf-8')
    assert W.dedupe_text(block(), 's1', tmp_path) == block()
    f.write_text('{"v": 2, "items": 5}', encoding='utf-8')
    assert W.dedupe_text(block(), 's1', tmp_path) == block()
    assert json.loads(f.read_text(encoding='utf-8'))['v'] == 2


def test_no_session_id_full_text(tmp_path):
    assert W.dedupe_text(block(), None, tmp_path) == block()
    assert W.dedupe_text(block(), '', tmp_path) == block()
    assert W.dedupe_text(block(), '///', tmp_path) == block()
    assert not list(tmp_path.iterdir())


def test_compaction_resets(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    assert W.dedupe_text(block(), 's1', tmp_path).startswith('[watchlist] unchanged')
    CH.sessionstart_text({'source': 'compact', 'session_id': 's1', 'cwd': 'C:/a'}, tmp_path / 'h', tmp_path)
    assert not CH.dedupe_state_path('s1', tmp_path).exists()
    assert W.dedupe_text(block(), 's1', tmp_path) == block()
    CH.sessionstart_text({'source': 'compact', 'cwd': 'C:/a'}, tmp_path / 'h', tmp_path)  # no session id: nothing to do


def test_header_never_without_items(tmp_path):
    W.dedupe_text(block(), 's1', tmp_path)
    for t in (block(note13='x'), block(extra_up=False), block(due=False), block(plan_step=False)):
        out = W.dedupe_text(t, 's1', tmp_path)
        shown = [x for x in out.split('\n') if not x.startswith('[watchlist]')]
        for i, x in enumerate(shown):
            if x and not x[0].isspace():
                assert i + 1 < len(shown) and shown[i + 1][0].isspace(), out


def test_exception_returns_full_text(tmp_path, monkeypatch):
    W.dedupe_text(block(), 's1', tmp_path)

    def boom(*a, **k):
        raise RuntimeError('x')
    monkeypatch.setattr(W, 'diff_reminder', boom)
    assert W.dedupe_text(block(), 's1', tmp_path) == block()
