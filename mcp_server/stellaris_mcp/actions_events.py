"""Event popups and messages: list, answer, events_since cursor.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from .actions_core import action


@action('events_since', '自上次查询以来的新事件弹窗 / 新消息（带游标，轮询时用它，只返回新东西）',
        params={'cursor': '上次返回的 next_cursor；第一次不传，返回当前全部', 'max_age_s': '快照最大陈旧秒数，默认 0（现导出）'})
def _events_since(ctx, cursor: str | None = None, max_age_s: float = 0) -> dict:
    """游标是无状态的字符串："<日期>|<已见过的键,…>"。同一日期内靠键去重，跨日期靠日期比较。
    键：弹窗 = "p:<popup_id>:<event>"，消息 = "m:<type>:<event_popup_id>:<text 前 40 字>"。"""
    from .gamestate import date_key
    s = ctx.snapshot(max_age_s)
    ev = s.events()
    since_date, seen = '0.01.01', set()
    if cursor and '|' in cursor:
        since_date, keys = cursor.split('|', 1)
        seen = {k for k in keys.split(',') if k}

    def is_new(date, key):
        dk, sk = date_key(date), date_key(since_date)
        return dk > sk or (dk == sk and key not in seen)

    new_popups = [p for p in ev['open_popups']
                  if is_new(p['fired_on'], f"p:{p['popup_id']}:{p['event']}")]
    new_msgs = [m for m in ev['messages']
                if is_new(m['date'], f"m:{m['type']}:{m['event_popup_id']}:{(m['text'] or '')[:40]}")]
    # 下一个游标：取本次看到的最新日期，记下该日期的所有键
    all_items = [(p['fired_on'], f"p:{p['popup_id']}:{p['event']}") for p in ev['open_popups']] + \
                [(m['date'], f"m:{m['type']}:{m['event_popup_id']}:{(m['text'] or '')[:40]}") for m in ev['messages']]
    latest = max([d for d, _ in all_items] + [since_date], key=date_key)
    keys = {k for d, k in all_items if date_key(d) == date_key(latest)}
    if date_key(latest) == date_key(since_date):
        keys |= seen
    return {'snapshot_date': s.date, 'new_popups': new_popups, 'new_messages': new_msgs,
            'still_open_popups': len(ev['open_popups']),
            'next_cursor': f"{latest}|{','.join(sorted(k.replace(',', ';') for k in keys))}"}


# ---------------- 事件弹窗：列出 / 替皇帝选选项（DLL 读游戏内存 + 调游戏自己的"点选项"函数） ----------------

def _snap_at_hand(ctx):
    """The snapshot we already have, whatever its age (nothing is exported for it); None when there is none."""
    try:
        return ctx.snapshot(1e9)
    except Exception:  # noqa: BLE001
        return None


def _popup_view(p: dict, facts: dict | str | None = None, snap=None) -> dict:
    """One list_popups row. `facts` = events_db.country_facts of our country (picks the description variant, feeds the
    scripted-loc commands); `snap` = a snapshot that holds this popup: the [Scope.Function] commands of the text are then
    resolved in the popup's own scope (events_db.TextScope). Without it the text stays as written."""
    from . import events_db
    d = None
    try:
        d = events_db.get(p['key']) if p.get('key') else None
    except Exception:  # noqa: BLE001
        d = None
    aligned = d and len(d.get('options', [])) == p['n_options']
    texts = [o.get('text') for o in d['options']] if aligned else []
    dangers = [o.get('danger') or [] for o in d['options']] if aligned else []
    shown = p.get('shown_options')
    prefix = f"{p['key']}.option."
    # the popup's own scope first: its saved event targets decide `exists = event_target:...` in the triggers below
    ts = events_db.text_scope(snap, p.get('player_event_id'), d, facts if isinstance(facts, dict) else None)
    facts = events_db.target_facts(facts, ts)
    opts = []
    for i, k in enumerate(p.get('option_keys', [])):
        opts.append({'index': i, 'key': k[len(prefix):] if k.startswith(prefix) else k,
                     'text': texts[i] if i < len(texts) else None,
                     'shown': (i in shown) if isinstance(shown, list) else None})
        if i < len(dangers) and dangers[i]:
            opts[-1]['DANGER'] = dangers[i]
        if aligned:
            opts[-1].update(events_db.option_extras(d['options'][i]))
            if d['options'][i].get('name_variants'):
                # several names, each with a trigger (first_contact.15): the one for our empire, else all of them
                name = events_db.pick_option_name(d, i, facts)
                if name is None:
                    opts[-1]['name_variants'] = d['options'][i]['name_variants']
                else:
                    opts[-1]['text'] = name['text']
                    if name.get('tooltip'):
                        opts[-1]['tooltip'] = [name['tooltip']] + list(opts[-1].get('tooltip') or [])
    out = {'player_event_id': p['player_event_id'], 'event': p['key'],
           'title': d.get('title') if d else None, 'desc': d.get('desc') if d else None,
           'kind': d.get('kind') if d else None,
           'shown_known': isinstance(shown, list),
           'options': [o for o in opts if o['shown']] if isinstance(shown, list) else opts}
    if d and d.get('desc_variants'):
        # several descriptions, each with a trigger: the window shows one. Decided here when every trigger can be
        # evaluated for our country (empire kind, country flags, species portrait, the game's scripted triggers) or
        # from the popup's saved event targets; otherwise all are listed with their condition (`when`).
        picked = events_db.pick_desc(d, facts)
        if picked is not None:
            out['desc'] = picked
        else:
            out['desc_variants'] = d['desc_variants']
    if ts is not None:      # new objects throughout: `d` is the cached event
        out['title'], out['desc'] = ts.text(out['title']), ts.text(out['desc'])
        if out.get('desc_variants'):
            out['desc_variants'] = [{**v, 'text': ts.text(v.get('text'))} for v in out['desc_variants']]
        opts = []
        for o in out['options']:
            o = {**o, 'text': ts.text(o.get('text'))}
            if isinstance(o.get('tooltip'), list):
                o['tooltip'] = [ts.text(t) for t in o['tooltip']]
            if o.get('name_variants'):
                o['name_variants'] = [{**v, 'text': ts.text(v.get('text'))} for v in o['name_variants']]
            opts.append(o)
        out['options'] = opts
        if ts.notes:        # a command left as written whose scope can still be named
            out['scopes'] = dict(ts.notes)
    return out


