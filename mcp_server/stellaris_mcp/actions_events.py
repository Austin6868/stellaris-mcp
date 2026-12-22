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


_ACT_OF_WAR = 'act of war'     # unrest.4055.A.tooltip "This may be considered an act of war." (English text only)


def _act_of_war_party(s, cid: str, war: set) -> dict:
    """What backing a revolt against country `cid` can pull us into: whether we are at war with it already, its overlord,
    defensive pacts and federation. Relations only for a country we have met (the diplomacy screen shows them); an unmet
    one gets its name only (the window names it)."""
    from .localisation import render
    me, known = str(s.player_country_id()), {str(x) for x in s.known_country_ids()}
    c = s.country_or_empty(cid)
    row = {'country_id': int(cid), 'name': render(c.get('name')) or None, 'at_war_with_us': cid in war}
    if cid not in known:
        row['relations'] = 'not met: unknown'
        return row

    def name(x):
        x = str(x)
        if x == me:
            return 'us'
        return (render(s.country_or_empty(x).get('name')) or None) if x in known else 'a country we have not met'
    rels = (c.get('relations_manager') or {}).get('relation')
    rels = rels if isinstance(rels, list) else [rels] if isinstance(rels, dict) else []
    lord = c.get('overlord')
    if lord is not None and str(lord) != '4294967295':
        row['overlord'] = {'country_id': int(lord), 'name': name(lord), 'at_war_with_us': str(lord) in war}
    row['defensive_pacts'] = [{'country_id': int(r['country']), 'name': name(r['country']),
                               'at_war_with_us': str(r['country']) in war}
                              for r in rels if isinstance(r, dict) and r.get('defensive_pact') == 'yes' and r.get('country') is not None]
    fed = (s._section('federation') or {}).get(str(c.get('federation'))) if c.get('federation') is not None else None
    if isinstance(fed, dict):
        mem = fed.get('members')
        mem = mem if isinstance(mem, list) else [mem] if mem is not None else []
        row['federation'] = {'name': render(fed.get('name')) or None,
                             'members': [{'country_id': int(m), 'name': name(m), 'at_war_with_us': str(m) in war}
                                         for m in mem if str(m) != str(cid)]}
    return row


def _act_of_war_warning(snap, ts, opts: list) -> dict | None:
    """Minister 2411: backing a revolt (unrest.4055 option A, tooltip 'This may be considered an act of war') started a war
    against the planet's owner and everyone bound to it. Marks such options `act_of_war` and names who is on the other side."""
    hits = [o for o in opts if any(_ACT_OF_WAR in str(t).lower() for t in (o.get('tooltip') or []))]
    if not hits:
        return None
    for o in hits:
        o['act_of_war'] = True
    out = {'options': [o['index'] for o in hits],
           'text': 'choosing this may start a war against the parties below and whoever is bound to them; '
                   'answer_event refuses it unless accept_danger=true'}
    if snap is None or ts is None:
        out['against'] = 'unknown: no snapshot that holds this popup'
        return out
    try:
        from .actions_fleets import _at_war_with
        war = _at_war_with(snap)
        out['against'] = [_act_of_war_party(snap, c, war) for c in ts.situation_parties()] or 'unknown: the popup names no situation'
    except Exception as e:  # noqa: BLE001
        out['against'] = f'unknown: {type(e).__name__}: {e}'
    return out


