"""事件弹窗监听：游戏一弹出事件窗口，就往标准输出打一行 JSON（给大臣会话"主动禀报"用）。

数据来源：核心 DLL 钩住"按玩家事件开弹窗"的函数（native/src/events.cpp），经管道 op wait_events 长轮询取，
游戏里弹窗出现后约 1 秒内就能收到；再用 events_db 补上标题 / 类型 / 选项。不导出存档、不改动游戏。

用法（venv python）：
  tools/watch_events.py              # 常驻：每个新弹窗一行（给 Claude Code 的 Monitor 工具用，每行唤醒一次会话）
  tools/watch_events.py --once       # 等到下一批新弹窗就打印并退出（给后台命令用，退出时唤醒会话）
  tools/watch_events.py --include-open  # 启动时把本核心已记录的弹窗全报一遍
默认：游标存在 %TEMP%\\stellaris_mcp_watch_events_cursor.json。重启监听时若核心没换过，就从上次读到的地方接着报
（重启间隙里出现的弹窗不会漏）；第一次运行或核心换过，只报启动之后的。

每行格式：{"type":"event_popup","player_event_id":2,"event":"story.1","title":"...","kind":"maybe_decision","shown_known":true,
           "options":[{"index":8,"text":"..."}],"repeat":false}   （shown_known=true 时只列界面实际显示的选项；shown_source: game = 游戏给的列表，
           script = 游戏没给，按事件脚本的 trigger/allow 判定、已确定隐藏的不列，未定的带 trigger 文本且 shown_known=false）
另有 {"type":"bridge", "status":"down"|"up"} 表示管道断开 / 恢复（游戏退出、核心热更换）。
"repeat": true = 同一个弹窗被重新打开（读档、玩家从事件列表点开），默认不打印。
补漏（2026-11-30）：有的弹窗不经过钩住的事件窗口工厂（实测"遇到陌生势力"两条漏报，推测是外交类事件走外交窗口），
所以每轮还会查一次 list_popups（玩家事件记录表），把没报过的补报出来，这类行带 "source":"poll"、"shown_known":false。
战争：每轮还读一次我方正在进行的战争数（empire_stats，is_at_war 同款字段），数量变化时打一行
{"type":"war_status","wars":1,"previous":0}——被宣战 / 和平都会报；详情用 run_action list_wars。
研究：每轮读内存里三个领域的在研队列（管道 op research_queues），某领域由忙变空、且没开自动研究时打一行
{"type":"research_idle","area":"physics","last_tech":"..."}。
Diplomacy windows: each round also reads the incoming diplomacy windows (pipe op diplo_windows; proposals and Ok-only notices
such as a pledge of secret fealty, which list_popups never shows) and prints one line per new window, also when it was closed
again between two looks. At the start only the windows still open are printed (--include-open: all recorded ones):
{"type":"diplo_window","seq":3,"action":"...","from":5,"from_name":"...","open":true,"pending_answer":false,"note":"..."}
A proposal that waits for our answer without any open window is printed once, also at the start:
{"type":"diplo_proposal","key":"...","action":"...","proposer":5,"proposer_name":"...","note":"..."}
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import actions_diplomacy, events_db  # noqa: E402
from stellaris_mcp.actions_events import _popup_view  # noqa: E402
from stellaris_mcp.pipe import BridgeError, PipeClient  # noqa: E402


DESC_MAX = 700


def our_snapshot():
    """The newest state dump on disk as a Snapshot; nothing is exported for this. None when there is no dump or it cannot
    be read."""
    try:
        from stellaris_mcp import config
        from stellaris_mcp.gamestate import Snapshot
        return Snapshot(config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt')
    except Exception:  # noqa: BLE001
        return None


def fresh_snapshot():
    """One new export, for a popup whose text names something: a popup that has just opened is in no dump on disk yet. None in
    manual mode or when the export fails."""
    try:
        from stellaris_mcp import config, console
        if config.TRIGGER == 'manual':
            return None
        console.GameConsole().dump_gamestate()
    except Exception:  # noqa: BLE001 - the line goes out with the names as written
        return None
    return our_snapshot()


def our_facts() -> dict | None:
    """What a description trigger may ask about our country (events_db.country_facts), from the newest state dump on
    disk. None when it cannot be read - the variants are then all printed, as before."""
    s = our_snapshot()
    return events_db.our_facts(s) if s is not None else None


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
        facts = our_facts()
        # the popup's scope, when the dump on disk already holds this popup (one that has just opened usually is not in
        # it yet: list_popups exports and decides). It resolves the [Scope.GetName]-style commands of the text and
        # tells which event targets the popup saved (`exists = event_target:...` in a description's trigger).
        snap = None
        ts = None
        names = any(o.get('name_variants') for o in d.get('options', []))
        if ev.get('key') and (d.get('desc_variants') or names or events_db.has_commands(ev['key'])):
            snap = our_snapshot()
            ts = events_db.text_scope(snap, ev.get('player_event_id'), d, facts) if snap is not None else None
            if ts is None and events_db.has_commands(ev['key']):
                new = fresh_snapshot()
                if new is not None:
                    snap, facts = new, events_db.our_facts(new, stockpile=True)
                    ts = events_db.text_scope(snap, ev.get('player_event_id'), d, facts)
                if ts is None:
                    out['names'] = 'not resolved here: run_action list_popups fills them in'
        # the option list follows list_popups: the game's own list, else the event script's trigger / allow
        # (the core's event and the catch-up row carry no option count or keys: one row per option of the definition)
        defs = d.get('options', [])
        view = _popup_view({**ev, 'n_options': ev.get('n_options', len(defs)),
                            'option_keys': ev.get('option_keys') or [o.get('key') or '' for o in defs]}, facts, snap)
        tfacts = events_db.target_facts(facts, ts)
        desc = d.get('desc')
        if not desc and d.get('desc_variants'):
            # several variants: the one whose trigger holds for our country (minister 2219.10: the first one printed was
            # the text for non-human empires); all of them when that cannot be decided
            desc = events_db.pick_desc(d, tfacts) or ' / '.join(v['text'] for v in d['desc_variants'] if v.get('text'))
        if ts is not None:
            out['title'] = ts.text(out['title'])
            desc = ts.text(desc)
        if desc:  # the push line stays short; list_popups has the whole text and every variant
            out['desc'] = desc if len(desc) <= DESC_MAX else desc[:DESC_MAX] + ' ... (run_action list_popups has the rest)'
        out['options'] = [{k: v for k, v in o.items() if k in ('index', 'text', 'tooltip', 'effects_shown', 'shown', 'trigger',
                                                              'enabled', 'allow', 'name_variants', 'DANGER')}
                          for o in view['options']]
        for row in out['options']:
            if row.get('name_variants'):    # several names, one per kind of empire (first_contact.15), none decided
                row['text'] = ' / '.join(v['text'] or v['key'] for v in row.pop('name_variants'))
        out['shown_known'] = view['shown_known']
        out['shown_source'] = view['shown_source']
    return out


CURSOR = Path(tempfile.gettempdir()) / 'stellaris_mcp_watch_events_cursor.json'


def load_cursor() -> dict | None:
    try:
        return json.loads(CURSOR.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def save_cursor(boot, seq: int) -> None:
    try:
        CURSOR.write_text(json.dumps({'boot': boot, 'seq': seq}), encoding='utf-8')
    except OSError:
        pass


LINE_MAX = 1500       # one popup line, in characters: what a reader is sure to see before anything is cut off
_CUT = ' ... (run_action list_popups has the rest)'
_HEAVY = ('trigger', 'allow', 'tooltip', 'effects_shown')   # option fields list_popups carries anyway


def _size(o: dict) -> int:
    return len(json.dumps(o, ensure_ascii=False))


def fit_popup_line(obj: dict) -> dict:
    """The popup line with its options (index + short text) in front of the body text and the whole line within LINE_MAX,
    so a cut at the end can only hit the body. Shortening order: body text (down to 200 characters), the option fields that
    list_popups has anyway (trigger / allow / tooltip / effects), each option text (to 100, then 60 characters), the rest of
    the body. Every option stays listed. Other line types pass through unchanged."""
    if obj.get('type') != 'event_popup':
        return obj
    head = ('type', 'player_event_id', 'event', 'title', 'kind', 'shown_known', 'shown_source', 'options')
    out = {k: obj[k] for k in head if k in obj}
    out.update({k: v for k, v in obj.items() if k not in out and k != 'desc'})
    out['options'] = [dict(o) for o in out.get('options', [])]
    if 'desc' in obj:
        out['desc'] = obj['desc']   # last key: the part that may be cut

    def cut_desc(limit: int) -> None:
        d = out.get('desc')
        if d and len(d) > limit:
            out['desc'] = d[:max(limit, 0)].rstrip() + _CUT

    def over() -> int:
        return _size(out) - LINE_MAX

    if over() > 0:
        cut_desc(max(200, len(out.get('desc', '')) - over() - len(_CUT)))
    if over() > 0:
        for o in out['options']:
            for k in _HEAVY:
                o.pop(k, None)
    for limit in (100, 60):
        if over() > 0:
            for o in out['options']:
                if isinstance(o.get('text'), str) and len(o['text']) > limit:
                    o['text'] = o['text'][:limit].rstrip() + '...'
    if over() > 0 and out.get('desc'):
        cut_desc(len(out['desc']) - over() - len(_CUT))
    return out


def emit(obj: dict) -> None:
    print(json.dumps(fit_popup_line(obj), ensure_ascii=False), flush=True)


def diplo_line(w: dict) -> dict:
    """One incoming diplomacy window as an output line, with what to do about it."""
    out = {'type': 'diplo_window', 'seq': w.get('seq'), 'action': w.get('action'), 'from': w.get('from'),
           'from_name': w.get('from_name'), 'open': w.get('open') == 1, 'pending_answer': bool(w.get('pending_answer'))}
    if out['pending_answer']:
        out['key'] = w.get('key')
        out['note'] = 'waits for our answer: run_action list_diplomatic_proposals, then answer_proposal {key, accept}'
    else:
        out['note'] = ('a notice without an answer; ' + ('close it with run_action close_diplo_window {seq}. ' if out['open'] else
                                                         'it is closed already. ')
                       + 'What changed: list_diplomatic_standing (secret_fealty_to_us) and list_war_options')
    return out


class _Ctx:
    """What the diplomacy readers need of an action context: this watcher's pipe and the dump on disk."""

    def __init__(self, client):
        self._client = client

    def pipe(self):
        return self._client

    def snapshot(self, max_age_s=0):
        return our_snapshot()


