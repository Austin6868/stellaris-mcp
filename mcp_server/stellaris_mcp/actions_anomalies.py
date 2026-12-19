"""Anomalies: which ones we know, how long our scientists need, and sending a science ship to one.

Only anomalies in our own country's events.anomalies list are ever named (fog of war): planet.anomaly in the save is filled
for planets nobody has surveyed as well."""
from __future__ import annotations

import re

from . import config
from .actions_core import _as_list_any, _planet_label, _system_owners, action

_LEVELS: dict = {}
_DAYS: list = []
_NAG_DAYS = 365   # idle_report speaks up only for an anomaly a present scientist finishes within this many base days
_BASE_NOTE = ('base_days = the game\'s table for scientist level against anomaly level (defines '
              'SCIENCE_SHIP_ANOMALY_RESEARCH_DAYS), without the flight and without traits / modifiers, which change it')


def _anomaly_levels() -> dict:
    """common/anomalies: {category: level 1-10}. A level may be a variable of the same file (@precursor_hard)."""
    if _LEVELS:
        return _LEVELS
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'anomalies').glob('*.txt')):
        raw = f.read_bytes()
        local = dict(re.findall(r'^\s*(@\w+)\s*=\s*(\d+)', raw.decode('utf-8-sig', errors='ignore'), re.M))
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        for key, v in (d.items() if isinstance(d, dict) else ()):
            lv = v.get('level') if isinstance(v, dict) else None
            lv = local.get(lv, lv) if isinstance(lv, str) else lv
            if str(lv).isdigit():
                _LEVELS[key] = int(lv)
    return _LEVELS