def _popup_view(p: dict, facts: dict | str | None = None, snap=None, keep_hidden: bool = False) -> dict:
    """One list_popups row. `facts` = events_db.country_facts of our country (picks the description variant, feeds the
    scripted-loc commands); `snap` = a snapshot that holds this popup: the [Scope.Function] commands of the text are then
    resolved in the popup's own scope (events_db.TextScope). Without it the text stays as written.
    The game's own list of shown options (`shown_options`) wins (shown_source 'game'). Without it each option is decided from
    the event script's `trigger` / `allow` for our country (shown_source 'script'; hidden ones dropped unless `keep_hidden`;
    an undecided one stays in with its `trigger` text); no usable definition: nothing is decided (shown_source None)."""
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
    native = isinstance(shown, list)
    source = 'game' if native else 'script' if aligned else None
    opts = []
    for i, k in enumerate(p.get('option_keys', [])):
        st = {'shown': None, 'enabled': None} if native or not aligned else events_db.option_state(d, i, facts)
        opts.append({'index': i, 'key': k[len(prefix):] if k.startswith(prefix) else k,
                     'text': texts[i] if i < len(texts) else None,
                     'shown': (i in shown) if native else st['shown']})
        if source == 'script':
            row = d['options'][i]
            if st['shown'] is not True and row.get('trigger'):
                opts[-1]['trigger'] = row['trigger']
            if st['enabled'] is not True:
                opts[-1]['enabled'] = st['enabled']
                if row.get('allow'):
                    opts[-1]['allow'] = row['allow']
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
           'shown_known': native or (source == 'script' and all(o['shown'] is not None for o in opts)),
           'shown_source': source,
           'options': [o for o in opts if o['shown']] if native else
                      opts if keep_hidden else [o for o in opts if o['shown'] is not False]}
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
    aow = _act_of_war_warning(snap, ts, out['options'])
    if aow:
        out['act_of_war_warning'] = aow
    left = events_db.unresolved_commands(
        out.get('title'), out.get('desc'), [v.get('text') for v in out.get('desc_variants') or []],
        [[o.get('text'), o.get('tooltip'), [v.get('text') for v in o.get('name_variants') or []]] for o in out['options']])
    if left:     # not put into the text: unknown scope, not ours to know, or no snapshot of the popup
        out['unresolved'] = left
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
        'written, `scopes` then names what it talks about when that is known, and `unresolved` lists every command still raw '
        '(a planet that is not ours is never named, except the target of a situation the window names). '
        'act_of_war_warning: options whose tooltip says they may be an act of war, and who is on the other side (the '
        'situation owner / target owner, at war with us already, overlord, defensive pacts, federation). '
        'Needs a snapshot that holds the popup: one '
        'export when the snapshot at hand predates a popup whose text has such commands. '
        'Options: the game reports which ones its window shows (shown_source "game"). Without that list (first-contact '
        'windows) they come from the event script\'s own trigger / allow for our country (shown_source "script"): hidden '
        'ones are dropped, an undecided one stays in with its `trigger` text (shown null, shown_known false), one that is '
        'shown but not enabled carries `enabled` and its `allow` text. shown_source null = no event definition: all listed.')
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
    fresh, priced = False, any(events_db.asks_stockpile(p.get('key')) for p in pops)
    if config.TRIGGER != 'manual' and (priced or missing(snap)):
        try:
            snap, fresh = repin_fresh(ctx), True
        except Exception:  # noqa: BLE001 - the export failed: the text stays as written, a price undecided
            pass
    facts = events_db.our_facts(snap, stockpile=fresh) if snap is not None else None
    return {'popups': [_popup_view(p, facts, snap) for p in pops]}


@action('answer_event', '【会改动游戏，须皇帝在本会话批准】替皇帝点事件弹窗的选项——调用游戏自己的"点选项"函数，和在界面上点按钮完全一样'
        '（游戏照常校验、弹窗随之关闭）。'
        'Without the game\'s list of shown options the tool decides from the event script (shown_source "script"): an option '
        'the script hides or whose condition it cannot decide is refused with its trigger text; force=true is only for an '
        'undecided option, after the emperor has looked at the window and confirmed it is there.',
        params={'player_event_id': 'list_popups 返回的 player_event_id',
                'option': '选项 index（整数），或选项内部名 / 文本里的一段（必须唯一匹配）',
                'force': 'skip the shown-in-the-window check (the game\'s own validation still applies), default false',
                'accept_danger': '选项带 DANGER（如接受机械堕落帝国的接种）或 act_of_war（tooltip says it may be an act of war: '
                                 'backing a revolt, see act_of_war_warning）时工具默认拒绝；true = 皇帝明确要选它',
                'resume': 'the caller\'s explicit request to continue the game after the answer (same as calling unpause afterwards): '
                          'unpauses only when the answer worked, no popup is left open and the game is paused. Default false: a game '
                          'that was paused stays paused (see paused_after / open_popups_after in the result)'})
