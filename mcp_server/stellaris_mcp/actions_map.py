"""Local star map: an image (SVG rendered to PNG by headless Edge / Chrome) plus a text table, for the minister.

Emperor 2429.12: "你对星图是不是有时候看的不大直观？" - the minister pieced the map together from tables and got owners, routes
and survey state wrong. local_map draws systems within N jumps of a centre: hyperlanes, owner colours, starbase level, our
fleets, visible foreign warfleets, our claims, fallen-empire systems and the systems next to them, outpost candidates.

Fog: only systems on our map (Snapshot.known_system_ids) get an owner; others are drawn grey as "unknown". Foreign fleets
only in our vision (actions_combat._vision), same rule as war_watch.
"""
from __future__ import annotations

import hashlib
import html
import subprocess
from collections import deque
from pathlib import Path

from . import actions_combat
from .actions_core import _as_list_any, _f_float, action

MAP_DIR = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'maps'
_BROWSERS = [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
             r'C:\Program Files\Google\Chrome\Application\chrome.exe']
US_COLOUR = '#3b82f6'
FE_COLOUR = '#a855f7'
_LEVEL_SHORT = {'starbase_level_outpost': 'outpost', 'starbase_level_starport': 'port', 'starbase_level_starhold': 'hold',
                'starbase_level_starfortress': 'fort', 'starbase_level_citadel': 'citadel'}


def _colour(cid: str) -> str:
    h = hashlib.md5(str(cid).encode()).digest()
    return '#%02x%02x%02x' % (90 + h[0] % 150, 90 + h[1] % 150, 60 + h[2] % 120)


def hops_from(s, start: str, max_hops: int) -> dict:
    """{system_id: jumps} by hyperlane BFS from start (ignores borders; explicit queue, no recursion)."""
    G = s._section('galactic_object') or {}
    dist = {str(start): 0}
    q = deque([str(start)])
    while q:
        cur = q.popleft()
        if dist[cur] >= max_hops:
            continue
        for h in _as_list_any((G.get(cur) or {}).get('hyperlane')):
            t = str(h.get('to')) if isinstance(h, dict) else None
            if t and t not in dist:
                dist[t] = dist[cur] + 1
                q.append(t)
    return dist


def _fleet_sys_id(f: dict) -> str | None:
    o = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    return None if o in (None, '4294967295') else str(o)


def map_data(s, center: str, radius: int) -> dict:
    """Everything the picture and the table need."""
    from .localisation import render
    me = str(s.player_country_id())
    G = s._section('galactic_object') or {}
    known = s.known_system_ids()
    owners = s.system_owner_map()
    dist = hops_from(s, center, radius)
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    vis = actions_combat._vision(s)
    F = s._section('fleet') or {}
    names, ctype = {}, {}
    for cid, c in s.countries().items():
        if isinstance(c, dict):
            names[str(cid)] = render(c.get('name')) or str(cid)
            ctype[str(cid)] = c.get('type')
    targets = {str(t['system_id']) for t in s.outpost_targets(max(1, min(radius + 1, 5)))}
    ours_by_sys, foreign_by_sys = {}, {}
    for cid, c in s.countries().items():
        if not isinstance(c, dict):
            continue
        for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(x.get('fleet')) if isinstance(x, dict) else None
            f = F.get(fid) or {}
            sid = _fleet_sys_id(f)
            if sid not in dist or f.get('ship_class') in ('shipclass_starbase',) or 'station' in str(f.get('ship_class')):
                continue
            if str(cid) == me:
                ours_by_sys.setdefault(sid, []).append(f"{render(f.get('name')) or fid} ({fid}, {str(f.get('ship_class', '')).replace('shipclass_', '')})")
            elif sid in vis and f.get('ship_class') in (None, 'shipclass_military') and _f_float(f.get('military_power')) > 0:
                foreign_by_sys.setdefault(sid, []).append(f"{names.get(str(cid), cid)} power {_f_float(f.get('military_power')):.0f}")
    rows = []
    for sid, d in sorted(dist.items(), key=lambda x: (x[1], x[0])):
        g = G.get(sid) or {}
        kn = sid in known
        o = owners.get(sid) if kn else None
        lvl = None
        for sb in _as_list_any(g.get('starbases')):
            e = sm.get(str(sb)) or {}
            if e.get('level'):
                lvl = _LEVEL_SHORT.get(e['level'], str(e['level']).replace('starbase_level_', ''))
        claimed = any(isinstance(c, dict) and str(c.get('owner')) == me for c in _as_list_any(g.get('claims')))
        fe = s.fallen_empire_border(sid) if kn else []
        row = {'system_id': int(sid), 'name': s._system_name(sid), 'jumps': d, 'known': kn,
               'owner_id': o, 'owner': ('us' if o == me else names.get(o, f'country {o} (gone)')) if o else ('unclaimed' if kn else 'unknown'),
               'owner_type': ctype.get(o) if o else None, 'starbase': lvl,
               'colonies': len(_as_list_any(g.get('colonies'))), 'our_claim': claimed,
               'our_fleets': ours_by_sys.get(sid, []), 'foreign_warfleets': foreign_by_sys.get(sid, []),
               'outpost_candidate': sid in targets and kn and not o,
               'next_to_fallen_empire': [f"{x['name']} {x['fe_system']}" + (' (demands clear borders)' if x['demands_clear_borders'] else '')
                                         for x in fe] or None,
               'x': _f_float((g.get('coordinate') or {}).get('x')), 'y': _f_float((g.get('coordinate') or {}).get('y')),
               'lanes': [str(h.get('to')) for h in _as_list_any(g.get('hyperlane')) if isinstance(h, dict) and str(h.get('to')) in dist]}
        rows.append(row)
    return {'date': s.date, 'center': center, 'radius': radius, 'systems': rows}


