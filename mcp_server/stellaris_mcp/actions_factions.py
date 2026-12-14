"""Our own political factions (the Factions tab): read-only.

Save: top-level `pop_factions = { <id> = { country type name support_percent support_power faction_approval members ... } }`.
Demands are script (common/pop_faction_types + common/inline_scripts/pop_faction_types/demands), not in the save."""
from __future__ import annotations

from functools import lru_cache

from .actions_core import _as_list_any, action

_MAX_INLINE_DEPTH = 4


def _fnum(x):
    try:
        return round(float(x), 4)
    except (TypeError, ValueError):
        return None


def _expand_demands(block) -> list:
    """All `demand = {...}` blocks of a script block, following `inline_script = {script=<demands/..> VAR=value}`
    (iteratively, bounded). $VAR$ placeholders are substituted textually before parsing, like the game's inline scripts."""
    from . import config
    from .clausewitz import parse_bytes
    out: list = []
    todo = [(block, 0)]
    while todo:
        blk, depth = todo.pop(0)
        if not isinstance(blk, dict) or depth > _MAX_INLINE_DEPTH:
            continue
        out += [d for d in _as_list_any(blk.get('demand')) if isinstance(d, dict)]
        for inl in _as_list_any(blk.get('inline_script')):
            script = inl.get('script') if isinstance(inl, dict) else None
            if not isinstance(script, str) or not script.startswith('pop_faction_types/demands/'):
                continue
            f = config.GAME_DIR / 'common' / 'inline_scripts' / f'{script}.txt'
            try:
                raw = f.read_text('utf-8-sig', errors='replace')
                for k, v in inl.items():
                    if k != 'script':
                        raw = raw.replace(f'${k}$', str(v))
                todo.append((parse_bytes(raw.encode('utf-8')), depth + 1))
            except Exception:  # noqa: BLE001
                continue
    return out


@lru_cache(maxsize=64)
def _type_demands(ftype: str) -> tuple:
    """Demands of a faction type as plain dicts (cached; the script files only change with a game patch)."""
    from . import config
    from .clausewitz import parse_bytes
    from .localisation import render
    root = config.GAME_DIR / 'common' / 'pop_faction_types'
    for f in sorted(root.glob('*.txt')):
        if f.name.startswith('99_'):
            continue
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        block = d.get(ftype) if isinstance(d, dict) else None
        if not isinstance(block, dict):
            continue
        rows = []
        for dm in _expand_demands(block):
            title = dm.get('title')
            row = {'title': title, 'title_text': render({'key': title}) if isinstance(title, str) else None,
                   'unfulfilled_title': dm.get('unfulfilled_title'),
                   'fulfilled_effect': _fnum(dm.get('fulfilled_effect')),
                   'unfulfilled_effect': _fnum(dm.get('unfulfilled_effect')),
                   'met': None}
            if dm.get('council_demand') == 'yes':
                row['council_demand'] = True
            rows.append(row)
        return tuple(rows)
    return ()


def _faction_row(fid: str, f: dict) -> dict:
    from .localisation import render
    try:
        name = render(f.get('name')) or None
    except Exception:  # noqa: BLE001
        name = None
    ftype = f.get('type')
    members = f.get('members')
    members = members if isinstance(members, (list, tuple)) else ([members] if members is not None else [])
    row = {'faction_id': int(fid) if str(fid).isdigit() else fid, 'type': ftype, 'name': name,
           'support_percent': _fnum(f.get('support_percent')), 'support_power': _fnum(f.get('support_power')),
           'approval': _fnum(f.get('faction_approval')), 'member_pop_groups': len(members),
           'last_month_pops': _fnum(f.get('last_month_pops')), 'pops_change': _fnum(f.get('pops_change')),
           'demands': [dict(d) for d in _type_demands(ftype)] if isinstance(ftype, str) else []}
    return row


@action('list_factions', 'Our own political factions (read-only): type, name, support, approval, members and the demands of each '
        'faction type with their approval effects. Demand status (met) is not evaluated: it is null.',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _list_factions(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    pid = str(s.player_country_id())
    rows = [_faction_row(fid, f) for fid, f in s._section('pop_factions').items()
            if isinstance(f, dict) and str(f.get('country')) == pid]
    return {'snapshot_date': s.date, 'factions': rows,
            'note': 'demands: every demand the faction type can have (some only apply when their potential holds); '
                    'met is null because the game evaluates the trigger, not this tool. fulfilled_effect / unfulfilled_effect '
                    'are the approval changes from the script. Unity yield and faction leader are not in the save.'}
