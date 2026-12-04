"""盯办清单命令行（给大臣和 hook 用）。
  python tools/watchlist.py list
  python tools/watchlist.py add "<note>" [--check '<json>'] [--until 2295.01.01]
  python tools/watchlist.py rm <id>
  python tools/watchlist.py check [--hook EVENT]   # --hook：输出 Claude Code hook 的 JSON（additionalContext），结果按快照 / 清单的修改时间缓存
只读存档快照（不导出、不碰游戏）。"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'mcp_server'))
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

from stellaris_mcp import config, watchlist  # noqa: E402


def _snapshot():
    from stellaris_mcp.gamestate import Snapshot
    return Snapshot(config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt')


STALE_OK_S = 600  # a hook may show the previous text while a background refresh runs (speed, 2466)


def _refresh_in_background() -> None:
    """Recompute the hook text in a detached process (the hook must not block the minister's turn for ~6 s)."""
    import subprocess
    lock = Path(tempfile.gettempdir()) / 'stellaris_watchlist_refresh.lock'
    try:
        import time
        if lock.exists() and time.time() - lock.stat().st_mtime < 60:
            return  # a refresh is already running
        lock.write_text('', encoding='utf-8')
        # CREATE_NO_WINDOW, not the detached-process flag: the venv python.exe is a launcher that starts the real python.exe;
        # a detached launcher has no console, so Windows gave that child a NEW visible console window (user 2483: a terminal
        # kept popping up). CREATE_NO_WINDOW gives a hidden console that the child inherits.
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'refresh'],
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        pass


def _check_text(allow_stale: bool = False) -> str:
    dump = config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'
    from stellaris_mcp import actions_plans
    stamp = [p.stat().st_mtime_ns if p.exists() else 0 for p in (dump, watchlist.STORE, actions_plans.STORE)]
    key = '-'.join(map(str, stamp))
    cache = Path(tempfile.gettempdir()) / 'stellaris_watchlist_cache.json'
    try:
        c = json.loads(cache.read_text(encoding='utf-8'))
        if c.get('key') == key:
            return c['text']
        import time
        if allow_stale and time.time() - cache.stat().st_mtime < STALE_OK_S:
            _refresh_in_background()
            return '（以下是上一份快照的提醒，后台正在按最新快照重算）' + chr(10) + c['text']
    except (FileNotFoundError, ValueError):
        pass
    # Watchlist + campaign plans (actions_plans): both injected into every minister turn
    snap = _snapshot()
    parts = []
    if watchlist.load():
        parts.append(watchlist.render(watchlist.check_all(snap)))
    if snap is not None:
        parts.append(actions_plans.render(snap))
    # Stalled fleets (emperor 2417: a transport fleet sat 2.5 years with an escort set and nobody noticed) - every turn
    try:
        from stellaris_mcp import actions_alerts
        parts.append(actions_alerts.war_fleets_text(snap))  # every fleet while at war (emperor 2417)
        parts.append(actions_alerts.stalled_text(snap))
        parts.append(actions_alerts.scattered_text(snap))  # idle small fleets left behind (emperor 2429)
        capped = actions_alerts.capped_resources(snap)  # stockpiles at their cap (user 2467: the minister was never told)
        if capped:
            parts.append('【资源满仓（收入在浪费）】' + chr(10) + chr(10).join('  ' + text for _r, text in capped))
        from stellaris_mcp import actions_advisor
        parts.append(actions_advisor.hook_text(snap))  # upgrades / empty leader posts (emperor 2425), reminders only
    except Exception as e:  # noqa: BLE001
        parts.append(f'【舰队停滞】检查失败：{type(e).__name__}: {e}')
    text = '\n'.join(p for p in parts if p)
    cache.write_text(json.dumps({'key': key, 'text': text}, ensure_ascii=False), encoding='utf-8')
    return text


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    cmd = argv[1] if len(argv) > 1 else 'list'
    if cmd == 'list':
        for i in watchlist.load():
            print(json.dumps(i, ensure_ascii=False))
    elif cmd == 'add':
        note = argv[2]
        check = json.loads(argv[argv.index('--check') + 1]) if '--check' in argv else None
        until = argv[argv.index('--until') + 1] if '--until' in argv else None
        print(json.dumps(watchlist.add(note, check, until), ensure_ascii=False))
    elif cmd == 'rm':
        print('removed' if watchlist.remove(int(argv[2])) else 'not found')
    elif cmd == 'refresh':
        try:
            _check_text()
        finally:
            try:
                (Path(tempfile.gettempdir()) / 'stellaris_watchlist_refresh.lock').unlink()
            except OSError:
                pass
    elif cmd == 'check':
        if '--hook' in argv:
            event = argv[argv.index('--hook') + 1]
            if event == 'PostToolUse':
                # 只在推进游戏时间的命令（wait_month）之后提醒，别的工具调用不出声
                try:
                    payload = json.loads(sys.stdin.read() or '{}')
                except ValueError:
                    payload = {}
                if 'wait_month' not in json.dumps(payload.get('tool_input') or {}, ensure_ascii=False):
                    return
            try:
                text = _check_text(allow_stale=True)
            except Exception as e:  # noqa: BLE001
                text = f'【盯办清单】检查失败：{type(e).__name__}: {e}'
            if text:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}, ensure_ascii=False))
        else:
            print(_check_text() or '（清单是空的）')
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv)
