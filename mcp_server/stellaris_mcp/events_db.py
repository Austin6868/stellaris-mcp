"""游戏事件定义索引（读 <游戏目录>/events/*.txt）：事件 id → 类型、标题、选项、是否弹窗。

用途：存档里的 player_event 只有事件 id，没有选项；要分清"等待抉择的弹窗 / 纯通知"，并给出选项文本，得查事件定义。
做法：先用正则扫一遍所有文件建 "id → (文件, 偏移)" 索引（便宜），查到哪个事件才把那个事件块切出来用 Clausewitz 解析。
分类（启发式）：hide_window=yes → hidden（不弹窗）；选项 ≤ 1 → notification（只有一个关闭/确认按钮）；≥ 2 → decision（要抉择）。
注意：选项可能带 trigger/allow 条件，游戏里实际显示的可能少于定义里的数量；这里列的是定义里的全部选项。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import config
from .clausewitz import Repeated, parse_script, strip_comments
from .localisation import render, table

_ID_LINE = re.compile(rb'^\s*id\s*=\s*"?([A-Za-z0-9_.\-]+)"?', re.M)
_EVENT_HEAD = re.compile(rb'([a-z_]+_event|event)\s*=\s*\{', re.M)


@lru_cache(maxsize=1)
def _index() -> dict[str, tuple[Path, int]]:
    idx: dict[str, tuple[Path, int]] = {}
    for p in sorted((config.GAME_DIR / 'events').glob('*.txt')):
        data = p.read_bytes()
        for m in _ID_LINE.finditer(data):
            idx.setdefault(m.group(1).decode(), (p, m.start()))
    return idx


def _extract_block(data: bytes, id_pos: int) -> tuple[str, bytes] | None:
    """从 id 行往前找最近的 "xxx_event = {"，再按大括号配对切出整个事件块。"""
    heads = [m for m in _EVENT_HEAD.finditer(data, max(0, id_pos - 400), id_pos)]
    if not heads:
        return None
    h = heads[-1]
    start = h.end() - 1  # 指向 '{'
    depth, i, n = 0, start, len(data)
    in_str = False
    while i < n:
        c = data[i]
        if c == 0x22:  # "
            in_str = not in_str
        elif not in_str:
            if c == 0x23:  # # 注释到行尾
                j = data.find(b'\n', i)
                i = n if j < 0 else j
                continue
            if c == 0x7B:
                depth += 1
            elif c == 0x7D:
                depth -= 1
                if depth == 0:
                    return h.group(1).decode(), data[start + 1:i]
        i += 1
    return None


_FMT = re.compile(r'§.|£[a-z_]+£?')
_REF = re.compile(r'\$([A-Za-z0-9_.\-]+)\$')



_SPACES = re.compile(r' {2,}')  # an icon code between two spaces leaves a double space


def _loc(key: str | None) -> str | None:
    """本地化 + 展开 $其他key$ 引用（最多 3 层）+ 去掉 §G…§! 颜色码和 £图标£。
    Iterative: three substitution rounds instead of recursion."""
    if not key:
        return None
    tbl = table()
    t = tbl.get(key, key)
    for _ in range(3):
        t = _REF.sub(lambda m: tbl[m.group(1)] if m.group(1) in tbl else m.group(0), t)
    return _SPACES.sub(' ', _FMT.sub('', t)).replace('\\n', '\n')


def _classify(options: list[dict], hide_window: bool) -> tuple[str, str]:
    if hide_window:
        return 'hidden', '事件定义 hide_window=yes，不弹窗'
    plain = [o for o in options if not o['conditional']]
    cond = [o for o in options if o['conditional']]
    if len(plain) >= 2:
        return 'decision', f'{len(plain)} 个无条件选项，需要抉择'
    if not cond:
        return 'notification', '只有一个确认按钮'
    keys = [o['key'] or '' for o in options]
    base = keys[0]
    share = sum(k.startswith(base) for k in keys) / len(keys)
    if not plain and share >= 0.6:
        return 'likely_notification', '选项多是同一按钮按帝国类型给的变体（如 .a / .a.mech），实际通常只显示一个'
    return 'maybe_decision', '有带条件的选项，实际显示几个取决于条件，以游戏内为准'


# Event options that add one of these modifiers are dangerous: answer_event refuses them unless accept_danger=true.
# Emperor 2426 ("别要外星人的药"): accepting the machine fallen empire's inoculations (fallen_machine_empire.11 option a) adds
# machine_empire_inoculations; ~10 years later fallen_machine_empire.12 may replace it with machine_empire_mutations
# ("Incompatible Inoculations": pop happiness -20%, logistic growth -10%, leader lifespan -10 for 3600 days) - 19 planets fell
# below 40 stability in the 2426 timeline. The good outcome (.13) is a coin flip the emperor does not want.
DANGEROUS_MODIFIERS = {
    'machine_empire_inoculations': 'machine fallen empire inoculations: can turn into "Incompatible Inoculations" (fallen_machine_empire.12): '
                                   'pop happiness -20%, growth -10%, leader lifespan -10 for 10 years - empire-wide stability collapse (2426)',
    'machine_empire_inoculations_xenophobe': 'machine fallen empire inoculations (xenophobe variant): same risk as machine_empire_inoculations',
}


def _option_dangers(option: dict) -> list[str]:
    """Reasons an option is dangerous: add_modifier of a DANGEROUS_MODIFIERS key anywhere in its effects (explicit stack, no recursion)."""
    out, stack = [], [option]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        for k, v in node.items():
            if k == 'add_modifier':
                for am in (v if isinstance(v, list) else [v]):
                    m = am.get('modifier') if isinstance(am, dict) else None
                    if m in DANGEROUS_MODIFIERS and DANGEROUS_MODIFIERS[m] not in out:
                        out.append(DANGEROUS_MODIFIERS[m])
            stack.append(v)
    return out


# What the player reads in an event window besides the title and the option names (minister 2215.08, situation.5):
# the description, each option's tooltip text and the game's summary of the option's visible effects.
_NOT_SHOWN = frozenset(('trigger', 'allow', 'exclusive_trigger', 'hidden_effect', 'ai_chance', 'limit', 'icon'))
_BRANCHES = frozenset(('if', 'else_if', 'else', 'random_list', 'random', 'switch'))
_NOT_EFFECTS = frozenset(('name', 'icon', 'trigger', 'allow', 'exclusive_trigger', 'ai_chance', 'hidden_effect', 'custom_tooltip',
                          'default_hide_option', 'is_dialog_only', 'response_text', 'tag', 'custom_gui', 'sound'))


def _descriptions(desc, keys: bool = False) -> list[dict]:
    """`desc = key` or one / several `desc = { text = key trigger = { ... } }`: [{'text', 'conditional', 'when'}] in file
    order; `when` is the variant's trigger as script and `_trigger` the parsed block (only on a conditional one).
    An option's `name` has the same two shapes (first_contact.15: three names, one per ethic); `keys` adds the
    localisation key of each as 'key'."""
    out = []
    for v in (desc if isinstance(desc, Repeated) else [desc]):
        key = v if isinstance(v, str) else (v.get('text') if isinstance(v, dict) else None)
        if isinstance(key, str) and key:
            trig = v.get('trigger') if isinstance(v, dict) else None
            # 2026-12-18 (preftl.180): `exclusive_trigger` is the variant's condition too; the game shows the first
            # exclusive variant that holds and only otherwise one of the plain ones
            excl = isinstance(v, dict) and 'exclusive_trigger' in v and trig is None
            if excl:
                trig = v['exclusive_trigger']
            out.append({**({'key': key} if keys else {}), 'text': _loc(key), 'conditional': trig is not None,
                        **({'exclusive': True} if excl else {})})
            if trig is not None:
                out[-1]['when'] = _script(trig) if isinstance(trig, dict) else str(trig)
                out[-1]['_trigger'] = trig
    return out


# ---- which description variant the window shows to us ----
# Each variant's trigger is evaluated against what we know about our own country: the empire kind (from the authority),
# its country flags and the portrait of its founder species. Three-valued: True / False / None = it asks for something
# not read here. The game's scripted triggers (common/scripted_triggers) are expanded, so `is_human_species = yes`
# becomes its species_portrait list. Minister 2219.10, situation.15: every variant sits behind
# `owner = { is_human_prescripted_empire ... has_country_flag ... is_human_species ... is_gestalt ... }`.
#
# The empire kinds as the game's scripted triggers define them (read 2026-12-14): is_hive_empire = has_authority
# auth_hive_mind, is_machine_empire = has_authority auth_machine_intelligence, is_gestalt = has_ethic
# ethic_gestalt_consciousness (the two gestalt authorities require it), is_regular_empire = a normal country type without
# that ethic. They are answered from the kind and not expanded.
_KIND_TRIGGERS = {'is_regular_empire': {'regular'}, 'is_hive_empire': {'hive'}, 'is_machine_empire': {'machine'},
                  'is_gestalt': {'hive', 'machine'}}
_LOGIC = frozenset(('AND', 'OR', 'NOR', 'NOT', 'NAND'))
_SYSTEM_LINKS = frozenset(('solar_system', 'system'))    # two spellings of the same scope link in the game's texts
_NULL_ID = '4294967295'
_CAPITAL_LINKS = frozenset(('capital', 'capital_scope'))
_TO_OUR_COUNTRY = frozenset(('owner',))   # the popup is ours: the owner of its situation / planet / fleet / pop is us
# `controller = { }` is our country only where the root is a ship or a fleet of ours (country.1150 is a ship_event);
# the controller of a planet or a starbase can be an occupier.
_CONTROLLER_ROOTS = frozenset(('ship_event', 'fleet_event'))
_EVAL_DEPTH = 24      # nested blocks + scripted-trigger expansions; a scripted trigger that calls itself ends here
_EVAL_STEPS = 4000


def empire_kind(authority: str | None) -> str | None:
    """'hive' / 'machine' / 'regular' from a country's authority; None when it is not known."""
    if not isinstance(authority, str) or not authority:
        return None
    return {'auth_hive_mind': 'hive', 'auth_machine_intelligence': 'machine'}.get(authority, 'regular')


