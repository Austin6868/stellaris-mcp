"""事件弹窗监听：游戏一弹出事件窗口，就往标准输出打一行 JSON（给大臣会话"主动禀报"用）。

数据来源：核心 DLL 钩住"按玩家事件开弹窗"的函数（native/src/events.cpp），经管道 op wait_events 长轮询取，
游戏里弹窗出现后约 1 秒内就能收到；再用 events_db 补上标题 / 类型 / 选项。不导出存档、不改动游戏。

用法（venv python）：
  tools/watch_events.py              # 常驻：每个新弹窗一行（给 Claude Code 的 Monitor 工具用，每行唤醒一次会话）
  tools/watch_events.py --once       # 等到下一批新弹窗就打印并退出（给后台命令用，退出时唤醒会话）
  tools/watch_events.py --include-open  # 启动时把本核心已记录的弹窗也报一遍（默认只报启动之后的）

每行格式：{"type":"event_popup","player_event_id":2,"event":"story.1","title":"...","kind":"maybe_decision",
           "options":["..."],"repeat":false}
另有 {"type":"bridge", "status":"down"|"up"} 表示管道断开 / 恢复（游戏退出、核心热更换）。
"repeat": true = 同一个弹窗被重新打开（读档、玩家从事件列表点开），默认不打印。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import events_db  # noqa: E402
from stellaris_mcp.pipe import BridgeError, PipeClient  # noqa: E402


def describe(ev: dict) -> dict:
    out = {'type': 'event_popup', 'player_event_id': ev.get('player_event_id'), 'event': ev.get('key'),
           'repeat': ev.get('repeat', False)}
    d = None
    try:
        d = events_db.get(ev['key']) if ev.get('key') else None
    except Exception:  # noqa: BLE001 —— 事件文件解析失败不影响推送本身
        d = None
    if d:
        out['title'] = d.get('title')
        out['kind'] = d.get('kind')
        out['options'] = [o.get('text') or o.get('key') for o in d.get('options', [])]
    return out


def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def main() -> int:
    once = '--once' in sys.argv
    show_repeat = '--include-repeats' in sys.argv
    client = PipeClient(connect_timeout=2.0)
    boot, after = None, None
    up = None
    while True:
        try:
            r = client.wait_events(after or 0, timeout_ms=25000)
        except (BridgeError, OSError):
            if up is not False:
                emit({'type': 'bridge', 'status': 'down'})
                up = False
            time.sleep(2)
            continue
        if up is False:
            emit({'type': 'bridge', 'status': 'up'})
        up = True
        if r.get('boot') != boot:
            # 第一次连上，或核心热更换过（seq 从头数）
            first = boot is None
            boot = r.get('boot')
            if first and '--include-open' not in sys.argv:
                after = r.get('last_seq', 0)
                continue
            after = 0
            if not first:
                continue  # 新核心：重新从 0 开始等（新核心只会记录换核心之后的弹窗）
        new = [e for e in r.get('events', []) if e.get('seq', 0) > (after or 0)]
        after = max([after or 0] + [e['seq'] for e in new])
        shown = 0
        for e in new:
            if e.get('repeat') and not show_repeat:
                continue
            emit(describe(e))
            shown += 1
        if once and shown:
            return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