def _svg(d: dict) -> tuple[str, int, int]:
    rows = d['systems']
    xs, ys = [r['x'] for r in rows], [r['y'] for r in rows]
    W, H, pad = 1400, 1000, 70
    span_x, span_y = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0
    k = min((W - 2 * pad) / span_x, (H - 2 * pad - 40) / span_y)

    def px(r):
        # galaxy x grows to the left on the in-game map, so mirror it
        return pad + (max(xs) - r['x']) * k, pad + 40 + (r['y'] - min(ys)) * k
    pos = {str(r['system_id']): px(r) for r in rows}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Segoe UI, Microsoft YaHei, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#0b1020"/>',
           f'<text x="16" y="26" fill="#e5e7eb" font-size="18">Local map around {html.escape(str(d["center_name"]))} ({d["radius"]} jumps), '
           f'{d["date"]}</text>',
           '<text x="16" y="48" fill="#94a3b8" font-size="13">blue = us, purple = fallen empire, grey = unclaimed, dark = unknown; '
           'yellow ring = starbase; ★ outpost candidate; ⚑ our claim; red ✕ next to a clear-borders fallen empire; '
           '▲n our fleets; ◆n visible foreign warfleets</text>']
    seen = set()
    for r in rows:
        a = str(r['system_id'])
        for b in r['lanes']:
            if (b, a) in seen:
                continue
            seen.add((a, b))
            (x1, y1), (x2, y2) = pos[a], pos[b]
            out.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}" stroke="#334155" stroke-width="2"/>')
    for r in rows:
        x, y = pos[str(r['system_id'])]
        if r['owner'] == 'us':
            col = US_COLOUR
        elif r['owner_type'] in ('fallen_empire', 'awakened_fallen_empire'):
            col = FE_COLOUR
        elif r['owner_id']:
            col = _colour(r['owner_id'])
        else:
            col = '#475569' if r['known'] else '#1f2937'
        rad = 12 if r['jumps'] else 16
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rad}" fill="{col}" stroke="#0b1020" stroke-width="2"/>')
        if r['starbase']:
            out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rad + 5}" fill="none" stroke="#facc15" stroke-width="2"/>')
        marks = ''
        if r['outpost_candidate']:
            marks += '★'
        if r['our_claim']:
            marks += '⚑'
        if r['our_fleets']:
            marks += f'▲{len(r["our_fleets"])}'
        if r['foreign_warfleets']:
            marks += f'◆{len(r["foreign_warfleets"])}'
        warn = r['next_to_fallen_empire'] and any('clear borders' in w for w in r['next_to_fallen_empire']) and r['owner'] != 'us' \
            and r['owner_type'] not in ('fallen_empire', 'awakened_fallen_empire')
        if warn:
            out.append(f'<text x="{x - 7:.0f}" y="{y + 6:.0f}" fill="#ef4444" font-size="18" font-weight="bold">✕</text>')
        label = f"{r['name']} ({r['system_id']})"
        sub = ' '.join(t for t in [r['owner'] if r['owner'] not in ('us',) else '', r['starbase'] or '', marks] if t)
        out.append(f'<text x="{x + rad + 4:.0f}" y="{y - 2:.0f}" fill="#f1f5f9" font-size="13">{html.escape(label)}</text>')
        if sub:
            out.append(f'<text x="{x + rad + 4:.0f}" y="{y + 13:.0f}" fill="#94a3b8" font-size="11">{html.escape(sub)}</text>')
    out.append('</svg>')
    return '\n'.join(out), W, H