def _standing_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'standing_answers.json'


def standing_answer(ctx, popup: dict) -> dict | None:
    """Answer a DECISION popup from the minister's standing answers ({event key: option index or option key}, file
    standing_answers.json, written with set_standing_answer). None = no standing answer for this event. The choice is the
    minister's, stored once; the tool only applies it: absolute index, force when shown options are unknown, DANGER options
    still refused, result checked. Minister 2310: First Contact greeting action.1 stopped war_loop every year or two and
    was always answered 0 ('Hail fellow')."""
    import json
    try:
        table = json.loads(_standing_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    want = table.get(str(popup.get('event') or popup.get('key')))
    if want is None:
        return None
    try:
        r = _answer_event(ctx, popup['player_event_id'], want, force=not popup.get('shown_known'))
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'option': want, 'output': f'{type(e).__name__}: {e}'}
    return {'ok': bool(r.get('ok')), 'option': want, 'output': r.get('output')}


@action('set_standing_answer', '设置 / 取消一个事件弹窗的"常备答案"（只记在本地文件 standing_answers.json）：war_loop 遇到这个事件就自动选这个选项，'
        '只打一行日志、不停。用于每次都选同一项的重复弹窗（如首次接触问候 action.1）。带 DANGER 的选项照样会被拒',
        params={'event': '事件 ID（list_popups 里的 event，如 action.1）', 'option': '选项 index（绝对序号）或内部名；不给 = 取消'})
def _set_standing_answer(ctx, event, option=None) -> dict:
    import json
    p = _standing_path()
    try:
        table = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        table = {}
    if option is None:
        table.pop(str(event), None)
    else:
        table[str(event)] = int(option) if str(option).strip().lstrip('-').isdigit() else str(option)
    p.write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding='utf-8')
    return {'ok': True, 'standing_answers': table}


def auto_answer_notification(ctx, popup: dict) -> dict:
    """Close a notification-only popup with its one option. Returns {'ok', 'index', 'output'}; ok False = still open.
    Minister 2250: war_loop called answer_event(id, 0) - option indexes are ABSOLUTE (Comet Sighted country.999's only
    option is 8), popups opened before the core loaded have unknown shown options (needs force), and the result was never
    checked, so it printed 'auto-answered' every step while the popup stayed open (a first_contact.1 sat unanswered too).
    `popup` is a list_popups row (its `options` are the shown ones when known)."""
    opts = popup.get('options') or []
    if len(opts) != 1:
        return {'ok': False, 'index': None, 'output': f'{len(opts)} options - not a single-option notification'}
    idx = int(opts[0]['index'])
    force = not popup.get('shown_known')  # shown options unknown -> the tool's 'shown in UI' check needs force
    try:
        r = _answer_event(ctx, popup['player_event_id'], idx, force=force)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'index': idx, 'output': f'{type(e).__name__}: {e}'}
    return {'ok': bool(r.get('ok')), 'index': idx, 'output': r.get('output') or r.get('hint')}


@action('list_popups', '当前开着的事件弹窗（直接读游戏内存，不导出存档，只读）。每个选项带 index（answer_event 用）、内部名、文本；'
        'desc = the window text (desc_variants when the event has several, each behind its own trigger); option tooltip = '
        'its tooltip texts, effects_shown = the script of its visible effects (what the window summarises; hidden effects '
        'left out). [Scope.GetName]-style commands of the text are resolved in the popup\'s own scope (names of our objects, '
        'of systems, of countries we have met; scripted loc for our country); one that cannot be resolved stays as '
        'written, `scopes` then names what it talks about when that is known. Needs a snapshot that holds the popup: one '
        'export when the snapshot at hand predates a popup whose text has such commands. '
        'shown_known=true 时只列游戏界面实际显示的选项，false 时列全部（含各思潮变体，界面只显示其中一部分）')