def _answer_event(ctx, player_event_id: int, option, force: bool = False, accept_danger: bool = False,
                  resume: bool = False) -> dict:
    pipe = ctx.pipe()
    pops = {p['player_event_id']: p for p in pipe.list_popups().get('popups', [])}
    pid = int(player_event_id)
    if pid not in pops:
        raise ValueError(f'没有开着的弹窗 player_event_id={pid}（当前：{sorted(pops)}）')
    from . import config, events_db
    from .actions_core import repin_fresh
    snap, fresh = _snap_at_hand(ctx), False
    if config.TRIGGER != 'manual' and events_db.asks_stockpile(pops[pid].get('key')):
        try:
            snap, fresh = repin_fresh(ctx), True     # whether we can pay is decided on today's stockpile only
        except Exception:  # noqa: BLE001 - undecided then
            pass
    facts = events_db.our_facts(snap, stockpile=fresh) if snap is not None else None
    native = isinstance(pops[pid].get('shown_options'), list)
    view = _popup_view(pops[pid], facts, snap, keep_hidden=True)
    if native:    # the game's list decides; the options it left out stay addressable by index
        all_opts = _popup_view({**pops[pid], 'shown_options': None}, facts, snap, keep_hidden=True)['options']
        for o in all_opts:
            o['shown'] = o['index'] in pops[pid]['shown_options']
    else:
        all_opts = view['options']
    if isinstance(option, int) or (isinstance(option, str) and option.strip().lstrip('-').isdigit()):
        idx = int(option)
    else:
        q = str(option).strip().lower()
        hits = [o for o in all_opts if q in (o['key'] or '').lower() or q in (o['text'] or '').lower()]
        if view['shown_known'] or native:
            hits = [o for o in hits if o['shown']] or hits
        if len(hits) != 1:
            raise ValueError(f'选项 "{option}" 匹配到 {len(hits)} 个：{[(o["index"], o["key"]) for o in hits]}；请用 index')
        idx = hits[0]['index']
    pick = next((o for o in all_opts if o['index'] == idx), None)
    if pick and pick.get('act_of_war') and not accept_danger:
        return {'ok': False, 'refused_by_tool': True, 'event': view['event'], 'option': pick,
                'act_of_war_warning': view.get('act_of_war_warning'),
                'output': 'refused: this option may be taken as an act of war (see act_of_war_warning)',
                'hint': 'pick another option, or accept_danger=true if the emperor wants the war with everyone listed'}
    if pick and pick.get('DANGER') and not accept_danger:
        # force only skips the "shown in the UI" check; a dangerous option needs its own explicit flag
        return {'ok': False, 'refused_by_tool': True, 'event': view['event'], 'option': pick,
                'output': 'refused: ' + '; '.join(pick['DANGER']),
                'hint': 'pick another option (e.g. refuse), or accept_danger=true if the emperor explicitly wants this one'}
    send_force = bool(force)
    if not native and not force and view['shown_source'] == 'script' and pick is not None:
        # the game gave no list: the tool decides from the event script what it can; the rest needs the emperor's word
        cond = '; '.join(f'{k}: {pick[k]}' for k in ('trigger', 'allow') if pick.get(k))
        if pick['shown'] is False:
            return {'ok': False, 'refused_by_tool': True, 'event': view['event'], 'option': pick,
                    'output': f'refused: the event script hides this option for our empire ({cond})',
                    'hint': 'pick one of the options list_popups shows'}
        if pick['shown'] is None or pick.get('enabled') is not True and 'enabled' in pick:
            what = 'whether the window shows it' if pick['shown'] is None else 'whether it is enabled'
            return {'ok': False, 'refused_by_tool': True, 'event': view['event'], 'option': pick,
                    'output': f'refused: the event script does not decide {what} ({cond})',
                    'hint': 'force=true once the emperor has looked at the window and confirms the option is there'}
        send_force = True       # shown and enabled by the script: the check the native side cannot do is done
    was_paused = _is_paused(pipe)
    r = pipe.answer_event(pid, idx, force=send_force)
    chosen = next((o for o in all_opts if o['index'] == idx), None)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'event': view['event'], 'option': chosen}
    if send_force and not force:
        out['shown_source'] = 'script'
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
    # What the caller needs to decide about continuing: the pause flag now and the popups still open (the answer closes its
    # popup on a later frame, so look a few times before counting it as still open).
    import time
    left = None
    for i in range(4):
        left = pipe.list_popups().get('popups') or []
        if not any(str(p.get('player_event_id')) == str(pid) for p in left) or i == 3:
            break
        time.sleep(0.3)
    out['open_popups_after'] = len(left)
    if out['ok'] and not any(str(p.get('player_event_id')) == str(pid) for p in left):
        # an answer need not move any number the before/after comparison looks at: the popup leaving the game's own open
        # list is the read-back (minister 2249: every answer came back `confirmed: false`)
        out['read_back_confirmed'] = f'popup {pid} left the open list after the answer'
    out['paused_after'] = _is_paused(pipe)
    if resume:
        why = None if out['ok'] else 'the answer did not work'
        if why is None and left:
            why = f'{len(left)} popup(s) still open'
        if why is None and out['paused_after'] is None:
            why = 'pause state unknown'
        if why is None and out['paused_after'] is False:
            why = 'game is not paused'
        if why:
            out['resumed'] = False
            out['resume_skipped'] = why
        else:
            pipe.exec_console('game_paused false')   # explicit false, never the argument-less toggle (what the unpause tool sends)
            out['paused_after'] = _is_paused(pipe)
            out['resumed'] = out['paused_after'] is False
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