@lru_cache(maxsize=1)
def _crisis_path_perks() -> frozenset:
    """Ascension perks whose script opens a crisis path (`activate_crisis_progression = ..._path`; 4.6.2: six perks, and
    nothing else in common/ or events/ uses that effect). Menace perks are granted by the crisis levels of such a path."""
    out: set[str] = set()
    for p in sorted((config.GAME_DIR / 'common' / 'ascension_perks').glob('*.txt')):
        try:
            d = parse_script(p.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            if k != '_values' and 'activate_crisis_progression' in _dump(v).split():
                out.add(k)
    return frozenset(out)


def _dump(x) -> str:
    """Every key and string of a parsed block, flat (explicit stack, bounded): enough to ask "does this block use effect X"."""
    parts: list[str] = []
    stack: list = [x]
    n = 0
    while stack and n < 20000:
        y = stack.pop()
        n += 1
        if isinstance(y, str):
            parts.append(y)
        elif isinstance(y, dict):
            stack.extend(y.keys())
            stack.extend(y.values())
        elif isinstance(y, (list, tuple)):
            stack.extend(y)
    return ' '.join(parts)


def _menace_perks(country) -> frozenset | None:
    """Every `menp_...` id written anywhere in the country block (explicit stack, bounded); None = unknown.
    How a save stores a menace perk has NOT been observed (no campaign dump holds a `menp_` string, nobody has one), so an
    empty scan is trusted only when the country cannot have one: none of its ascension perks opens a crisis path
    (`_crisis_path_perks`; a country block without `ascension_perks` has picked none). With such a perk and no `menp_` id
    found the answer is unknown, and a trigger asking for a perk stays undecided."""
    if not isinstance(country, dict):
        return None
    found: set[str] = set()
    stack: list = [country]
    n = 0
    while stack and n < 200000:
        x = stack.pop()
        n += 1
        if isinstance(x, str):
            if x.startswith('menp_'):
                found.add(x)
        elif isinstance(x, dict):
            stack.extend(x.keys())
            stack.extend(x.values())
        elif isinstance(x, (list, tuple)):
            stack.extend(x)
    if found:
        return frozenset(found)
    aps = country.get('ascension_perks')
    if isinstance(aps, dict):
        aps = aps.get('_values')
    aps = [aps] if isinstance(aps, str) else (aps or [])
    if not isinstance(aps, list) or any(a in _crisis_path_perks() for a in aps if isinstance(a, str)):
        return None
    return frozenset()


def country_facts(country: dict | None, species_db: dict | None = None) -> dict:
    """What a description trigger may ask about our own country, from its save block (+ the species table for the
    founder's portrait): {'kind', 'authority', 'flags', 'portrait', 'ethics', 'origin', 'civics'}; a value that could not be
    read is None, and a trigger asking for it stays undecided (a country block without a `flags` block counts as not read,
    not as "no flags"; the same for `civics`). Save shapes (campaign 9, 2221-2223): `ethos = { ethics = { "ethic_..." ... }
    }`, `government.origin`, `government = { civics = { "civic_..." ... } }`."""
    c = country if isinstance(country, dict) else {}
    gov = c.get('government') if isinstance(c.get('government'), dict) else {}
    authority = gov.get('authority')
    eth = c['ethos'].get('ethics') if isinstance(c.get('ethos'), dict) else None
    if isinstance(eth, dict):
        eth = eth.get('_values')
    eth = [eth] if isinstance(eth, str) else eth
    origin = gov.get('origin')
    civ = gov.get('civics')
    if isinstance(civ, dict):
        civ = civ.get('_values')
    civ = [civ] if isinstance(civ, str) else civ
    flags = c.get('flags')
    # policy_flags = { "diplo_stance_expansionist" "unrestricted_wars" ... }: the flags of the policies in force
    pol = c.get('policy_flags')
    if isinstance(pol, dict):
        pol = pol.get('_values')
    pol = [pol] if isinstance(pol, str) else pol
    sp = (species_db or {}).get(str(c.get('founder_species_ref'))) if isinstance(species_db, dict) else None
    portrait = sp.get('portrait') if isinstance(sp, dict) else None
    return {'kind': empire_kind(authority), 'authority': authority if isinstance(authority, str) else None,
            'flags': frozenset(flags) if isinstance(flags, dict) else None,
            'portrait': portrait if isinstance(portrait, str) and portrait else None,
            'ethics': frozenset(e for e in eth if isinstance(e, str)) if isinstance(eth, list) and eth else None,
            'origin': origin if isinstance(origin, str) and origin else None,
            'civics': frozenset(x for x in civ if isinstance(x, str)) if isinstance(civ, list) else None,
            'policy_flags': frozenset(x for x in pol if isinstance(x, str)) if isinstance(pol, list) else None,
            'menace_perks': _menace_perks(country)}


@lru_cache(maxsize=1)
def _scripted_triggers() -> dict[str, dict]:
    """name -> parsed body of every scripted trigger of the game (1812 in 4.6.2, 0.05 s). A file that does not parse is
    skipped: its triggers stay unknown, which only leaves a description undecided."""
    out: dict[str, dict] = {}
    for p in sorted((config.GAME_DIR / 'common' / 'scripted_triggers').glob('*.txt')):
        try:
            d = parse_script(p.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict):
            out.update({k: v for k, v in d.items() if k != '_values' and isinstance(v, dict)})
    return out


def _pairs(block) -> list[tuple] | None:
    """(key, value) pairs of a parsed block, a repeated key once per value; None when it is not a plain block."""
    if not isinstance(block, dict) or block.get('_values') or '_op' in block or '_tag' in block:
        return None
    out: list[tuple] = []
    for k, v in block.items():
        if k == '_values':
            continue
        if isinstance(v, Repeated):
            out.extend((k, x) for x in v)
        else:
            out.append((k, v))
    return out


def _combine(op: str, res: list) -> bool | None:
    if op in ('AND', 'NAND'):
        v = False if any(r is False for r in res) else None if any(r is None for r in res) else True
    else:  # OR; NOR and NOT (the game reads NOT with several children as NOR) are its negation
        v = True if any(r is True for r in res) else None if any(r is None for r in res) else False
    return v if v is None or op in ('AND', 'OR') else not v


def _leaf(k: str, v, facts: dict) -> bool | None:
    if not isinstance(v, str):
        return None
    if k in _KIND_TRIGGERS:
        kind = facts.get('kind')
        return None if kind is None or v not in ('yes', 'no') else (kind in _KIND_TRIGGERS[k]) == (v == 'yes')
    if k == 'has_country_flag':
        # `flag@root` = a flag kept per target: how a save writes one has not been seen
        return None if facts.get('flags') is None or '@' in v else v in facts['flags']
    if k == 'species_portrait':   # country scope: the portrait of the country's own species
        return None if not facts.get('portrait') else v == facts['portrait']
    if k == 'has_authority':
        return None if not facts.get('authority') else v == facts['authority']
    if k == 'is_scope_type':      # _leaf is only asked where the scope is our country
        return v == 'country'
    if k == 'has_ethic':
        return None if facts.get('ethics') is None else v in facts['ethics']
    if k == 'has_origin':
        return None if not facts.get('origin') else v == facts['origin']
    if k == 'has_civic':
        return None if facts.get('civics') is None else v in facts['civics']
    if k == 'has_policy_flag':
        return None if facts.get('policy_flags') is None else v in facts['policy_flags']
    if k == 'has_menace_perk':
        return None if facts.get('menace_perks') is None else (v in facts['menace_perks'])
    if k == 'has_valid_civic':    # a civic we do not have is not valid; one we have can still be invalid (its own
        return None if facts.get('civics') is None or v in facts['civics'] else False   # conditions are not read here)
    return None


def _target_saved(name: str, facts: dict) -> bool | None:
    """`exists = event_target:<name>` for the open popup. facts['event_targets'] = the names saved in the popup's own
    scope (save: player_event scope, `saved_event_target` along the `from` chain), facts['global_event_targets'] = the
    names in the save's top-level saved_event_target section; both lower-case, both set by target_facts(). Saved by the
    popup -> True; in neither -> False; only the global one, or the popup's scope not read -> None (whether a global
    target answers here was not checked against the game: 2227.06, first_contact.15 had only local ones)."""
    local, world = facts.get('event_targets'), facts.get('global_event_targets')
    if local is None or world is None:
        return None
    name = name.lower()
    return True if name in local else None if name in world else False


def _opinion_of_us(v, facts: dict | None) -> bool | None:
    """`has_opinion_modifier = { who = root modifier = X }` asked of another country. Only this form: without `who` it is
    about anyone, and a reverse one asks for our own modifiers. facts['opinion_of_us'] comes from target_facts()."""
    held = (facts or {}).get('opinion_of_us')
    if held is None or not isinstance(v, dict) or set(v) != {'who', 'modifier'}:
        return None
    if not all(isinstance(x, str) for x in v.values()) or v['who'].lower() != 'root':
        return None
    return v['modifier'] in held


_NUMBER_OPS = {'>': lambda a, b: a > b, '>=': lambda a, b: a >= b, '<': lambda a, b: a < b, '<=': lambda a, b: a <= b}


def _stockpile_compare(v, facts: dict | None) -> bool | None:
    """`resource_stockpile_compare = { resource = energy value >= 1000 }`. facts['stockpile'] is there only when the caller
    read it from a fresh snapshot of our own country (our_facts(stockpile=True)). A `mult`, a script variable or a plain
    `value = N` stays undecided."""
    stock = (facts or {}).get('stockpile')
    if stock is None or not isinstance(v, dict) or set(v) != {'resource', 'value'} or not isinstance(v['value'], dict):
        return None
    op = _NUMBER_OPS.get(v['value'].get('_op'))
    try:
        want = float(v['value'].get('_value'))
    except (TypeError, ValueError):
        return None
    if op is None or not isinstance(v['resource'], str):
        return None
    return op(stock.get(v['resource'], 0.0), want)


_TOOLTIP_WRAPPERS = frozenset(('custom_tooltip', 'custom_tooltip_fail', 'custom_tooltip_success', 'hidden_trigger'))
_TOOLTIP_TEXTS = frozenset(('text', 'fail_text', 'success_text'))


def trigger_holds(trig, facts: dict, root_is_country: bool, root_type: str | None = None) -> bool | None:
    """Does this trigger block hold for our country? None = undecided. A country fact counts only where the scope is
    known to be our country: at the root of a country_event, inside `owner = { }`, or inside `controller = { }` when
    `root_type` (the event's type) is a ship or fleet event. Inside `event_target:<name> = { }` the facts are those of that
    country, when target_facts() could read it (met, communications open). Explicit stack, no recursion."""
    top = _pairs(trig)
    if top is None:
        return None
    scripted = _scripted_triggers()
    # frame: [operator, negate the result, pairs, next index, results, facts of the scope's country (None = not known)]
    stack: list[list] = [['AND', False, top, 0, [], facts if root_is_country else None]]
    steps = 0
    while True:
        f = stack[-1]
        if f[3] >= len(f[2]):
            v = _combine(f[0], f[4])
            if f[1] and v is not None:
                v = not v
            stack.pop()
            if not stack:
                return v
            stack[-1][4].append(v)
            continue
        steps += 1
        if steps > _EVAL_STEPS:
            return None
        k, v = f[2][f[3]]
        f[3] += 1
        if k in _LOGIC:
            sub = [k, False, _pairs(v), 0, [], f[5]]
        elif (k in _TO_OUR_COUNTRY and (f[5] is None or f[5] is facts)) or (
                k == 'controller' and f[5] is None and root_type in _CONTROLLER_ROOTS):
            sub = ['AND', False, _pairs(v), 0, [], facts]
        elif k.lower().startswith('event_target:') and isinstance(v, dict):
            there = (facts.get('target_countries') or {}).get(k[len('event_target:'):].lower())
            if there is None:
                f[4].append(None)          # not a country, not met, or not saved by this popup
                continue
            sub = ['AND', False, _pairs(v), 0, [], there]
        elif k == 'has_opinion_modifier':
            f[4].append(_opinion_of_us(v, f[5]) if root_is_country else None)     # `who = root` is us only there
            continue
        elif k == 'resource_stockpile_compare':
            f[4].append(_stockpile_compare(v, f[5]))
            continue
        elif k not in _KIND_TRIGGERS and k in scripted and isinstance(v, str) and v in ('yes', 'no'):
            sub = ['AND', v == 'no', _pairs(scripted[k]), 0, [], f[5]]
        elif k == 'exists' and isinstance(v, str) and v.lower().startswith('event_target:'):
            f[4].append(_target_saved(v[len('event_target:'):], facts))     # asks the popup, not the current scope
            continue
        elif k == 'always' and v in ('yes', 'no'):
            f[4].append(v == 'yes')        # holds at any scope
            continue
        elif k in _TOOLTIP_WRAPPERS and isinstance(v, dict):
            inner = [(kk, vv) for kk, vv in (_pairs(v) or []) if kk not in _TOOLTIP_TEXTS]
            if not inner or len(stack) >= _EVAL_DEPTH:
                f[4].append(None)          # nothing to decide (an empty AND would read as True)
            else:
                stack.append(['AND', False, inner, 0, [], f[5]])
            continue
        else:
            f[4].append(_leaf(k, v, f[5]) if f[5] is not None else None)
            continue
        if sub[2] is None or len(stack) >= _EVAL_DEPTH:
            f[4].append(None)
        else:
            stack.append(sub)


def pick_desc(d: dict | None, facts: dict | str | None) -> str | None:
    """The one description variant the window shows to our empire: every variant's trigger is decided for our country and
    exactly one holds. Anything else (a trigger about something not read here, two that hold, no facts) -> None, and the
    caller lists the variants with their conditions instead of guessing. `facts` = country_facts(); a bare empire kind
    ('regular' / 'hive' / 'machine') is accepted too."""
    v = _pick_variant(d, (d or {}).get('desc_variants'), (d or {}).get('_desc_triggers'), facts)
    return v['text'] if v else None


def _pick_variant(d: dict | None, variants, trigs, facts: dict | str | None) -> dict | None:
    variants, trigs = variants or [], trigs or []
    if isinstance(facts, str):
        facts = {'kind': facts}
    if not d or not variants or not isinstance(facts, dict) or len(trigs) != len(variants):
        return None
    root_is_country = d.get('type') == 'country_event'
    for v, t in zip(variants, trigs):       # exclusive variants first, in file order: the first one that holds wins
        if v.get('exclusive'):
            h = trigger_holds(t, facts, root_is_country, d.get('type'))
            if h is None:
                return None                 # an earlier undecided one could be the winner
            if h:
                return v
    held = []
    for v, t in zip(variants, trigs):
        if v.get('exclusive'):
            continue
        h = True if not v.get('conditional') else trigger_holds(t, facts, root_is_country, d.get('type'))
        if h is None:
            return None
        if h:
            held.append(v)
    return held[0] if len(held) == 1 else None


def pick_option_name(d: dict | None, index: int, facts: dict | str | None) -> dict | None:
    """For an option with several `name = { trigger text }` blocks (get(): 'name_variants'): the one the window shows to
    our empire, as {'key', 'text', 'tooltip'?} - same rule as pick_desc (every trigger decided, exactly one holds), else
    None. 'tooltip' = the text of that name's own `<key>.tooltip` localisation key when the game files have one."""
    try:
        o = d['options'][index]
    except (TypeError, KeyError, IndexError):
        return None
    v = _pick_variant(d, o.get('name_variants'), o.get('_name_triggers'), facts)
    if not v:
        return None
    out = {'key': v['key'], 'text': v['text']}
    if f"{v['key']}.tooltip" in table():
        out['tooltip'] = _loc(f"{v['key']}.tooltip")
    return out


def _target_countries(ts) -> dict[str, dict]:
    """Saved event targets that are other countries we have open communications with: {name: country_facts() +
    'opinion_of_us' = the modifiers of its opinion of us (the diplomacy screen lists them), None = no relation entry read}.
    Save: the other country's relations_manager.relation entry with country = us, `modifier` = one {modifier value ...} or a
    list, absent when there is none. Used only to tell which options / texts the window shows; never printed."""
    try:
        known = {str(x) for x in ts.snap.known_country_ids()} - {str(x) for x in ts.snap.pre_communications_ids()}
        out = {}
        for name, (kind, cid) in ts.targets.items():
            if kind != 'country' or cid == ts.me or cid not in known:
                continue
            c = ts.snap.countries().get(cid)
            if not isinstance(c, dict):
                continue
            rel = next((r for r in _listed((c.get('relations_manager') or {}).get('relation'))
                        if isinstance(r, dict) and str(r.get('country')) == ts.me), None)
            held = None if rel is None else frozenset(
                m['modifier'] for m in _listed(rel.get('modifier')) if isinstance(m, dict) and isinstance(m.get('modifier'), str))
            out[name] = {**country_facts(c, ts.snap._section('species_db')), 'opinion_of_us': held}
        return out
    except Exception:  # noqa: BLE001
        return {}


def target_facts(facts: dict | str | None, ts) -> dict | str | None:
    """`facts` plus what the open popup's scope tells a trigger (`ts` = text_scope() of that popup): the names of the
    event targets it saved and the names of the global ones, and what is known of the countries among them. Without a scope `facts` comes back unchanged and
    `exists = event_target:...` stays undecided."""
    if ts is None:
        return facts
    world = set()
    try:
        for t in _listed(ts.snap._section_any('saved_event_target')):
            if isinstance(t, dict) and isinstance(t.get('name'), str):
                world.add(t['name'].lower())
    except Exception:  # noqa: BLE001
        return facts
    base = {'kind': facts} if isinstance(facts, str) else (facts or {})
    return {**base, 'event_targets': frozenset(ts.targets), 'global_event_targets': frozenset(world),
            'target_countries': _target_countries(ts)}


# ---- [Scope.Function] commands in the window text ----
# The localisation text of an event carries bracket commands: "[gateway_system.GetName]", "[Owner.GetResearchers]"
# (minister 2221.12: list_popups printed them as written). The game resolves them in the scope of the open popup, and that
# scope is in the save: player_event = { id event country scope = { type id root? from? saved_event_target = { type id
# name } ... } } (from nests; saved_event_target repeats and also sits inside the nested from). Scope type strings seen
# so far: country, ship, fleet, galactic_object, first_contact, war. Only what the player's own window shows is produced:
# our own objects, systems the popup itself names, countries we have met. Anything else stays as written.
_TOKEN = re.compile(r'\[([A-Za-z_][A-Za-z0-9_:]*(?:\.[A-Za-z_][A-Za-z0-9_:]*)+)\]')
_FROMS = re.compile(r'(?:from)+\Z')
_LEADER = '#leader'       # our own marker for a leader reached through `ruler`; no save scope type is assumed for leaders
_PLANET = '#planet'       # the same for a planet reached through `capital` (the save's scope type for planets: not seen yet)
_CONTACT = '#contact'     # the other side of a first contact of ours before we have met: it has only the contact's name
_FIRST_CONTACT = 'first_contact'   # scope type seen in the save of 2224 (first_contact.5010: { type=first_contact id=5 })
# A saved target that is a situation (unrest.4055 `revolt_situation`, minister 2411). The save's type string for a
# situation has never been seen (no save held such a popup): a type starting with 'situation', or one we do not know
# whose id is a situation of the save's `situations` section, is read as one. TODO(RE): confirm the type string.
_SITUATION = '#situation'
_SAVE_TYPES = frozenset(('country', 'ship', 'fleet', 'galactic_object', 'planet', 'colony', _FIRST_CONTACT, 'pop',
                         'leader', 'species', 'army', 'starbase', 'megastructure', 'war', 'federation', 'sector',
                         'design', 'archaeological_site', 'espionage_operation', 'agreement', 'deposit', 'pop_group'))
_KIND_OF = {'country': 'country', 'ship': 'ship', 'fleet': 'fleet', 'galactic_object': 'system', _LEADER: 'leader',
            _PLANET: 'planet', _CONTACT: 'first contact', 'planet': 'planet', 'colony': 'planet', _SITUATION: 'situation'}
# gendered words of a leader, (male, female), English only; the game's word for any other gender: not known, not guessed
_PRONOUNS = {'gethisher': ('his', 'her'), 'getherhis': ('his', 'her'), 'getshehe': ('he', 'she'),
             'gethimher': ('him', 'her'), 'getherhim': ('him', 'her'),
             'gethimselfherself': ('himself', 'herself'), 'getherselfhimself': ('himself', 'herself')}


def _listed(v) -> list:
    return v if isinstance(v, list) else [] if v is None else [v]


def has_commands(event_id: str) -> bool:
    """Does the window text of this event (title, description(s), option texts, tooltips) hold a bracket command?"""
    d = get(event_id) or {}
    texts = [d.get('title'), d.get('desc')] + [v.get('text') for v in d.get('desc_variants') or []]
    for o in d.get('options') or []:
        texts.append(o.get('text'))
        texts.extend(v.get('text') for v in o.get('name_variants') or [])
        texts.extend(o.get('tooltip') or [])
    return any(isinstance(t, str) and _TOKEN.search(t) for t in texts)


def popup_scope(snap, player_event_id, event: str | None = None) -> dict | None:
    """The scope block of one of OUR open popups in this snapshot. None = the snapshot has no such popup of ours (it
    predates the popup, belongs to another game, or the popup is another country's); {} = it is there without a scope."""
    try:
        me = str(snap.player_country_id())
        rows = _listed(snap._section_any('player_event'))
    except Exception:  # noqa: BLE001
        return None
    for e in rows:
        if isinstance(e, dict) and str(e.get('id')) == str(player_event_id):
            if str(e.get('country')) != me or (event and e.get('event') != event):
                return None
            return e['scope'] if isinstance(e.get('scope'), dict) else {}
    return None


_DEFINED_TEXT = re.compile(rb'\bdefined_text\s*=\s*\{')
_BRACE_OR_QUOTE = re.compile(rb'[{}"]')
_DEFINED_NAME = re.compile(rb'\bname\s*=\s*"?([A-Za-z0-9_]+)"?')


@lru_cache(maxsize=1)
def _scripted_loc() -> dict[str, bytes | None]:
    """name (lower case) -> the body of its `defined_text` block in the game's common/scripted_loc (comments removed): the
    custom commands such as GetResearchers, 1393 names in 4.6.2. Nothing is parsed here - parsing all 30 files took 2.4 s,
    too long for the event watcher, which is a new process each time; _defined_text() parses the one block asked for.
    A name defined twice maps to None (which one wins: not known)."""
    out: dict[str, bytes | None] = {}
    for p in sorted((config.GAME_DIR / 'common' / 'scripted_loc').glob('*.txt')):
        try:
            data = strip_comments(p.read_bytes())
        except OSError:
            continue
        pos = 0
        while True:
            h = _DEFINED_TEXT.search(data, pos)
            if h is None:
                break
            depth, in_str, end = 1, False, None
            for m in _BRACE_OR_QUOTE.finditer(data, h.end()):
                c = m.group()
                if c == b'"':
                    in_str = not in_str
                elif not in_str:
                    depth += 1 if c == b'{' else -1
                    if depth == 0:
                        end = m.start()
                        break
            if end is None:          # an unclosed block: the rest of this file is not read
                break
            body = data[h.end():end]
            nm = _DEFINED_NAME.search(body)
            if nm:
                n = nm.group(1).decode('ascii', 'replace').lower()
                out[n] = None if n in out else body
            pos = end + 1
    return out


@lru_cache(maxsize=256)
def _defined_text(name: str) -> dict | None:
    """The parsed `defined_text` block of this name (lower case), or None: unknown, defined twice, does not parse, or the
    block found is not the one of that name (the index takes the first `name =` in a block)."""
    body = _scripted_loc().get(name)
    if body is None:
        return None
    try:
        x = parse_script(body)
    except Exception:  # noqa: BLE001
        return None
    return x if isinstance(x, dict) and isinstance(x.get('name'), str) and x['name'].lower() == name else None


def scripted_text(name: str, facts: dict | None) -> str | None:
    """The text a scripted-loc command gives for OUR country, or None when that is not certain. Rules from the game's own
    000_example.txt: every `text` whose trigger holds is a candidate; `random` defaults to yes (several candidates = a
    random pick, not predicted here); `random = no` takes the highest weight, ties the first; `default` when none holds."""
    x = _defined_text(name.lower())
    if not isinstance(x, dict) or not isinstance(facts, dict):
        return None
    held = []
    for t in _listed(x.get('text')):
        if not isinstance(t, dict) or not isinstance(t.get('localization_key'), str):
            return None
        h = True if t.get('trigger') is None else trigger_holds(t['trigger'], facts, True)
        if h is None:
            return None
        if h:
            held.append(t)
    if not held:
        key = x.get('default')
    elif len(held) == 1 or (x.get('random') == 'no' and not any('weight' in t for t in held)):
        key = held[0]['localization_key']
    else:
        return None
    return _loc(key) if isinstance(key, str) and key in table() else None


class TextScope:
    """Resolves bracket commands of one popup's text. `scope` = popup_scope(); `facts` = country_facts() of our country
    (None: scripted-loc commands stay as written); `event_type` = 'country_event' / 'situation_event' / ...
    Scope heads: This, Root, From / FromFrom..., event_target:<name>, a saved target's bare name; anything else is read as
    a link from This. Links: owner, solar_system, fleet, ruler, capital (our own country only); of a first contact of
    ours: owner, contactcountry, leader (our envoy). Commands: GetName, GetAdj, GetRulerName, a leader's GetHerHis /
    GetSheHe / ... (English) and, for our own country, the game's scripted loc. Names are case-insensitive, as in the
    game. No recursion.
    `notes` collects, for a command that stays as written, what its scope is when that can be named."""

    def __init__(self, snap, scope: dict | None, facts: dict | None = None, event_type: str | None = None,
                 location: str | None = None):
        self.snap, self.scope = snap, scope if isinstance(scope, dict) else {}
        self.location = location.lower().split('.') if isinstance(location, str) else []
        self.facts, self.event_type = facts if isinstance(facts, dict) else None, event_type
        self.me = str(snap.player_country_id())
        self.this = self._as_situation(self._obj(self.scope)) or ('', '')   # ('', '') = a scope whose kind we do not know
        self.notes: dict[str, str] = {}
        self._fleets: set[str] | None = None
        self._known: set[str] | None = None
        # 2026-12-18: the countries of the popup's own `from` chain are shown by the window itself (preftl.180 title
        # "[From.GetName]"), met or not
        self._from_countries: set[str] = set()
        o = self._obj(self.scope.get('from'))      # only the first `from`: deeper ones are not what the window shows
        if o and o[0] == 'country':
            self._from_countries.add(o[1])
        self.targets: dict[str, tuple[str, str]] = {}
        node, depth = self.scope, 0
        while isinstance(node, dict) and depth < 8:       # the top level first: it is the innermost scope
            for t in _listed(node.get('saved_event_target')):
                o = self._as_situation(self._obj(t))
                if o and isinstance(t.get('name'), str):
                    self.targets.setdefault(t['name'].lower(), o)
            node, depth = node.get('from'), depth + 1

    @staticmethod
    def _obj(node) -> tuple[str, str] | None:
        if isinstance(node, dict) and isinstance(node.get('type'), str) and node.get('id') is not None:
            return node['type'], str(node['id'])
        return None

    def situation(self, sid: str) -> dict | None:
        v = ((self.snap._section('situations') or {}).get('situations') or {}).get(str(sid))
        return v if isinstance(v, dict) else None

    def _as_situation(self, o: tuple[str, str] | None) -> tuple[str, str] | None:
        if o is None or o[0] == _SITUATION:
            return o
        t, i = o
        if (t.startswith('situation') or t not in _SAVE_TYPES) and self.situation(i) is not None:
            return _SITUATION, i
        return o

    def situation_parties(self) -> list[str]:
        """Country ids the popup's situations are about besides us: each saved situation's owner and the owner of the
        planet it targets (the revolt's victim). For act-of-war warnings; the window names them."""
        out: list[str] = []
        for t, i in [self.this, *self.targets.values()]:
            sit = self.situation(i) if t == _SITUATION else None
            if sit is None:
                continue
            cands = [sit.get('country')]
            tg = self._obj(sit.get('target'))
            if tg and tg[0] == 'planet':
                pl = (self.snap._section('planets').get('planet') or {}).get(tg[1])
                cands.append(pl.get('owner') if isinstance(pl, dict) else None)
            elif tg and tg[0] == 'country':
                cands.append(tg[1])
            for c in cands:
                if c is not None and str(c) not in (self.me, _NULL_ID) and str(c) not in out:
                    out.append(str(c))
        return out

    def _ours(self) -> set[str]:
        if self._fleets is None:
            c = self.snap.countries().get(self.me)
            refs = (c.get('fleets_manager') or {}).get('owned_fleets') if isinstance(c, dict) else None
            self._fleets = {str(r['fleet']) for r in _listed(refs) if isinstance(r, dict) and r.get('fleet') is not None}
        return self._fleets

    def _met(self, cid: str) -> bool:
        if self._known is None:
            self._known = {str(x) for x in self.snap.known_country_ids()}
        return cid == self.me or cid in self._known or cid in self._from_countries

    def _points_at_capital_of(self, cid: str) -> bool:
        """Does the event's `location = from.capital_scope[.solar_system]` name the capital of this country? Then the
        window shows that planet / system, so naming it is fair; any other foreign capital is not ours to know."""
        loc = self.location
        if len(loc) < 2 or not _FROMS.match(loc[0]) or loc[1] not in ('capital', 'capital_scope'):
            return False
        node = self.scope
        for _ in range(len(loc[0]) // 4):
            node = node.get('from') if isinstance(node, dict) else None
        return self._obj(node) == ('country', cid)

    def _contact(self, fc_id: str) -> dict | None:
        fc = (self.snap._section('first_contacts').get('contacts') or {}).get(fc_id)
        return fc if isinstance(fc, dict) and str(fc.get('owner')) == self.me else None

    def _our_fleet_of_ship(self, ship_id: str) -> str | None:
        sh = self.snap._section('ships').get(ship_id)
        fid = str(sh.get('fleet')) if isinstance(sh, dict) and sh.get('fleet') is not None else None
        return fid if fid in self._ours() else None

    def _link(self, obj: tuple[str, str], link: str) -> tuple[str, str] | None:
        t, i = obj
        us = ('country', self.me)
        if t == 'ship':
            fid = self._our_fleet_of_ship(i)
            if fid is None:
                return None
            if link == 'fleet':
                return 'fleet', fid
            t, i = 'fleet', fid                            # owner / solar_system of a ship = those of its fleet
        if t == _SITUATION:
            # situations.situations[id] = { type country target={ type=planet id=658 } ... } (2411.07 save). The window
            # names the situation's owner and its target, so they are named whether met or ours, like the `from` country.
            sit = self.situation(i)
            if sit is None:
                return None
            if link == 'owner' and sit.get('country') is not None:
                self._from_countries.add(str(sit['country']))
                return 'country', str(sit['country'])
            tg = self._obj(sit.get('target'))
            if link == 'target' and tg:
                if tg[0] == 'planet':
                    return _PLANET, tg[1]
                if tg[0] == 'country':
                    self._from_countries.add(tg[1])
                    return tg
            return None
        if t == _FIRST_CONTACT:
            # first_contacts.contacts[id] = { owner country name leader ... }; only our own study is ours to read
            fc = self._contact(i)
            if fc is None:
                return None
            if link == 'owner':
                return us
            if link == 'contactcountry' and fc.get('country') is not None:
                cid = str(fc['country'])
                return ('country', cid) if self._met(cid) else (_CONTACT, i)
            if link == 'leader' and fc.get('leader') is not None:
                ld = self.snap._section('leaders').get(str(fc['leader']))
                ours = isinstance(ld, dict) and str(ld.get('country')) == self.me
                return (_LEADER, str(fc['leader'])) if ours else None
            if link in _SYSTEM_LINKS and fc.get('location') is not None and str(fc['location']) != _NULL_ID:
                return 'galactic_object', str(fc['location'])      # where the contact was made (the panel shows it)
            return None
        if link == 'owner':
            if t == 'country':
                return t, i
            if t == 'fleet':
                return us if i in self._ours() else None
            # the popup is ours, so the situation it is about is ours (the save's type string for it: not relied on)
            return us if t not in _KIND_OF and (t, i) == self.this and self.event_type == 'situation_event' else None
        if link in _SYSTEM_LINKS and t == 'fleet' and i in self._ours():
            f = self.snap._section('fleet').get(i)
            origin = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin') if isinstance(f, dict) else None
            return ('galactic_object', str(origin)) if origin is not None else None
        if link in _SYSTEM_LINKS and t == _PLANET:      # only reached through a capital we may name / a situation's target
            pl = (self.snap._section('planets').get('planet') or {}).get(i)
            origin = (pl.get('coordinate') or {}).get('origin') if isinstance(pl, dict) else None
            return ('galactic_object', str(origin)) if origin is not None else None
        if link == 'ruler' and t == 'country' and self._met(i):
            c = self.snap.countries().get(i)
            return (_LEADER, str(c['ruler'])) if isinstance(c, dict) and c.get('ruler') is not None else None
        if link in _CAPITAL_LINKS and t == 'country' and (obj == us or self._points_at_capital_of(i)):
            # country.capital is the capital's colony id, not its planet id (docs/re_notes.md 2026-12-14)
            c = self.snap.countries().get(i)
            pid = self.snap._colony_to_planet().get(str(c['capital'])) if isinstance(c, dict) and c.get('capital') is not None else None
            return (_PLANET, str(pid)) if pid is not None else None
        return None

    def _resolve(self, parts: list[str]) -> tuple[str, str] | None:
        head, rest = parts[0], parts[1:]
        if head == 'this':
            obj = self.this
        elif head == 'root':
            obj = self._obj(self.scope.get('root')) or self.this
        elif _FROMS.match(head):
            node = self.scope
            for _ in range(len(head) // 4):
                node = node.get('from') if isinstance(node, dict) else None
            obj = self._obj(node)
        elif head.startswith('event_target:'):
            obj = self.targets.get(head[len('event_target:'):])
        elif head in self.targets:
            obj = self.targets[head]
        else:
            obj, rest = self.this, parts
        for link in rest:
            if obj is None:
                return None
            obj = self._link(obj, link)
        return obj

    def _our_planet(self, obj: tuple[str, str]) -> tuple[str, dict] | None:
        """(planet id, block) of a saved `planet` / `colony` target when the planet is ours; any other planet is not
        ours to name (a saved target says nothing about whether we know it)."""
        t, i = obj
        if t == 'colony':
            i = self.snap._colony_to_planet().get(i)
        elif t != 'planet':
            return None
        pl = (self.snap._section('planets').get('planet') or {}).get(str(i)) if i is not None else None
        return (str(i), pl) if isinstance(pl, dict) and str(pl.get('owner')) == self.me else None

    def _name(self, obj: tuple[str, str]) -> str | None:
        t, i = obj
        if t in ('planet', 'colony'):
            op = self._our_planet(obj)
            return (render(op[1].get('name')) or None) if op else None
        if t == 'country':
            c = self.snap.countries().get(i) if self._met(i) else None
            return (render(c.get('name')) or None) if isinstance(c, dict) else None
        if t == 'ship':
            sh = self.snap._section('ships').get(i) if self._our_fleet_of_ship(i) else None
            return (render(sh.get('name')) or None) if isinstance(sh, dict) else None
        if t == 'fleet':
            f = self.snap._section('fleet').get(i) if i in self._ours() else None
            return (render(f.get('name')) or None) if isinstance(f, dict) else None
        if t == 'galactic_object':
            return self.snap._system_name(i) or None
        if t == _LEADER:
            return self.snap._leader_name(i) or None
        if t == _CONTACT:     # the name the First Contact panel lists it under ("Lambda Aliens"), not the country's
            fc = self._contact(i)
            return (render(fc.get('name')) or None) if fc else None
        if t == _PLANET:      # only reached through a capital we may name or the target of a situation the window names
            pl = (self.snap._section('planets').get('planet') or {}).get(i)
            return (render(pl.get('name')) or None) if isinstance(pl, dict) else None
        return None

    def value(self, path: str) -> str | None:
        """The text of one command ('Root.GetName'), or None = leave it as written."""
        parts = path.split('.')
        func, where = parts[-1].lower(), '.'.join(parts[:-1])
        obj = self._resolve([x.lower() for x in parts[:-1]])
        if obj is None:
            return None
        t, i = obj
        out = None
        if func == 'getname':
            out = self._name(obj)
        elif func == 'getstarname' and t in ('planet', 'colony', _PLANET):
            op = self._our_planet(obj) if t != _PLANET else (i, self.snap._section('planets').get('planet', {}).get(i))
            origin = (op[1].get('coordinate') or {}).get('origin') if op and isinstance(op[1], dict) else None
            out = (self.snap._system_name(origin) or None) if origin is not None else None
        elif t == _LEADER:
            cap = func.endswith('cap') and func[:-3] in _PRONOUNS
            words = _PRONOUNS.get(func[:-3] if cap else func)
            ld = self.snap._section('leaders').get(i)
            gender = ld.get('gender') if isinstance(ld, dict) else None
            if words and config.LANGUAGE == 'english' and gender in ('male', 'female'):
                out = words[gender == 'female']
                out = out.capitalize() if cap else out
        elif t == 'country' and self._met(i):
            c = self.snap.countries().get(i)
            if func == 'getadj':
                out = (render(c.get('adjective')) or None) if isinstance(c, dict) and c.get('adjective') else None
            elif func == 'getrulername':
                r = self._link(obj, 'ruler')
                out = self._name(r) if r else None
            elif i == self.me:
                out = scripted_text(func, self.facts)
        if out is None and obj != ('country', self.me):
            name = self._name(obj)
            if name:
                self.notes[where] = f'{_KIND_OF[t]} {name}'
        return out

    def text(self, t):
        """`t` with every command we can resolve replaced; the rest, and anything that fails, stays as written."""
        if not isinstance(t, str) or '[' not in t:
            return t

        def sub(m):
            try:
                v = self.value(m.group(1))
            except Exception:  # noqa: BLE001
                v = None
            return v if isinstance(v, str) and v else m.group(0)
        return _TOKEN.sub(sub, t)


def asks_stockpile(key) -> bool:
    """Does this event ask for what is in our stockpile (an option priced in resources)?"""
    try:
        return 'resource_stockpile_compare' in str(get(key))
    except Exception:  # noqa: BLE001
        return False


def our_facts(snap, stockpile: bool = False) -> dict | None:
    """country_facts() of the player's country in this snapshot; None when it cannot be read. stockpile=True adds what we
    have in stock: only for a snapshot taken just now, an old one would decide a price wrongly."""
    try:
        c = snap.countries().get(str(snap.player_country_id()))
        facts = country_facts(c, snap._section('species_db'))
    except Exception:  # noqa: BLE001
        return None
    if stockpile and facts is not None:
        from .gamestate import _resources
        res = ((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources')
        if isinstance(res, dict):
            facts = {**facts, 'stockpile': _resources(res)}
    return facts


def text_scope(snap, player_event_id, d: dict | None, facts: dict | None) -> TextScope | None:
    """The resolver for one open popup (`d` = get(event id)), or None: no snapshot, or the snapshot does not hold this
    popup of ours - the text then stays as written."""
    if snap is None or not d:
        return None
    try:
        scope = popup_scope(snap, player_event_id, d.get('event'))
        return None if scope is None else TextScope(snap, scope, facts, d.get('type'), d.get('location'))
    except Exception:  # noqa: BLE001
        return None


def _option_tooltips(option: dict, name_key: str | None) -> list[str]:
    """Tooltip texts of an option, in file order: the `<option name>.tooltip` localisation key when the game files have
    one (no script names that key: situation.5.A.tooltip carries the approach's monthly cost), then every
    `custom_tooltip` outside hidden_effect and outside the option's own trigger / allow (those hold fail texts).
    One inside if / else / random_list is prefixed '(conditional)': the window shows it only when the branch applies.
    Explicit stack, no recursion."""
    out: list[str] = []
    if name_key and f'{name_key}.tooltip' in table():
        out.append(_loc(f'{name_key}.tooltip'))
    stack = [(None, option, False)]
    while stack:
        key, node, cond = stack.pop()
        if key == 'custom_tooltip':
            k = node if isinstance(node, str) else (node.get('text') if isinstance(node, dict) else None)
            if isinstance(k, str) and k:
                text = ('(conditional) ' if cond else '') + (_loc(k) or k)
                if text not in out:
                    out.append(text)
            continue
        if isinstance(node, list):
            stack.extend((key, x, cond) for x in reversed(node))
        elif isinstance(node, dict):
            stack.extend((k, v, cond or k in _BRANCHES) for k, v in reversed(list(node.items())) if k not in _NOT_SHOWN)
    return out


def _script(d: dict, drop_top: frozenset = frozenset(), limit: int = 500, keep_tooltips: bool = False) -> str:
    """A parsed block back as one line of script, without hidden_effect and custom_tooltip at any depth (explicit stack);
    keep_tooltips=True keeps the custom_tooltip content."""
    skipped = ('hidden_effect',) if keep_tooltips else ('hidden_effect', 'custom_tooltip')
    out: list[str] = []
    stack: list = [(k, v) for k, v in reversed(list(d.items())) if k not in drop_top and k != '_values']
    while stack:
        it = stack.pop()
        if isinstance(it, str):
            out.append(it)
            continue
        k, v = it
        if k in skipped:
            continue
        if isinstance(v, Repeated):
            stack.extend((k, x) for x in reversed(v))
            continue
        op = '='
        if isinstance(v, dict) and '_op' in v:
            op, v = v['_op'], v.get('_value')
        head = f'{k} {op} ' if k is not None else ''
        if isinstance(v, dict) and '_tag' in v:
            head, v = f"{head}{v['_tag']} ", v.get('_value')
        if isinstance(v, dict):
            out.append(head + '{')
            stack.append('}')
            stack.extend((None, x) for x in reversed(v.get('_values') or []))
            stack.extend((kk, vv) for kk, vv in reversed(list(v.items())) if kk != '_values')
        elif isinstance(v, list):
            out.append(head + '{')
            stack.append('}')
            stack.extend((None, x) for x in reversed(v))
        else:
            out.append(head + (f'"{v}"' if ' ' in str(v) else str(v)))
    s = ' '.join(out)
    return s if len(s) <= limit else s[:limit] + ' ...'


def option_state(d: dict | None, index: int, facts) -> dict:
    """What the script says about option `index` for our country: {'shown': bool | None, 'enabled': bool | None}
    (None = undecided). `shown` from its `trigger`, `enabled` from its `allow`. An event with an exclusive_trigger
    decides nothing: how it hides the other options was not checked against the game."""
    try:
        o = d['options'][index]
    except (TypeError, KeyError, IndexError):
        return {'shown': None, 'enabled': None}
    root_is_country, root_type = d.get('type') == 'country_event', d.get('type')

    def decide(block):
        if block is None:
            return True
        return trigger_holds(block, facts, root_is_country, root_type) if isinstance(facts, dict) else None

    # 2026-12-18: an option with an exclusive_trigger is shown when that holds (and its own trigger); a plain option is
    # decided only while no exclusive option holds or is undecided (how a holding one hides the others was not checked
    # against the game). TODO(RE): that rule.
    excl = [decide(x.get('_exclusive_trigger')) for x in d['options'] if x.get('_exclusive')]
    if o.get('_exclusive'):
        e = decide(o['_exclusive_trigger']) if '_exclusive_trigger' in o else None
        t = decide(o.get('_trigger'))
        shown = False if e is False or t is False else None if e is None or t is None else True
    elif any(e is not False for e in excl):
        shown = None
    else:
        shown = decide(o.get('_trigger'))
    return {'shown': shown, 'enabled': decide(o.get('_allow'))}


def unresolved_commands(*texts) -> list[str]:
    """The bracket commands still written out in these texts (strings, or lists of strings), each once, sorted."""
    found: set[str] = set()
    stack = list(texts)
    while stack:
        x = stack.pop()
        if isinstance(x, str):
            found.update('[' + m + ']' for m in _TOKEN.findall(x))
        elif isinstance(x, (list, tuple)):
            stack.extend(x)
    return sorted(found)


def option_extras(o: dict) -> dict:
    """The player-visible extras of a get() option row for a popup listing: {'tooltip': [...], 'effects_shown': '...'}
    (each only when there is something)."""
    return {k: o[k] for k in ('tooltip', 'effects_shown') if o.get(k)}


@lru_cache(maxsize=512)
def get(event_id: str) -> dict | None:
    hit = _index().get(event_id)
    if not hit:
        return None
    path, pos = hit
    blk = _extract_block(path.read_bytes(), pos)
    if not blk:
        return None
    etype, body = blk
    try:
        d = parse_script(body)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    opts = d.get('option')
    opts = opts if isinstance(opts, list) else ([opts] if opts else [])
    options = []
    for o in opts:
        if not isinstance(o, dict):
            continue
        # one name -> key / text; several `name = { trigger text }` (first_contact.15: xenophile / xenophobe / neither,
        # minister 2227: key and text came back None with nothing else) -> both None + name_variants, the window shows
        # the one whose trigger holds (pick_option_name)
        names = _descriptions(o.get('name'), keys=True)
        key = names[0]['key'] if len(names) == 1 else None
        options.append({'key': key, 'text': _loc(key),
                        'conditional': any(k in o for k in ('trigger', 'allow', 'exclusive_trigger')),
                        'danger': _option_dangers(o),
                        'tooltip': _option_tooltips(o, key),
                        # what the window's effect summary is generated from: the option's effects outside hidden_effect
                        # (branches are all listed; the window shows the one that applies)
                        'effects_shown': _script(o, _NOT_EFFECTS)})
        for part in ('trigger', 'allow'):
            if isinstance(o.get(part), dict):
                options[-1]['_' + part] = o[part]          # parsed, for option_state
                options[-1][part] = _script(o[part], keep_tooltips=True)
        if 'exclusive_trigger' in o:
            options[-1]['_exclusive'] = True
            if isinstance(o['exclusive_trigger'], dict):
                options[-1]['_exclusive_trigger'] = o['exclusive_trigger']
        if len(names) > 1:
            options[-1]['name_variants'] = [{k: v for k, v in x.items() if k != '_trigger'} for x in names]
            options[-1]['_name_triggers'] = [x.get('_trigger') for x in names]   # parsed, for pick_option_name
    title = d.get('title')
    title_key = title if isinstance(title, str) else None
    kind, why = _classify(options, d.get('hide_window') == 'yes')
    descs = _descriptions(d.get('desc'))
    out = {'event': event_id, 'type': etype, 'title_key': title_key, 'title': _loc(title_key),
           # one description -> desc; several (each with its own trigger) -> desc None + desc_variants, the window shows
           # the one whose trigger holds. [Root.GetName]-style commands are left as written: they need the scope of
           # the open popup (TextScope, applied by the popup listing).
           'desc': descs[0]['text'] if len(descs) == 1 else None,
           'kind': kind, 'kind_reason': why, 'options': options, 'file': path.name}
    if isinstance(d.get('location'), str):
        out['location'] = d['location']      # `location = FROM.capital_scope`: what the window points at (TextScope)
    if len(descs) > 1:
        out['desc_variants'] = [{k: v for k, v in x.items() if k != '_trigger'} for x in descs]
        out['_desc_triggers'] = [x.get('_trigger') for x in descs]   # parsed, for pick_desc; never shown
    return out