def _research_days() -> list | None:
    """The day table of the defines, from "scientist 9 levels above" to "9 levels below"; None when it cannot be read."""
    if not _DAYS:
        try:
            txt = (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            return None
        m = re.search(r'SCIENCE_SHIP_ANOMALY_RESEARCH_DAYS\s*=\s*\{(.*?)\}', re.sub(r'#[^\n]*', '', txt), re.S)
        _DAYS.extend(int(x) for x in (m.group(1).split() if m else []))
    return _DAYS or None


def _base_days(scientist_level, anomaly_level) -> int | None:
    days = _research_days()
    if not days or scientist_level is None or anomaly_level is None:
        return None
    mid = len(days) // 2
    return days[min(len(days) - 1, max(0, mid - (int(scientist_level) - int(anomaly_level))))]


def _science_ships(s) -> list[dict]:
    """Our science ships with their scientist's level (None = no scientist) and whether they already see to anomalies."""
    on_ship = {}
    for lid, l in (s._section('leaders') or {}).items():
        loc = l.get('location') if isinstance(l, dict) else None
        if isinstance(loc, dict) and loc.get('type') == 'ship' and l.get('class') == 'scientist':
            on_ship[str(loc.get('id'))] = (lid, int(l.get('level') or 0) + int(l.get('bonus_skill_level') or 0))
    out = []
    for f in s.fleets_of(str(s.player_country_id())):
        if f.get('class') != 'shipclass_science_ship':
            continue
        raw = (s._section('fleet') or {}).get(str(f['fleet_id'])) or {}
        order = raw.get('current_order') if isinstance(raw.get('current_order'), dict) else {}
        auto = order.get('automate_fleet_order')
        lead = next((on_ship[str(x)] for x in _as_list_any(raw.get('ships')) if str(x) in on_ship), None)
        out.append({'fleet_id': f['fleet_id'], 'name': f.get('name'), 'now_at': f.get('system'),
                    'scientist_level': lead[1] if lead else None,
                    # settings_* is what the ship does now; last_automation_settings is only the last choice made in the UI
                    'automation_takes_anomalies': isinstance(auto, dict) and auto.get('settings_anomalies') == 'yes',
                    'researching_anomaly': 'research_anomaly_order' in order})
    return out


def _known_anomalies(s) -> list[dict]:
    """The anomalies our country knows and nobody has finished: ours first, then those on station sites, then by level."""
    me = str(s.player_country_id())
    known = _as_list_any(((s.country(None)[1].get('events') or {}).get('anomalies')))
    planets = (s._section('planets') or {}).get('planet') or {}
    if not known:
        return []
    owners, levels = _system_owners(s), _anomaly_levels()
    from .actions_expansion import _planet_deposits, _station_kind
    from .localisation import render
    out = []
    for pid in known:
        p = planets.get(str(pid))
        if not isinstance(p, dict) or not p.get('anomaly'):
            continue
        sid = str((p.get('coordinate') or {}).get('origin'))
        row = {'planet_id': int(pid), 'planet': _planet_label(p), 'system_id': sid, 'system': s._system_name(sid),
               'ours': owners.get(sid) == me, 'category': p['anomaly'], 'name': render({'key': p['anomaly']}) or p['anomaly'],
               'level': levels.get(p['anomaly'])}
        types = _planet_deposits(s, p) if p.get('colony') is None and p.get('shipclass_orbital_station') is None else []
        if types:
            row['blocks_station'] = 'research' if _station_kind(types) == 6 else 'mining'
        out.append(row)
    out.sort(key=lambda r: (not r['ours'], 'blocks_station' not in r, r['level'] is None, r['level'] or 0, r['planet_id']))
    return out


def anomalies_waiting(s) -> dict | None:
    """For idle_report: anomalies in our systems that a present scientist finishes within a year, while no science ship has
    the anomalies option on or is researching one. None = nothing to say."""
    rows = [r for r in _known_anomalies(s) if r['ours']]
    if not rows:
        return None
    ships = _science_ships(s)
    if any(x['automation_takes_anomalies'] or x['researching_anomaly'] for x in ships):
        return None
    best = max((x['scientist_level'] for x in ships if x['scientist_level'] is not None), default=None)
    soon = []
    for r in rows:
        d = _base_days(best, r['level'])
        if d is not None and d <= _NAG_DAYS:
            soon.append({**r, 'base_days': d})
    if not soon:
        return None
    return {'count': len(soon), 'blocking_stations': sum(1 for r in soon if r.get('blocks_station')), 'planets': soon}


def _ask_ships(pipe, rows, ships, op: str, target: str, prefix: str, extra) -> dict:
    """Ask the game by dry run which ship may take which target. Fills row['ships'] ({fleet_id, **extra(ship, row)}) and
    row['refused'] ({reason: fleet IDs}); returns {fleet_id: reason} for ships refused for the same reason on every row
    (no route out, say), which is then said once and not on each row. When the bridge could not ask, ships is None and not_asked says why."""
    for r in rows:
        can, no = [], {}
        for x in ships:
            g = pipe.request(op, fleet_id=int(x['fleet_id']), append=False, dry_run=True, **{target: r[target]})
            if g.get('ok') is False:   # the bridge's own error, not an answer of the game
                for row in rows:
                    row.pop('refused', None)
                    row.update(ships=None, not_asked=str(g.get('error') or g.get('output') or 'no answer'))
                return {}
            if g.get('game_ok'):
                can.append({'fleet_id': x['fleet_id'], **extra(x, r)})
            else:
                why = str(g.get('output') or g.get('error') or '').replace(prefix, '')
                why = why.split(' The current Scientist finds')[0]   # the game appends its difficulty line; base_days says it
                no.setdefault(why, []).append(x['fleet_id'])
        r['ships'] = can
        if no:
            r['refused'] = no
    nowhere = {}
    for x in ships if len(rows) > 1 else ():
        whys = {next((w for w, f in r.get('refused', {}).items() if x['fleet_id'] in f), None) for r in rows}
        if len(whys) == 1 and None not in whys:
            nowhere[x['fleet_id']] = whys.pop()
    for r in rows if nowhere else ():
        left = {w: [f for f in fs if f not in nowhere] for w, fs in r.pop('refused', {}).items()}
        if any(left.values()):
            r['refused'] = {w: fs for w, fs in left.items() if fs}
    return nowhere


@action('list_anomalies', 'Anomalies we know of (read-only): planet, system, level, whether it blocks a mining / research station, and per '
        'science ship the base research days; the game checks each ship by dry run and its refusal is shown',
        params={'ours_only': 'only systems we own (default true); false = every anomaly we know',
                'max_age_s': 'oldest acceptable snapshot in seconds, default 120'})
def _list_anomalies(ctx, ours_only: bool = True, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    rows = _known_anomalies(s)
    elsewhere = sum(1 for r in rows if not r['ours'])
    if ours_only:
        rows = [r for r in rows if r['ours']]
    ships = _science_ships(s)
    nowhere = _ask_ships(ctx.pipe(), rows, ships, 'fleet_research_anomaly', 'planet_id', 'game rejected the anomaly order: ',
                         lambda x, r: {'base_days': _base_days(x['scientist_level'], r['level'])})
    out = {'snapshot_date': s.date, 'anomalies': rows, 'science_ships': ships,
           'blocking_stations': sum(1 for r in rows if r.get('blocks_station')),
           'note': 'order: run_action research_anomaly {fleet_id, planet_id, append}. Or let the ship find them itself: automate_fleet '
                   'with the option anomalies. blocks_station = the planet has a deposit and no station; the game refuses a '
                   'station there while the anomaly is unresearched (another reason may apply as well). ' + _BASE_NOTE}
    if nowhere:
        out['refused_everywhere'] = nowhere
    if ours_only:
        out['elsewhere'] = elsewhere
    return out


@action('research_anomaly', '【会改动游戏】Send a science ship to research an anomaly, like right-click "Research Anomaly" (checked by the game, '
        'with its reason). Without append it replaces the ship\'s current orders, automation included',
        params={'fleet_id': 'our science ship fleet ID', 'planet_id': 'planet with the anomaly (list_anomalies)',
                'append': 'true = queue it behind the current orders (Shift), default false', 'dry_run': 'only check, default false'})
def _research_anomaly(ctx, fleet_id, planet_id, append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    row = next((r for r in _known_anomalies(s) if r['planet_id'] == int(planet_id)), None)
    if row is None:
        return {'ok': False, 'dry_run': bool(dry_run), 'refused_by_tool': True,
                'output': f'no open anomaly we know of on planet {planet_id} (snapshot {s.date}); see list_anomalies'}
    r = ctx.pipe().request('fleet_research_anomaly', fleet_id=int(fleet_id), planet_id=int(planet_id), append=bool(append),
                           dry_run=bool(dry_run))
    lvl = next((x['scientist_level'] for x in _science_ships(s) if str(x['fleet_id']) == str(fleet_id)), None)
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output') or r.get('error'), 'dry_run': bool(dry_run), 'append': bool(append),
            'planet': row['planet'], 'system': row['system'], 'level': row['level'], 'scientist_level': lvl,
            'base_days': _base_days(lvl, row['level']), 'note': _BASE_NOTE}
