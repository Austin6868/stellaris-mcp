"""Archaeological sites: which ones we know, and sending a science ship to dig.

Only sites whose visible_to names our country are ever mentioned (fog of war): the save lists every site of the galaxy."""
from __future__ import annotations

from . import config
from .actions_anomalies import _ask_ships, _science_ships
from .actions_core import _as_list_any, _planet_label, _system_owners, action

_STAGES: dict = {}
_NOBODY = 4294967295
_ORDER = 'excavate_archaeological_site'   # part of the order's name in the program's strings; not seen in a save yet


def _site_stages() -> dict:
    """common/archaeological_site_types: {site type: number of stages}."""
    if not _STAGES:
        from .clausewitz import parse_script
        for f in sorted((config.GAME_DIR / 'common' / 'archaeological_site_types').glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            for key, v in (d.items() if isinstance(d, dict) else ()):
                n = v.get('stages') if isinstance(v, dict) else None
                if str(n).isdigit():
                    _STAGES[key] = int(n)
    return _STAGES


def _dig_int(v) -> int | None:
    return int(v) if str(v).lstrip('-').isdigit() else None


def _known_sites(s) -> tuple[list[dict], int]:
    """(the open sites our country knows, ours first, then the easier ones; how many known ones are finished)."""
    me = str(s.player_country_id())
    sites = (s._section('archaeological_sites') or {}).get('sites') or {}
    known = {k: v for k, v in sites.items() if isinstance(v, dict) and me in {str(x) for x in _as_list_any(v.get('visible_to'))}}
    if not known:
        return [], 0
    from .localisation import render
    planets, owners, stages = (s._section('planets') or {}).get('planet') or {}, _system_owners(s), _site_stages()
    mine = {str(f['fleet_id']) for f in s.fleets_of(me)}
    out, finished = [], 0
    for k, v in known.items():
        kind, n, index = v.get('type'), stages.get(v.get('type')), _dig_int(v.get('index')) or 0
        if n is not None and index >= n:
            finished += 1
            continue
        row = {'site_id': int(k), 'type': kind, 'name': render({'key': kind}) or kind, 'ours': False, 'stage': index + 1, 'stages': n,
               'clues': _dig_int(v.get('clues')), 'difficulty': _dig_int(v.get('difficulty'))}
        loc = v.get('location') if isinstance(v.get('location'), dict) else {}
        p = planets.get(str(loc.get('id'))) if str(loc.get('type')) == '2' else None
        if isinstance(p, dict):
            sid = str((p.get('coordinate') or {}).get('origin'))
            row.update(planet_id=int(loc['id']), planet=_planet_label(p), system_id=sid, system=s._system_name(sid), ours=owners.get(sid) == me)
        digger = v.get('excavator_fleet')
        if digger is not None and _dig_int(digger) != _NOBODY:
            row['dug_by'] = int(digger) if str(digger) in mine else 'another empire'
            row['days_to_roll'] = _dig_int(v.get('days_left'))
        out.append(row)
    out.sort(key=lambda r: (not r['ours'], r['difficulty'] or 0, r['site_id']))
    return out, finished


def digs_waiting(s) -> list[dict]:
    """For idle_report: sites in our systems nobody digs, while we have a scientist on a ship and no ship of ours digs or is on
    its way to a site. [] = nothing to say."""
    rows, _ = _known_sites(s)
    if not any(r['ours'] for r in rows) or any(isinstance(r.get('dug_by'), int) for r in rows):
        return []
    ships = _science_ships(s)
    if not any(x['scientist_level'] is not None for x in ships):
        return []
    fleets = s._section('fleet') or {}
    if any(_ORDER in repr({k: (fleets.get(str(x['fleet_id'])) or {}).get(k) for k in ('current_order', 'order')}) for x in ships):
        return []
    return [r for r in rows if r['ours'] and 'dug_by' not in r]


@action('list_dig_sites', 'Archaeological sites we know of and have not finished (read-only): planet, system, stage, difficulty, who digs; '
        'the game checks each science ship by dry run and its refusal is shown',
        params={'max_age_s': 'oldest acceptable snapshot in seconds, default 120'})
def _list_dig_sites(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    rows, finished = _known_sites(s)
    ships = _science_ships(s)
    nowhere = _ask_ships(ctx.pipe(), rows, ships, 'fleet_excavate_site', 'site_id', 'game rejected the dig order: ',
                         lambda x, _r: {'scientist_level': x['scientist_level']})
    out = {'snapshot_date': s.date, 'sites': rows, 'finished': finished,
           'science_ships': [{k: x[k] for k in ('fleet_id', 'name', 'now_at', 'scientist_level')} for x in ships],
           'note': 'order: run_action excavate_site {fleet_id, site_id, append}. The ship stays at the site for years: a roll every 90 '
                   'days, easier with a higher scientist level and more clues, harder with the difficulty. Each stage ends in an event.'}
    if nowhere:
        out['refused_everywhere'] = nowhere
    return out


@action('excavate_site', '【会改动游戏】Send a science ship to dig at an archaeological site, like "Excavate" in the site window (checked by the '
        'game, with its reason). Without append it replaces the ship\'s current orders, automation included',
        params={'fleet_id': 'our science ship fleet ID', 'site_id': 'site ID from list_dig_sites (not the planet ID)',
                'append': 'true = queue it behind the current orders (Shift), default false', 'dry_run': 'only check, default false'})
def _excavate_site(ctx, fleet_id, site_id, append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    row = next((r for r in _known_sites(s)[0] if r['site_id'] == int(site_id)), None)
    if row is None:
        return {'ok': False, 'dry_run': bool(dry_run), 'refused_by_tool': True,
                'output': f'no open dig site {site_id} that we know of (snapshot {s.date}); see list_dig_sites'}
    r = ctx.pipe().request('fleet_excavate_site', fleet_id=int(fleet_id), site_id=int(site_id), append=bool(append), dry_run=bool(dry_run))
    lvl = next((x['scientist_level'] for x in _science_ships(s) if str(x['fleet_id']) == str(fleet_id)), None)
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output') or r.get('error'), 'dry_run': bool(dry_run), 'append': bool(append),
            **{k: row[k] for k in ('name', 'planet', 'system', 'stage', 'stages', 'difficulty') if k in row}, 'scientist_level': lvl}
