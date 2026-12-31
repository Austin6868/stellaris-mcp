"""Diplomacy: proposals answers, galactic community, intel, espionage, diplomatic standing.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from .actions_core import _as_list_any, _dlc_requirements, _f_int, _f_or_none, _strip_fmt_any, _system_owners, _visible_systems, action



_VTBL_NAMES: dict = {}


def action_vtbl_names() -> dict:
    """{vtable RVA hex: action name} read from the installed stellaris.exe: every .rdata vtable whose slot 0x70 points to a
    name function 'lea rax, "ACTION_XXX"; ret'. The hard-coded _ACTION_VTBLS was built on 4.6.0; after the 4.6.1 update
    every RVA moved and proposals showed as unknown (minister 2449 / 2451). Cached per exe size + mtime (~2 s to build)."""
    import json
    import struct
    from . import config
    exe = config.GAME_DIR / 'stellaris.exe'
    try:
        st = exe.stat()
    except OSError:
        return {}
    key = f'{st.st_size}:{int(st.st_mtime)}'
    if _VTBL_NAMES.get('_key') == key:
        return _VTBL_NAMES
    cache = config.SAVE_DIR.parent / 'mcp_action_vtbls.json'
    try:
        c = json.loads(cache.read_text(encoding='utf-8'))
        if c.get('_key') == key:
            _VTBL_NAMES.clear()
            _VTBL_NAMES.update(c)
            return _VTBL_NAMES
    except (OSError, ValueError):
        pass
    data = exe.read_bytes()
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    nsec = struct.unpack_from('<H', data, pe + 6)[0]
    opt = struct.unpack_from('<H', data, pe + 20)[0]
    image_base = struct.unpack_from('<Q', data, pe + 24 + 24)[0]
    secs = []
    for i in range(nsec):
        o = pe + 24 + opt + 40 * i
        name = data[o:o + 8].rstrip(bytes(1)).decode(errors='replace')
        vsize, va, rsize, raw = struct.unpack_from('<IIII', data, o + 8)
        secs.append((name, va, max(vsize, rsize), raw, rsize))

    def off(rva):
        for _n, va, size, raw, rsize in secs:
            if va <= rva < va + size and rva - va < rsize:
                return raw + rva - va
        return None
    rd = next((x for x in secs if x[0] == '.rdata'), None)
    out = {'_key': key}
    if rd:
        _n, va, _size, raw, rsize = rd
        names = {}
        for o in range(raw, raw + rsize - 8, 8):
            fn = struct.unpack_from('<Q', data, o)[0] - image_base
            if not 0x1000 < fn < 0x4000000:
                continue
            if fn not in names:
                fo = off(fn)
                nm = None
                if fo is not None and data[fo:fo + 3] == bytes((0x48, 0x8d, 0x05)) and data[fo + 7] == 0xc3:
                    so = off(fn + 7 + struct.unpack_from('<i', data, fo + 3)[0])
                    if so is not None:
                        s = data[so:so + 80].split(bytes(1), 1)[0]
                        if s.startswith(b'ACTION_') and s.upper() == s and s.replace(b'_', b'').isalnum():
                            nm = 'action_' + s[7:].decode().lower()
                names[fn] = nm
            if names[fn]:
                out[hex(va + (o - raw) - 0x70)] = names[fn]
    # Second pass: action classes whose name function is dynamic (slot 0x70 is not 'lea rax, name; ret'). Their constructors
    # call the action base constructor with the action number: 'mov edx, <id>; call <base ctor>; ... lea rax, <vtable>', and
    # the registry (sub_185940) pairs numbers with names: 'lea r8, "action_xxx"; mov edx, <id>'. Campaign 8, 2335: Thek'Qlak's
    # invite to federation (4.6.1 vtable 0x259d400, id 0x2ebd) showed as unknown.
    tx = next((x for x in secs if x[0] == '.text'), None)
    if tx and rd:
        t_va, t_raw, t_rsize = tx[1], tx[3], tx[4]
        r_va, r_rsize = rd[1], rd[4]
        code = data[t_raw:t_raw + t_rsize]
        reg = {}
        i = code.find(bytes((0x4C, 0x8D, 0x05)))
        while i >= 0:
            if code[i + 7] == 0xBA:
                so = off(t_va + i + 7 + struct.unpack_from('<i', code, i + 3)[0])
                if so is not None:
                    s = data[so:so + 80].split(bytes(1), 1)[0]
                    if s.startswith(b'action_') and s.replace(b'_', b'').isalnum():
                        reg[struct.unpack_from('<I', code, i + 8)[0]] = s.decode()
            i = code.find(bytes((0x4C, 0x8D, 0x05)), i + 1)
        cands, targets = [], {}
        i = code.find(bytes((0xBA,)))
        while 0 <= i < len(code) - 10:
            if code[i + 5] == 0xE8:
                aid = struct.unpack_from('<I', code, i + 1)[0]
                if aid in reg:
                    tgt = t_va + i + 10 + struct.unpack_from('<i', code, i + 6)[0]
                    targets[tgt] = targets.get(tgt, 0) + 1
                    cands.append((i, aid, tgt))
            i = code.find(bytes((0xBA,)), i + 1)
        base = max(targets, key=targets.get) if targets else None
        known = set(out.values())
        for i, aid, tgt in cands:
            if tgt != base or reg[aid] in known:
                continue
            win = code[i + 10:i + 0x100]
            j = win.find(bytes((0x48, 0x8D, 0x05)))
            while j >= 0:
                vt = t_va + i + 10 + j + 7 + struct.unpack_from('<i', win, j + 3)[0]
                if r_va <= vt < r_va + r_rsize:
                    out.setdefault(hex(vt), reg[aid])
                    break
                j = win.find(bytes((0x48, 0x8D, 0x05)), j + 1)
    try:
        cache.write_text(json.dumps(out), encoding='utf-8')
    except OSError:
        pass
    _VTBL_NAMES.clear()
    _VTBL_NAMES.update(out)
    return _VTBL_NAMES


# ---------------- 外交：答复对方发来的提案（命令层，和外交答复窗口点"接受 / 拒绝"一样） ----------------

# Fallback only - built on v4.6.0; action_vtbl_names() reads the installed exe. 行动虚表 → 行动名（2026-11-30：扫工厂 sub_acb620 里每个 'mov edx, 编号 … lea 虚表'，编号按注册表 sub_185940 对名字；60 项，手工核对过 7 项）
_ACTION_VTBLS = {
    # 附庸 / 宗主类（2026-12-02 补：这些不在工厂 sub_acb620 里，另有构造函数如 sub_c22020；按虚表槽 0x70 的名字函数
    # "lea rax, ACTION_XXX; ret" 反查——全 exe 68 个行动虚表，与原表 57 个一致（4 个只是本地化键少了 _status 后缀））
    '0x25a6160': 'action_cancel_subject_integration',
    '0x25a6308': 'action_integrate_subject',
    '0x25a64b0': 'action_negotiate_existing_agreement',
    '0x25a6690': 'action_propose_secret_fealty',
    '0x25a6838': 'action_pledge_secret_fealty',
    '0x25a69e0': 'action_propose_to_break_secret_fealty',
    '0x25a6b88': 'action_break_secret_fealty',
    '0x25a6d30': 'action_ask_to_become_subjugated',
    '0x25a6f10': 'action_ask_to_be_released_subject',
    '0x25a70b8': 'action_release_subject',
    '0x25a7260': 'action_demand_subjugation',  # 2253.01 Quvarian 发来：要求我方臣服（构造 sub_c23a40，行动编号 0x2eb1）
    # 名字函数是动态的（槽 0x70 不是 lea+ret），按基类构造 sub_a48c70 前的 "mov edx, 行动编号" 反查注册表（2026-12-02，大臣 2285 报）
    '0x2594db0': 'action_invite_to_federation',  # 构造 sub_ad1c20，编号 0x2ebd
    '0x2593ce8': 'action_offer_trade_deal',
    '0x258f200': 'action_open_pre_ftl_homeworld',
    '0x258f3a8': 'action_stop_pre_ftl_trade',
    '0x258f550': 'action_pre_ftl_trade',
    '0x258f6f8': 'action_stratified_technological_enlightenment',
    '0x258f8a0': 'action_end_ideological_rivalry',
    '0x258fa48': 'action_declare_ideological_rival',
    '0x258fc30': 'action_make_rival',
    '0x258fdd8': 'action_ask_for_federation_association_status',
    '0x258ff80': 'action_insult',
    '0x2590128': 'action_end_rivalry',
    '0x25902d0': 'action_embassy',
    '0x2590478': 'action_sow_peace',
    '0x2590620': 'action_open_borders',
    '0x25907c8': 'action_close_borders',
    '0x2590970': 'action_recall_embassy',
    '0x2590b18': 'action_open_technological_enlightenment',
    '0x2590cc0': 'action_stop_societal_enlightenment',
    '0x2590e68': 'action_societal_enlightenment',
    '0x2591010': 'action_reveal_presence',
    '0x25911d8': 'action_invite_adopt_ideology',
    '0x2591380': 'action_start_proxy_war',
    '0x2591528': 'action_stop_stratified_technological_enlightenment',
    '0x25916d0': 'action_form_waystation_pact',
    '0x2591878': 'action_break_migration_pact',
    '0x2591a20': 'action_form_migration_pact',
    '0x2591bc8': 'action_break_defensive_pact',
    '0x2591d70': 'action_form_commercial_pact',
    '0x2591f18': 'action_break_non_aggression_pact',
    '0x25920c0': 'action_form_non_aggression_pact',
    '0x2592268': 'action_break_waystation_pact',
    '0x2592410': 'action_ask_to_join_galactic_empire',
    '0x25925b8': 'action_break_research_agreement',
    '0x2592760': 'action_form_research_agreement',
    '0x259f520': 'action_form_research_agreement',  # 2449.01: second class, same name function (slot 0x70 sub_aca3e0) as 0x2592760; the name scan kept one vtable per function
    '0x2592908': 'action_break_commercial_pact',
    '0x2592ab0': 'action_break_support',
    '0x2592c58': 'action_support_independence',
    '0x2592e00': 'action_break_guarantee',
    '0x2592fa8': 'action_guarantee_independence',
    '0x2593150': 'action_harm_relation',
    '0x25932f8': 'action_manage_spy_network',
    '0x25934a0': 'action_build_spy_network',
    '0x2593648': 'action_improve_relation',
    '0x2593998': 'action_cancel_trade_deal',
    '0x2593b40': 'action_accept_trade_deal_vote',
    '0x2593e90': 'action_stop_open_technological_enlightenment',
    '0x2594388': 'action_remove_imperial_council_member',
    '0x2594530': 'action_offer_peace_diplomacy_view',
    '0x25946d8': 'action_offer_peace',
    '0x25937f0': 'action_offer_trade_deal',  # 不经通用工厂：专用构造 sub_ac8ec0（编号 0x3080）；条款内容还没解出
    '0x25948b8': 'action_declare_war',
    '0x2594a60': 'action_vote_for_federation_type',
    '0x2594c08': 'action_vote_for_federation_law',
    '0x2594f58': 'action_make_claims_diplomacy_view',
    '0x2595100': 'action_ask_to_leave_federation',
    '0x25952a8': 'action_leave_federation',
    '0x2595450': 'action_ask_to_join_federation',
    '0x25955f8': 'action_kick_from_federation',
    '0x25957a0': 'action_form_defensive_pact',
    '0x2595948': 'action_end_federation_association_status',
    '0x2595af0': 'action_revoke_federation_association_status',
    '0x2595c98': 'action_offer_federation_association_status',
}


def _proposal_direction(row: dict, me) -> dict:
    """Who proposed and who must answer one row of the pending tables.

    Static, 4.6.2 (docs/re_notes.md 2026-12-14 "direction of a pending proposal"): the propose command files a clone of the
    action in the RECIPIENT's table B under key = counter << 32 | recipient id; the action's +0x20 (party_a) is the sender,
    +0x24 (party_b) the recipient. The answer command finds the country by the key's low half and never checks who posts
    the answer, so this filter is the only thing between the tool and answering in another empire's name.
    Table A (list "a") holds actions the table owner sent itself (seen on the vote path only: TODO(RE)); never ours to answer.
    """
    a, b, low = row.get('party_a'), row.get('party_b'), row.get('key_low')
    mine = (lambda x: x is not None and me is not None and str(x) == str(me))
    to_owner = row.get('list') == 'b' and b is not None and b == low and a != b and (me is None or mine(b))
    if to_owner:
        direction = 'to_us'
    elif mine(a) or row.get('list') == 'a':
        direction = 'from_us'
    else:
        direction = 'unknown'
    return {'proposer': a, 'answerer': b, 'direction': direction,
            'awaiting_us': direction == 'to_us' and row.get('state') == 1}


def _player_id(ctx):
    try:
        return ctx.snapshot(86400).player_country_id()
    except Exception:  # noqa: BLE001
        return None


@action('list_diplomatic_proposals', '还没结果的外交提案（只读，直接读游戏内存我方的两张表）：行动名、proposer（发起方）/ answerer（应答方）、'
        'direction（to_us = 对方发给我们、等我们答复；from_us = 我方发出的）、awaiting_us（只有 true 的才能 answer_proposal）、key。'
        '我方发给别国的提案挂在对方的表里，这里看不到（list_diplomatic_options 会说对方正在考虑）',
        params={})
def _list_diplomatic_proposals(ctx) -> dict:
    from .localisation import render
    r = ctx.pipe().request('diplo_pending')
    rows = r.get('pending')
    if rows is None:
        return {'available': False, 'note': '读不到（特征码缺失或不在游戏中）'}
    names = {}
    me = _player_id(ctx)
    try:
        s = ctx.snapshot(300)
        for cid, c in s.countries().items():
            if isinstance(c, dict):
                names[str(cid)] = render(c.get('name'))
    except Exception:  # noqa: BLE001
        pass
    for row in rows:
        row['action'] = action_vtbl_names().get(row.get('vtbl_rva')) or _ACTION_VTBLS.get(row.get('vtbl_rva')) or             '未知（' + str(row.get('vtbl_rva')) + '）'
        for k in ('party_a', 'party_b'):
            row[k + '_name'] = names.get(str(row.get(k)))
        row.update(_proposal_direction(row, me))
        row['proposer_name'], row['answerer_name'] = row.get('party_a_name'), row.get('party_b_name')
    return {'available': True, 'pending': rows, 'awaiting_us': sum(1 for x in rows if x.get('awaiting_us')),
            'note': '答复：run_action answer_proposal {key, accept: true/false}，只对 awaiting_us = true 的行。不答复的提案到期会自动作废'}


def _country_name(snap, cid):
    """The shown name of a country in a snapshot; None for no country (-1) or one the snapshot does not have."""
    from .localisation import render
    try:
        c = snap.countries().get(str(cid))
        return (render(c.get('name')) or None) if isinstance(c, dict) else None
    except Exception:  # noqa: BLE001
        return None


def diplo_window_rows(pipe, get_snap=None, open_only: bool = False) -> list | None:
    """The recorded incoming diplomacy windows with the action and both countries named. get_snap: called only when there
    is a row to name. None when the core cannot list them. Used by list_diplo_windows, lifecycle_status and watch_events."""
    rows = pipe.request('diplo_windows').get('windows')
    if rows is None:
        return None
    if open_only:
        rows = [x for x in rows if x.get('open') == 1]
    snap = None
    if rows and get_snap is not None:
        try:
            snap = get_snap()
        except Exception:  # noqa: BLE001 - the window is worth reporting without the names
            snap = None
    names = action_vtbl_names() if rows else {}
    for row in rows:
        vt = hex(int(row.get('action_vtbl_rva') or 0))
        row['action'] = names.get(vt) or _ACTION_VTBLS.get(vt) or f'unknown ({vt})'
        for k in ('from', 'to'):
            row[k + '_name'] = _country_name(snap, row.get(k)) if snap is not None else None
        # status 1 = still waiting for our answer (same field the pending-proposal table uses)
        row['pending_answer'] = row.get('status') == 1
    return rows


def fealty_to_us(s, overlord=None) -> list[dict]:
    """Subjects of other empires that pledged secret fealty to us. The save keeps the flag only on the pledging side: the
    subject's relation entry towards us has secret_fealty = yes, our own entry has nothing (docs/re_notes.md). Pledges
    between other empires are not ours to know and are left out."""
    me = str(s.player_country_id())
    out = []
    for cid, c in s.countries().items():
        if str(cid) == me or not isinstance(c, dict) or _opinion_entry(s, cid, me).get('secret_fealty') != 'yes':
            continue
        lord = c.get('overlord')
        if overlord is not None and str(lord) != str(overlord):
            continue
        out.append({'country_id': int(cid), 'name': _country_name(s, cid), 'overlord_id': lord,
                    'overlord': _country_name(s, lord) if lord is not None else None})
    return out


def pending_without_window(ctx, windows) -> list[dict]:
    """Proposals that wait for our answer while no window is open for them (minister, campaign 9, 2265: an embassy proposal
    was pending, no window ever listed it). Empty when the pending table cannot be read."""
    shown = {str(w.get('key')) for w in windows or [] if w.get('open') == 1}
    try:
        rows = _list_diplomatic_proposals(ctx).get('pending') or []
    except Exception:  # noqa: BLE001 - an extra: the window list stands without it
        return []
    return [{k: r.get(k) for k in ('key', 'action', 'proposer', 'proposer_name')}
            for r in rows if r.get('awaiting_us') and str(r.get('key')) not in shown]


@action('list_diplo_windows', '外交窗口（只读，读游戏内存）：本核心加载以来打开过的"外交来函"窗口（incoming_diplomacy_view，提案和只有 Ok 的通知，'
        '如对方宣誓秘密效忠），带是否还开着、行动名、双方、状态。这类窗口会让游戏停住，list_popups 看不到。'
        'pending_without_window = proposals that wait for our answer although no window is open for them (answer_proposal {key, accept})',
        params={})
def _list_diplo_windows(ctx) -> dict:
    """Minister 2328 (campaign 8): a 'Pledge Secret Fealty' notification (Ok only) froze the game; nothing listed it."""
    rows = diplo_window_rows(ctx.pipe(), lambda: ctx.snapshot(86400))
    if rows is None:
        return {'available': False, 'note': 'core without the incoming-diplomacy hook (reload the core)'}
    return {'available': True, 'windows': rows, 'pending_without_window': pending_without_window(ctx, rows),
            'note': 'close_diplo_window {seq} closes one (seq omitted = newest open). A window still waiting for an answer '
                    '(pending_answer) should be answered with answer_proposal instead - closing it may count as declining'}


@action('close_diplo_window', '【会改动游戏】关闭一个外交来函窗口——和点窗口上的 Ok / 关闭一样（调窗口自己的关闭函数）。'
        '还在等答复的提案默认不关（关闭可能等于拒绝），要关须 force=true；先用 answer_proposal 答复',
        params={'seq': 'list_diplo_windows 里的 seq（省略 = 最新一个开着的）', 'force': '对等答复的提案也关，默认 false'},
        # Closing a window changes no save state: the save comparison only reported 'no change' (minister 2347.12). The
        # action confirms itself by reading the window list back.
        skip_verify_if=lambda ctx, *a, **k: True)
def _close_diplo_window(ctx, seq=None, force: bool = False) -> dict:
    rows = _list_diplo_windows(ctx).get('windows') or []
    open_rows = [x for x in rows if x.get('open') == 1 and (seq is None or int(x['seq']) == int(seq))]
    if not open_rows:
        raise ValueError('no such open incoming diplomacy window (list_diplo_windows)')
    row = open_rows[-1]
    if row.get('pending_answer') and not force:
        raise ValueError(f"window #{row['seq']} ({row['action']}) still waits for an answer: answer_proposal {{key: '{row['key']}', "
                         "accept}} first, or force=true to just close it (may count as declining)")
    r = ctx.pipe().request('close_diplo_window', seq=int(row['seq']))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'window': row}
    if out['ok']:
        after = next((x for x in _list_diplo_windows(ctx).get('windows') or [] if x.get('seq') == row['seq']), None)
        out['confirmed'] = bool(after) and after.get('open') == 0
    return out


@action('answer_proposal', '【会改动游戏】答复对方发给我们的外交提案——和外交答复窗口点"接受 / 拒绝"一样（游戏校验提案是否还在）。'
        '只接受 list_diplomatic_proposals 里 awaiting_us = true 的 key：游戏自己不查是谁在答复，别的 key 一律拒绝',
        params={'key': 'list_diplomatic_proposals 里的 key（字符串）', 'accept': 'true 接受 / false 拒绝', 'dry_run': '只校验，默认 false'})
def _answer_proposal(ctx, key, accept: bool, dry_run: bool = False) -> dict:
    # The game's answer command takes any key and answers in that country's name (it resolves the country from the key).
    # The UI only ever offers the player the proposals addressed to the player: same filter here, dry run included.
    row = next((x for x in _list_diplomatic_proposals(ctx).get('pending') or [] if str(x.get('key')) == str(key)), None)
    if row is None:
        raise ValueError(f'no pending proposal with key {key} in our tables (list_diplomatic_proposals)')
    if not row.get('awaiting_us'):
        raise ValueError(f"proposal {key} ({row.get('action')}) is not ours to answer: direction {row.get('direction')}, "
                         f"proposer {row.get('proposer')}, answerer {row.get('answerer')}, state {row.get('state')}")
    r = ctx.pipe().request('diplo_answer', key=str(key), accept=bool(accept), dry_run=bool(dry_run))
    res = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if dry_run or not res['ok']:
        return res
    # A decline changes nothing the save comparison looks at (minister 2212.08: "confirmed false" + the "game may have
    # refused" warning on a decline that had worked). The answer's own trace is the row leaving the pending table.
    import time
    gone = False
    for i in range(6):  # the command runs on the next frame
        if i:
            time.sleep(0.2)
        if not any(str(x.get('key')) == str(key) for x in _list_diplomatic_proposals(ctx).get('pending') or []):
            gone = True
            break
    res['answered'] = gone
    if gone:
        res['read_back_confirmed'] = 'the proposal left the pending table (a decline shows nothing else in the save)'
    return res


# ---------------- 银河议会（Galactic Community） ----------------
# 存档：顶层 galactic_community = {members, proposed（提案队列，决议 ID）, voting（正在表决的决议 ID，没有就不写）, passed / laws,
# council, focus, cooldown, election, community_formed, category_timers, type_timers …}；顶层 resolution = {ID: {type, country（提案国）,
# supporters, opponents, abstain …}}。【2026-11-30 第 4 局 2252.04 实看】members / proposed / emissaries / focus / cooldown / community_formed
# 和 resolution.{type, country, supporters}；voting / opponents / laws 等键名来自游戏可执行文件里的字符串，还没在存档里见过。
# 外交权重（diplomatic weight）不在存档里（游戏实时算），TODO(RE)：从内存读。
_RESOLUTION_DEFS: dict = {}


# 已装 DLC（游戏目录 dlc/ 下的文件夹名）。脚本里的 DLC 触发器（has_federations_dlc、has_nemesis …）按名字里的关键词对应；
# 对不上的一律当没装（宁可拦）。2026-11-30 本机只有 dlc013_horizon_signal、dlc014_utopia，脚本里没有对应它们的触发器。
_DLC_ALIAS = {'ancrel': 'ancient_relics', 'paragon': 'paragons', 'force_of_will': 'force_of_will', 'nemesis': 'nemesis',
              'lithoids': 'lithoids', 'megacorp': 'megacorp', 'overlord': 'overlord'}


def _installed_dlc_folders() -> list:
    from . import config
    d = config.GAME_DIR / 'dlc'
    return [x.name.lower() for x in d.iterdir()] if d.is_dir() else []


def _dlc_trigger_installed(trigger: str) -> bool:
    tok = trigger[len('has_'):]
    if tok.endswith('_dlc'):
        tok = tok[:-len('_dlc')]
    if tok.startswith('nemesis'):  # has_nemesis_or_control_fragment 等脚本触发器
        tok = 'nemesis'
    tok = _DLC_ALIAS.get(tok, tok)
    return any(tok in f for f in _installed_dlc_folders())


def _resolution_defs() -> dict:
    """common/resolutions + resolution_categories + static_modifiers：{键: {category, group, level, cost_influence, target, modifiers}}"""
    if _RESOLUTION_DEFS:
        return _RESOLUTION_DEFS
    import re
    from . import config
    from .clausewitz import parse_script
    gd = config.GAME_DIR / 'common'
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    vars_ = {}
    for f in sorted((gd / 'scripted_variables').glob('*.txt')):
        vars_.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))

    def load(folder):
        out = {}
        for f in sorted((gd / folder).glob('*.txt')):
            raw = f.read_bytes()
            local = dict(vars_)
            local.update(dict(num.findall(raw.decode('utf-8-sig', errors='ignore'))))
            try:
                d = parse_script(raw)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict):
                        out[k] = (v, local)
        return out

    cats = {}
    for ck, (cv, _) in load('resolution_categories').items():
        for t in _as_list_any(cv.get('resolution_types')):
            cats[str(t)] = (ck, cv.get('group'))
    mods = {k: v for k, (v, _) in load('static_modifiers').items()}
    for k, (v, local) in load('resolutions').items():
        if not k.startswith('resolution_'):
            continue
        res = v.get('resources') if isinstance(v.get('resources'), dict) else {}
        cost = (res.get('cost') or {}).get('influence') if isinstance(res.get('cost'), dict) else None
        if isinstance(cost, str):
            cost = local.get(cost, cost)
        try:
            cost = float(cost) if cost is not None else None
        except (TypeError, ValueError):
            pass
        m = {}
        for mk in (v.get('modifier') if isinstance(v.get('modifier'), dict) else {}):
            sm = mods.get(mk)
            if isinstance(sm, dict):
                m.update({a: b for a, b in sm.items() if not isinstance(b, dict)})
        cat, group = cats.get(k, (None, None))
        req = _dlc_requirements(v.get('potential'))
        # 近似：要求的 DLC 里装了任意一个就算满足（potential 里多是 OR）；一个都没装 = 不可能提
        _RESOLUTION_DEFS[k] = {'category': cat, 'group': group, 'level': v.get('level'), 'cost_influence': cost,
                               'target': v.get('target') == 'yes', 'modifiers': m or None,
                               'requires_dlc': req or None, 'dlc_ok': (not req) or any(_dlc_trigger_installed(t) for t in req)}
    return _RESOLUTION_DEFS


def _resolution_row(s, rid, names) -> dict:
    from .localisation import table
    r = (s._section('resolution') or {}).get(str(rid))
    if not isinstance(r, dict):
        return {'resolution_id': int(rid), 'missing': True}
    t = r.get('type')
    loc = table()
    d = _resolution_defs().get(t, {})

    def who(key):
        return [{'country_id': int(c), 'country': names.get(str(c))} for c in _as_list_any(r.get(key))]
    row = {'resolution_id': int(rid), 'type': t, 'name': _strip_fmt_any(loc.get(t)), 'desc': _strip_fmt_any(loc.get(f'{t}_desc')),
           'proposer_id': int(r['country']) if r.get('country') is not None else None,
           'proposer': names.get(str(r.get('country'))),
           'supporters': who('supporters'), 'opponents': who('opponents'), 'abstain': who('abstain'),
           'category': d.get('category'), 'cost_influence': d.get('cost_influence'), 'modifiers': d.get('modifiers')}
    extra = {k: v for k, v in r.items() if k not in ('type', 'country', 'supporters', 'opponents', 'abstain')}
    if extra:
        row['other_fields'] = extra
    return row


@action('galactic_community', '银河议会（只读）：成员、正在表决的决议（谁支持 / 反对 / 弃权）、提案队列、已通过的法律、议会状态（重心 / 冷却天数）、'
        '我方是否成员；available=true 时另列游戏里全部决议类型（名字、类别、花费、效果修正），供提案参考（是否满足条件游戏会在提交时校验）',
        params={'available': '是否列出全部决议类型（默认 false）', 'category': '只列这个类别（如 resolution_category_commerce）',
                'include_unavailable': '也列出需要没装 DLC 的决议（默认 false，不列）',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _galactic_community(ctx, available: bool = False, category: str | None = None, max_age_s: float = 60,
                        include_unavailable: bool = False) -> dict:
    from .localisation import render, table
    s = ctx.snapshot(max_age_s)
    gc = s._section('galactic_community') or {}
    names = {str(k): render(v.get('name')) for k, v in s.countries().items() if isinstance(v, dict)}
    me = str(s.player_country_id())
    members = [str(m) for m in _as_list_any(gc.get('members'))]
    out = {'formed': gc.get('community_formed'), 'we_are_member': me in members,
           'members': [{'country_id': int(m), 'country': names.get(m)} for m in members],
           'focus': gc.get('focus'), 'cooldown_days': _f_int(gc.get('cooldown')), 'election_days': _f_int(gc.get('election')),
           'vote_days_left': _f_int(gc.get('days')) if gc.get('voting') is not None else None,
           'voting': [_resolution_row(s, r, names) for r in _as_list_any(gc.get('voting'))],
           'proposed': [_resolution_row(s, r, names) for r in _as_list_any(gc.get('proposed'))]}
    for k in ('passed', 'laws', 'council', 'council_established', 'category_timers', 'type_timers', 'emissaries', 'emergency_fund'):
        if gc.get(k) is not None:
            out[k] = gc.get(k)
    favors = [{'country_id': int(r['country']), 'country': names.get(str(r['country'])), 'num_favors': _f_int(r.get('num_favors'))}
              for r in s._relations(me) if r.get('num_favors') not in (None, '0') and r.get('country') is not None]
    if favors:
        out['favors_raw'] = favors
    out['diplomatic_weight'] = None
    for row in out['voting']:  # 表决中：supporters / opponents / abstain 就是已投的票
        row['our_vote'] = ('support' if any(x['country_id'] == int(me) for x in row['supporters']) else
                           'oppose' if any(x['country_id'] == int(me) for x in row['opponents']) else
                           'abstain' if any(x['country_id'] == int(me) for x in row['abstain']) else None)
    for row in out['proposed']:
        row['our_stance'] = ('support' if any(x['country_id'] == int(me) for x in row['supporters']) else
                             'oppose' if any(x['country_id'] == int(me) for x in row['opponents']) else None)
    out['notes'] = ['voting 为空 = 现在没有决议在表决（cooldown_days 是休会剩余天数，之后队列里支持最多的上会，表决期 1440 天）；'
                    'vote_days_left = 当前表决剩余天数',
                    '外交权重游戏实时算、不在存档里，暂不可读（TODO(RE)）',
                    '投票 / 对提案表态 / 提新决议：run_action galactic_community_act']
    if available:
        loc = table()
        rows = []
        for k, d in sorted(_resolution_defs().items()):
            if category and d.get('category') != category:
                continue
            if not d.get('dlc_ok') and not include_unavailable:
                continue
            rows.append({'type': k, 'name': _strip_fmt_any(loc.get(k)), **d})
        out['resolution_types'] = rows
    return out


@action('galactic_community_act', '【dry_run=false 时会改动游戏】银河议会操作（和界面同一套命令，游戏校验并给出拒绝原因）。'
        'what：vote_support / vote_oppose / vote_abstain = 给正在表决的决议投票（resolution_id 默认取当前表决的那个）；'
        'support / oppose / abstain = 对提案队列里的决议表态（影响谁先上会）；propose = 提新决议（type = 决议键，只支持无目标决议，花影响力）。'
        '注意：游戏对 propose 的校验只查成员 / 已有待决提案 / 已被提过 / 类别冷却，【不查决议自己的 allow 条件】'
        '（如废除一条没通过的法律也会说接受）——提之前自己确认条件',
        params={'what': 'vote_support / vote_oppose / vote_abstain / support / oppose / abstain / propose',
                'resolution_id': '决议 ID（galactic_community 返回里的 resolution_id）', 'type': 'propose 用：决议键',
                'dry_run': '只让游戏校验不执行，默认 false', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _galactic_community_act(ctx, what: str, resolution_id=None, type: str | None = None, dry_run: bool = False,
                            max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    gc = s._section('galactic_community') or {}
    me = str(s.player_country_id())
    if me not in [str(m) for m in _as_list_any(gc.get('members'))]:
        raise ValueError('我方不是银河议会成员')
    what = str(what)
    if what.startswith('vote_'):
        voting = gc.get('voting')
        if voting is None:
            raise ValueError('现在没有决议在表决（看 galactic_community 的 cooldown_days）')
        if resolution_id is None:
            resolution_id = voting
        if str(resolution_id) != str(voting):
            # 游戏对"给不在表决的决议投票"的 dry_run 也会说接受，所以这里先拦
            raise ValueError(f'决议 {resolution_id} 不在表决；正在表决的是 {voting}')
    elif what in ('support', 'oppose', 'abstain'):
        if resolution_id is None:
            raise ValueError('需要 resolution_id（提案队列里的）')
        if str(resolution_id) not in [str(x) for x in _as_list_any(gc.get('proposed'))]:
            raise ValueError(f'决议 {resolution_id} 不在提案队列：{_as_list_any(gc.get("proposed"))}')
    elif what == 'propose':
        if not type:
            raise ValueError('propose 需要 type（决议键，见 galactic_community available=true）')
        d = _resolution_defs().get(str(type))
        if d is None:
            raise ValueError(f'没有决议类型 {type}')
        if not d.get('dlc_ok'):
            # 游戏的提案校验不查 potential，这里不拦就等于绕过 DLC 限制（不公平）
            raise ValueError(f'{type} 需要没装的 DLC（{d.get("requires_dlc")}），按规则不能提')
        if d.get('target'):
            raise ValueError('有目标的决议（制裁 / 谴责等）还不支持：目标字段格式未逆向，TODO(RE)')
    else:
        raise ValueError('what 只能是 vote_support / vote_oppose / vote_abstain / support / oppose / abstain / propose')
    kw = {'what': what, 'dry_run': bool(dry_run)}
    if resolution_id is not None:
        kw['resolution_id'] = int(resolution_id)
    if type:
        kw['type'] = str(type)
    r = ctx.pipe().request('galactic_community', **kw)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'request': kw}
    if what == 'propose':
        out['warning'] = '游戏校验不查决议的 allow 条件（如废除需要对应法律已生效），请自行确认'
    return out


# ---------------- 情报（只读，按情报等级解锁，和外交界面"情报"页一样） ----------------
# 我方对某国的情报值 = country.intel_manager.intel 里 {_tag 国家, _value {intel}}（0~100）。common/intel_levels：值 → 等级 → 各类别档位；
# common/intel_categories/04_intel_military.txt：军事档 1 = 相对舰队实力 / 恒星基地 / 宣战理由 / AI 备战，2 = 舰队详情 / 将领，
# 3 = 全部舰队（位置），4 = 舰队指令 / 隐形舰队。这里只给到解锁的档位。
_INTEL_LEVELS: list = []


def _intel_levels() -> list:
    if _INTEL_LEVELS:
        return _INTEL_LEVELS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'intel_levels').glob('*.txt')):
        d = parse_script(f.read_bytes())
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(v, dict) and isinstance(v.get('intel'), list):
                lo, hi = (int(x) for x in v['intel'][:2])
                _INTEL_LEVELS.append({'level': k, 'min': lo, 'max': hi,
                                      **{c: int(v.get(c, 0)) for c in ('government', 'diplomacy', 'economy', 'technology', 'military')}})
    _INTEL_LEVELS.sort(key=lambda x: x['min'])
    return _INTEL_LEVELS


def _intel_on(s, cid: str) -> int:
    _, me = s.country(None)
    for e in (me.get('intel_manager') or {}).get('intel') or []:
        for x in (e if isinstance(e, list) else [e]):
            if isinstance(x, dict) and str(x.get('_tag')) == cid:
                return _f_int((x.get('_value') or {}).get('intel')) or 0
    return 0


def military_intel_tier(s, cid) -> int:
    """Our military intel category tier on country `cid` (0 when no level is reached or the game files are not at hand)."""
    try:
        val = _intel_on(s, str(cid))
        lv = next((x for x in _intel_levels() if x['min'] <= val <= x['max']), None)
    except OSError:
        return 0
    return int((lv or {}).get('military') or 0)


@action('intel_report', '我方对某国的情报（只读，按情报等级解锁，等同外交界面情报页）：情报值 / 等级 / 各类别档位、我方间谍网（使节、实力）；'
        '军事档 >=1 给相对舰队实力档位和对方恒星基地，>=2 给舰队构成，>=3 给全部军用舰队位置和战力。没解锁的不给',
        params={'country_id': '对方国家 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _intel_report(ctx, country_id, max_age_s: float = 60) -> dict:
    from .localisation import render
    from .gamestate import _power_bucket, _f
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    cid = str(int(country_id))
    if cid == me or cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 不是已接触的他国')
    val = _intel_on(s, cid)
    lv = next((x for x in _intel_levels() if x['min'] <= val <= x['max']), None) or {'level': None, 'military': 0}
    mil = lv.get('military', 0)
    _, them = s.country(cid)
    _, us = s.country(me)
    out = {'country_id': int(cid), 'country': render(them.get('name')), 'intel': val, 'intel_level': lv.get('level'),
           'category_tiers': {c: lv.get(c) for c in ('government', 'diplomacy', 'economy', 'technology', 'military')}}
    net = next(((k, v) for k, v in (s._section('spy_networks') or {}).items()
                if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
    if net:
        k, v = net
        lid = v.get('leader')
        out['our_spy_network'] = {'spy_network_id': int(k), 'envoy_id': int(lid) if lid else None,
                                  'envoy': s._leader_name(lid) if lid else None,
                                  'power': round(float(v.get('power') or 0), 1), 'formed': v.get('formed')}
    nxt = {1: 30, 2: 60, 3: 90, 4: 99}
    out['military'] = {'tier': mil, 'next_tier_at_intel': nxt.get(mil + 1)}
    if mil >= 1:
        out['military']['relative_fleet_power'] = _power_bucket(_f(them.get('military_power')), _f(us.get('military_power')))
        owners = _system_owners(s)
        sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
        G = s._section('galactic_object')
        sbs = []
        for sysid, o in owners.items():
            if o != cid:
                continue
            for sb in _as_list_any((G.get(sysid) or {}).get('starbases')):
                lvl = (sm.get(str(sb)) or {}).get('level')
                if lvl and lvl != 'starbase_level_outpost':
                    sbs.append({'system_id': int(sysid), 'system': s._system_name(sysid), 'level': lvl.replace('starbase_level_', '')})
        out['military']['starbases_above_outpost'] = sorted(sbs, key=lambda x: x['level'])
        out['military']['outposts'] = sum(1 for o in owners.values() if o == cid)
    if mil >= 2:
        fleets = s._section('fleet')
        ships = s._section('ships') or {}
        sd = s.gs.section('ship_design')
        rows = []
        # 档 2（舰队详情）= 看得见的舰队能看构成；看全部舰队要档 3。所以档 2 只列我方传感器内（近似：我方星系 1 跳内）的
        seen = None if mil >= 3 else _visible_systems(s, 1)
        for ref in (them.get('fleets_manager') or {}).get('owned_fleets') or []:
            fid = str(ref.get('fleet') if isinstance(ref, dict) else ref)
            f = fleets.get(fid)
            if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military':
                continue
            loc0 = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if seen is not None and str(loc0) not in seen:
                continue
            comp = {}
            for sh in _as_list_any(f.get('ships')):
                d = sd.get(str(((ships.get(str(sh)) or {}).get('ship_design_implementation') or {}).get('design')))
                gs = d.get('growth_stages') if isinstance(d, dict) else None
                gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
                size = gs.get('ship_size') or '?'
                comp[size] = comp.get(size, 0) + 1
            row = {'fleet_id': int(fid), 'ships': sum(comp.values()), 'composition': comp}
            if mil >= 3:
                loc = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
                row.update({'military_power': round(float(f.get('military_power') or 0), 1),
                            'system_id': int(loc) if loc is not None else None, 'system': s._system_name(loc)})
            rows.append(row)
        rows.sort(key=lambda r: -r['ships'])
        out['military']['fleets'] = rows
        if mil < 3:
            out['military']['note'] = '档 2：只列我方传感器内的舰队、只有构成；全部舰队的位置 / 战力要情报 90+'
    if mil < 1:
        out['military']['note'] = '军事情报未解锁（情报 30+ 才有相对实力）'
    out['how_to_raise'] = '派使节建间谍网：run_action assign_envoy {leader_id, country_id, mission: "spy_network"}'
    return out


# ---------------- 谍报行动（间谍网界面 Launch） ----------------
_ESPOP_DEFS: dict = {}


def _espop_defs() -> dict:
    if _ESPOP_DEFS:
        return _ESPOP_DEFS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'espionage_operation_types').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not (isinstance(v, dict) and k.startswith('operation_')):
                continue
            res = v.get('resources') if isinstance(v.get('resources'), dict) else {}
            req = _dlc_requirements(v.get('potential'))
            _ESPOP_DEFS[k] = {'cost': res.get('cost'), 'upkeep': res.get('upkeep'), 'spy_power_cost': v.get('spy_power_cost'),
                              'stages': v.get('stages'), 'requires_dlc': req or None,
                              'dlc_ok': (not req) or any(_dlc_trigger_installed(t) for t in req)}
    return _ESPOP_DEFS


@action('start_operation', '【dry_run=false 时会改动游戏】对某国发起谍报行动（间谍网界面 Launch 同款命令，游戏校验情报等级 / 花费 / 一次一个等）。'
        '默认 operation_gather_information（20 影响力，成功加情报并临时提高间谍网等级上限）。list=true 只列可用行动',
        params={'country_id': '目标国家 ID', 'operation': '行动键，默认 operation_gather_information', 'dry_run': '只校验，默认 false',
                'list': '只列出行动类型（花费、需要的 DLC）',
                'auto_start': '界面 autolaunch 勾：条件 / 资产齐了自动开始（命令 +0x74），默认 false'})
def _start_operation(ctx, country_id=None, operation: str = 'operation_gather_information', dry_run: bool = False,
                     list: bool = False, auto_start: bool = False) -> dict:  # noqa: A002
    defs = _espop_defs()
    if list:
        return {'operations': [{'operation': k, **v} for k, v in sorted(defs.items()) if v['dlc_ok']]}
    if country_id is None:
        raise ValueError('要给 country_id')
    d = defs.get(str(operation))
    if d is None:
        raise ValueError(f'没有行动 {operation}（start_operation list=true）')
    if not d['dlc_ok']:
        raise ValueError(f'{operation} 需要没装的 DLC {d["requires_dlc"]}')
    s = ctx.snapshot(30)
    me = str(s.player_country_id())
    cid = str(int(country_id))
    net = next((k for k, v in (s._section('spy_networks') or {}).items()
                if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
    if net is None:
        raise ValueError(f'没有我方对 {cid} 的间谍网')
    r = ctx.pipe().request('start_operation', operation=str(operation), network_id=int(net), target_country=int(cid),
                           dry_run=bool(dry_run), auto_start=bool(auto_start))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'spy_network_id': int(net), 'operation': operation,
            'cost': d['cost'], 'dry_run': bool(dry_run)}


@action('build_habitat', '【dry_run=false 时会改动游戏】让建造船在某星球处建轨道栖息地（和界面"建造巨构 → Habitat Central Complex → 点星球"同一条命令，'
        '游戏校验位置 / 花费 / 是否已有船在建，拒绝时给原因）。可选位置见 habitat_targets',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '星球 ID（habitat_targets 里的）', 'dry_run': '只校验，默认 false',
                'type': '巨构键，默认 habitat_central_complex'})
def _build_habitat(ctx, fleet_id, planet_id, dry_run: bool = False, type: str = 'habitat_central_complex') -> dict:  # noqa: A002
    r = ctx.pipe().request('build_megastructure', fleet_id=int(fleet_id), planet_id=int(planet_id), type=str(type),
                           dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'note': '"Cost: |1 200 |1 1500" = 影响力 / 合金不够. The cost the game quotes here is the real one (our modifiers included)'}


# ---------------- 外交态势（2026-12-02，存档核对；大臣缺口 A） ----------------
# 存档：国家 X 的 relations_manager.relation 里 {owner=X, country=Y} 那条 = X 对 Y 的看法：relation_current（总看法）、
# modifier 列表（{modifier, value, start_date?, decay?}）、trust、threat、hostile / borders / 各协定。
# 宣战理由：国家 X 的 modules.standard_diplomacy_module.casus_belli = [{type, owner（省略 = 0）, country}]——X 持有的、对 country 的 CB。
# 【已验证 2331.01】两个堕落帝国都没有 CB 模块条目；1 / 16777221 / 16777223 / 1174405132 对我方有 cb_subjugation。

def _opinion_entry(s, owner_id: str, target_id: str) -> dict:
    _, c = s.country(owner_id)
    for r in _as_list_any((c.get('relations_manager') or {}).get('relation')):
        if isinstance(r, dict) and str(r.get('country')) == str(target_id):
            return r
    return {}


def _cbs_of(s, owner_id: str) -> list:
    _, c = s.country(owner_id)
    mod = ((c.get('modules') or {}).get('standard_diplomacy_module') or {})
    return [x for x in _as_list_any(mod.get('casus_belli')) if isinstance(x, dict)]


@action('list_diplomatic_standing', '外交态势（只读，只看接触过的国家）：每个国家对我方的看法（总值 + 各项修正：谁因为什么喜欢 / 讨厌我们）、'
        '信任、威胁、协定，以及谁对我们握有宣战理由（casus belli）、我们对谁有；secret_fealty_to_us = 向我方秘密效忠的别国附庸及其宗主',
        params={'country_id': '只看这一个国家（可选）', 'max_age_s': '快照最大陈旧秒数，默认 300'})
def _list_diplomatic_standing(ctx, country_id=None, max_age_s: float = 300) -> dict:
    from .gamestate import RELATION_FLAGS
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    known = s.known_country_ids() - {me}
    if country_id is not None:
        if str(country_id) not in known:
            raise ValueError(f'没有接触过国家 {country_id}')
        known = {str(country_id)}
    ours = {}
    for x in _cbs_of(s, me):
        ours.setdefault(str(x.get('country')), []).append(x.get('type'))
    rows = []
    for cid in sorted(known, key=lambda x: int(x)):
        try:
            _, c = s.country(cid)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(c, dict):
            continue
        theirs = _opinion_entry(s, cid, me)
        mine = _opinion_entry(s, me, cid)
        mods = []
        for m in _as_list_any(theirs.get('modifier')):
            if isinstance(m, dict):
                key = m.get('modifier')
                mods.append({'modifier': key, 'name': render({'key': str(key)}) or key, 'value': _f_or_none(m.get('value')),
                             'since': m.get('start_date'), 'decays': m.get('decay') == 'yes'})
        their_cb = sorted({x.get('type') for x in _cbs_of(s, cid) if str(x.get('country')) == me and str(x.get('owner', '0')) == str(cid)})
        pacts = [k for k in RELATION_FLAGS if mine.get(k) not in (None, 'no')]
        rows.append({'country_id': int(cid), 'name': render(c.get('name')), 'type': c.get('type'),
                     'relation_value': _f_or_none(theirs.get('relation_current')), 'opinion_modifiers': mods,
                     'their_trust': _f_or_none(theirs.get('trust')), 'their_threat_from_us': _f_or_none(theirs.get('threat')),
                     'pacts_and_flags': pacts,
                     'casus_belli_they_hold_on_us': their_cb, 'casus_belli_we_hold_on_them': sorted(set(ours.get(cid, [])))})
        if mine.get('is_rival') == 'yes':  # rival_date = declared + MIN_RIVAL_YEARS (10)
            rows[-1]['our_rivalry_locked_until'] = mine.get('rival_date')
    danger = [r for r in rows if set(r['casus_belli_they_hold_on_us']) - {'cb_proxy_war'}]
    return {'snapshot_date': s.date, 'countries': rows,
            'secret_fealty_to_us': fealty_to_us(s),
            'watch': [{'country_id': r['country_id'], 'name': r['name'], 'cb': r['casus_belli_they_hold_on_us'],
                       'relation_value': r['relation_value']} for r in danger],
            'note': 'relation_value = 存档 relation_current（两个方向存的是同一个数，不是单方看法；含理念等存档里没有的基础项，'
                    '所以和修正之和对不上）。对方态度的来源看 opinion_modifiers（对方那条关系里的修正）。'
                    'watch = 对我方握有实质宣战理由的国家（cb_proxy_war 是代理战争，单列不算）。堕落帝国的惩戒多半走事件而不是 CB，'
                    '看 opinion_modifiers 里的 opinion_refused_fallen_empire_request 之类'}