def render_png(svg: str, stem: str, W: int, H: int) -> dict:
    """Write <stem>.svg and render <stem>.png with a headless browser (separate profile so a running browser is not reused)."""
    MAP_DIR.mkdir(parents=True, exist_ok=True)
    svg_p, png_p = MAP_DIR / f'{stem}.svg', MAP_DIR / f'{stem}.png'
    svg_p.write_text(svg, encoding='utf-8')
    exe = next((b for b in _BROWSERS if Path(b).exists()), None)
    if not exe:
        return {'svg': str(svg_p), 'png': None, 'note': 'no Edge / Chrome found to render the PNG; open the SVG'}
    prof = MAP_DIR / '.browser_profile'
    try:
        png_p.unlink(missing_ok=True)
        subprocess.run([exe, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run', f'--user-data-dir={prof}',
                        f'--screenshot={png_p}', f'--window-size={W},{H}', svg_p.resolve().as_uri()],
                       timeout=60, capture_output=True, check=False, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return {'svg': str(svg_p), 'png': None, 'note': f'render failed: {e}'}
    # the launcher can return before the browser process has written the screenshot
    import time
    for _ in range(60):
        if png_p.exists() and png_p.stat().st_size > 0:
            break
        time.sleep(0.25)
    return {'svg': str(svg_p), 'png': str(png_p) if png_p.exists() else None}


def text_lines(d: dict) -> list:
    out = []
    for r in d['systems']:
        bits = [f"{r['jumps']}j {r['name']}({r['system_id']})", r['owner']]
        if r['starbase']:
            bits.append(f"starbase {r['starbase']}")
        if r['colonies']:
            bits.append(f"{r['colonies']} colonies")
        if r['our_claim']:
            bits.append('our claim')
        if r['outpost_candidate']:
            bits.append('outpost candidate')
        if r['next_to_fallen_empire']:
            bits.append('next to FE: ' + ', '.join(r['next_to_fallen_empire']))
        if r['our_fleets']:
            bits.append('our fleets: ' + '; '.join(r['our_fleets']))
        if r['foreign_warfleets']:
            bits.append('foreign warfleets: ' + '; '.join(r['foreign_warfleets']))
        out.append(' | '.join(bits))
    return out


@action('local_map', '局部星图（只读）：以某个星系为中心、N 跳以内，画成图片（PNG，用 Read 直接看；同目录还有 SVG）+ 每个星系一行的文字版：'
        '主人（统一取值：按星系恒星基地；看不到的星系标 unknown）、跳数、星堡等级、殖民地数、我方宣称、可修前哨、挨着堕落帝国（会要求清边境的标出）、'
        '我方舰队、视野内他国军舰。图片存到 .claude/skills/stellaris-minister/maps/（只记在本地文件）',
        params={'center_system': '中心星系 ID 或名字', 'radius': '跳数，默认 3（最大 6）', 'image': '是否出图，默认 true',
                'max_age_s': '快照最大陈旧秒数，默认 120'})
def _local_map(ctx, center_system, radius: int = 3, image: bool = True, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    G = s._section('galactic_object') or {}
    c = str(center_system).strip()
    if not c.isdigit():
        hits = [sid for sid in G if (s._system_name(sid) or '').lower() == c.lower()]
        if len(hits) != 1:
            raise ValueError(f'星系名 "{center_system}" 匹配到 {len(hits)} 个，请用 ID')
        c = hits[0]
    if c not in G:
        raise ValueError(f'没有星系 {center_system}')
    d = map_data(s, c, max(1, min(int(radius), 6)))
    d['center_name'] = s._system_name(c)
    out = {'snapshot_date': s.date, 'center': {'system_id': int(c), 'name': d['center_name']}, 'radius': d['radius'],
           'lines': text_lines(d)}
    if image:
        svg, W, H = _svg(d)
        out.update(render_png(svg, f'local_map_{c}_{d["radius"]}', W, H))
    return out