def _list_popups(ctx) -> dict:
    r = ctx.pipe().list_popups()
    if not r.get('ok'):
        raise RuntimeError(r.get('error') or r)
    pops = r.get('popups', [])
    if not pops:
        return {'popups': []}
    from . import config, events_db
    from .actions_core import repin_fresh
    snap = _snap_at_hand(ctx)

    def missing(s) -> bool:   # a popup whose text has commands and that this snapshot does not hold
        for p in pops:
            try:
                if p.get('key') and events_db.has_commands(p['key']) and (
                        s is None or events_db.popup_scope(s, p.get('player_event_id'), p['key']) is None):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False
    if config.TRIGGER != 'manual' and missing(snap):
        try:
            snap = repin_fresh(ctx)
        except Exception:  # noqa: BLE001 - the export failed: the text stays as written
            pass
    facts = events_db.our_facts(snap) if snap is not None else None
    return {'popups': [_popup_view(p, facts, snap) for p in pops]}


@action('answer_event', '【会改动游戏，须皇帝在本会话批准】替皇帝点事件弹窗的选项——调用游戏自己的"点选项"函数，和在界面上点按钮完全一样'
        '（游戏照常校验、弹窗随之关闭）。默认只允许选界面实际显示的选项；弹窗是在本核心加载前就开着的（shown_known=false），'
        '须先由皇帝确认界面上显示的是哪个选项，再传 force=true。',
        params={'player_event_id': 'list_popups 返回的 player_event_id',
                'option': '选项 index（整数），或选项内部名 / 文本里的一段（必须唯一匹配）',
                'force': '跳过"界面是否显示"检查（游戏自己的校验照样生效），默认 false',
                'accept_danger': '选项带 DANGER（如接受机械堕落帝国的接种）时工具默认拒绝；true = 皇帝明确要选它'})
def _answer_event(ctx, player_event_id: int, option, force: bool = False, accept_danger: bool = False) -> dict:
    pipe = ctx.pipe()
    pops = {p['player_event_id']: p for p in pipe.list_popups().get('popups', [])}
    pid = int(player_event_id)
    if pid not in pops:
        raise ValueError(f'没有开着的弹窗 player_event_id={pid}（当前：{sorted(pops)}）')
    from . import events_db
    snap = _snap_at_hand(ctx)
    view = _popup_view(pops[pid], events_db.our_facts(snap) if snap is not None else None, snap)
    all_opts = _popup_view({**pops[pid], 'shown_options': None})['options']
    if isinstance(option, int) or (isinstance(option, str) and option.strip().lstrip('-').isdigit()):
        idx = int(option)
    else:
        q = str(option).strip().lower()
        hits = [o for o in all_opts if q in (o['key'] or '').lower() or q in (o['text'] or '').lower()]
        if view['shown_known']:
            hits = [o for o in hits if o['shown']] or hits
        if len(hits) != 1:
            raise ValueError(f'选项 "{option}" 匹配到 {len(hits)} 个：{[(o["index"], o["key"]) for o in hits]}；请用 index')
        idx = hits[0]['index']
    pick = next((o for o in all_opts if o['index'] == idx), None)
    if pick and pick.get('DANGER') and not accept_danger:
        # force only skips the "shown in the UI" check; a dangerous option needs its own explicit flag
        return {'ok': False, 'refused_by_tool': True, 'event': view['event'], 'option': pick,
                'output': 'refused: ' + '; '.join(pick['DANGER']),
                'hint': 'pick another option (e.g. refuse), or accept_danger=true if the emperor explicitly wants this one'}
    was_paused = _is_paused(pipe)
    r = pipe.answer_event(pid, idx, force=bool(force))
    chosen = next((o for o in all_opts if o['index'] == idx), None)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'event': view['event'], 'option': chosen}
    # Keep a paused game paused (emperor: hard rule in the tool; 2410 an answer unpaused the game for 8 months). The answer runs
    # on a later frame, so re-check a few times.
    if was_paused:
        import time
        for _ in range(3):
            time.sleep(0.3)
            if _is_paused(pipe) is False:
                pipe.exec_console('game_paused true')
                out['repaused'] = True
    out['was_paused'] = was_paused
    return out


def _is_paused(pipe) -> bool | None:
    """Paused state from the game's own flag (lifecycle_status 'paused', one read, nothing changes). Without it (older core,
    signature lost after a patch): the console's toggle - toggle, read the reported state, toggle back; the two toggles
    run back to back on the main thread, so at most a frame passes in the other state."""
    try:
        import json as _json
        flag = _json.loads(pipe.request('lifecycle_status').get('output') or '{}').get('paused')
    except Exception:  # noqa: BLE001 - any failure of the read leaves the toggle
        flag = None
    if isinstance(flag, bool):
        return flag
    a = (pipe.exec_console('game_paused').get('output') or '').lower()
    pipe.exec_console('game_paused')
    if 'to true' in a:
        return False  # it was running: the toggle paused it
    if 'to false' in a:
        return True
    return None