def main() -> int:
    once = '--once' in sys.argv
    show_repeat = '--include-repeats' in sys.argv
    client = PipeClient(connect_timeout=2.0)
    boot, after = None, None
    up = None
    reported: set | None = None  # 已报过 / 启动时就开着的玩家事件编号（补漏用）
    wars_seen: int | None = None
    research_busy: dict = {}   # 领域 → 上一轮是否有在研项目（第一轮只记录，不报）
    research_last: dict = {}   # 领域 → 最近一次看到的在研科技
    windows_seen: tuple = (None, 0)   # (boot, highest window seq already handled)
    proposals_seen: set = set()       # keys of pending proposals without a window in the round before
    proposals_told: set = set()       # the ones of them already printed
    while True:
        try:
            r = client.wait_events(after or 0, timeout_ms=5000)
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
            if not first or '--include-open' in sys.argv:
                after = 0  # 运行中核心换过（新核心只记录换核心之后的弹窗，全是新的），或要求从头报
            else:
                saved = load_cursor()
                if saved and saved.get('boot') == boot and saved.get('seq', 0) <= r.get('last_seq', 0):
                    after = saved['seq']  # 同一个核心：从上次读到的地方接着报（监听重启的间隙里来的弹窗不会漏）
                else:
                    after = r.get('last_seq', 0)  # 第一次运行 / 核心换过：只报启动之后的
                    save_cursor(boot, after)
        new = [e for e in r.get('events', []) if e.get('seq', 0) > (after or 0)]
        shown = 0
        for e in new:
            if not (e.get('repeat') and not show_repeat):
                emit(describe(e))
                shown += 1
            if reported is not None and e.get('player_event_id') is not None:
                reported.add(e['player_event_id'])
            after = e['seq']
            save_cursor(boot, after)  # 打印之后才推进游标：被杀掉时宁可重报一条，也不漏
        # 补漏：玩家事件记录表里有、但钩子没报过的弹窗
        try:
            pops = client.request('list_popups').get('popups') or []
        except (BridgeError, OSError):
            pops = []
        ids = {p.get('player_event_id') for p in pops}
        if reported is None:
            reported = set() if '--include-open' in sys.argv else set(ids)
        for p in pops:
            pid = p.get('player_event_id')
            if pid is None or pid in reported:
                continue
            reported.add(pid)
            ev = describe({'player_event_id': pid, 'key': p.get('key'), 'shown_options': p.get('shown_options')})
            ev['source'] = 'poll'
            emit(ev)
            shown += 1
        reported &= ids | {e.get('player_event_id') for e in new}  # 已关掉的弹窗不再记
        # 战争数变化（被宣战 / 停战）
        try:
            w = client.request('empire_stats').get('wars')
        except (BridgeError, OSError):
            w = None
        if isinstance(w, int):
            if wars_seen is not None and w != wars_seen:
                emit({'type': 'war_status', 'wars': w, 'previous': wars_seen,
                      'note': '我方战争数变了（被宣战 / 新战争 / 和平）：run_action list_wars 看详情'})
                shown += 1
            wars_seen = w
        # 研究空转（大臣 2284 报：三个领域全空、自动研究全关，一年一 tick 时可能空好几个月）：读内存里的在研队列，
        # 某领域由"有项目"变成"空"且该领域没开自动研究时报一次
        try:
            rq = client.request('research_queues')
            areas, bits = rq.get('areas') or {}, int(rq.get('auto_research_bits') or 0)
        except (BridgeError, OSError, ValueError):
            areas, bits = {}, 0
        for a, info in sorted(areas.items(), key=lambda x: ['physics', 'society', 'engineering'].index(x[0])):
            busy = int(info.get('count') or 0) > 0
            auto = bool(bits & (1 << ['physics', 'society', 'engineering'].index(a)))
            if research_busy.get(a) is True and not busy and not auto:
                emit({'type': 'research_idle', 'area': a, 'last_tech': research_last.get(a),
                      'note': '这个领域没有在研项目、自动研究也关着：run_action research_advice 选一个（set_research）'})
                shown += 1
            if busy:
                research_last[a] = info.get('tech')
            research_busy[a] = busy
        # incoming diplomacy windows (minister 2264: a pledge of secret fealty was never reported and lapsed)
        try:
            wins = actions_diplomacy.diplo_window_rows(client, our_snapshot) or []
        except (BridgeError, OSError):
            wins = None
        if wins is not None:
            start = windows_seen[0] is None and '--include-open' not in sys.argv
            last = windows_seen[1] if windows_seen[0] == boot else 0    # a new core counts from 1 again
            for x in sorted(wins, key=lambda x: int(x.get('seq') or 0)):
                if int(x.get('seq') or 0) > last and (not start or x.get('open') == 1):
                    emit(diplo_line(x))
                    shown += 1
            windows_seen = (boot, max([last] + [int(x.get('seq') or 0) for x in wins]))
            # a proposal can wait for us with no window at all (minister 2265: an embassy proposal nobody was told of)
            waiting = actions_diplomacy.pending_without_window(_Ctx(client), wins)
            keys = {str(p['key']) for p in waiting}
            for p in waiting:     # only the second time in a row: its window may open a moment after the proposal arrives
                if str(p['key']) in proposals_seen - proposals_told:
                    proposals_told.add(str(p['key']))
                    emit({'type': 'diplo_proposal', **p, 'note': 'waits for our answer, no window is open for it: '
                          'run_action answer_proposal {key, accept}'})
                    shown += 1
            proposals_seen, proposals_told = keys, proposals_told & keys
        if once and shown:
            return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
