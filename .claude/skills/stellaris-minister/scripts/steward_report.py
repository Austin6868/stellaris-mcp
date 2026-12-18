"""A sub-minister's hand-back to the top level. No MCP calls here, only a small JSON file.

  steward_report.py add order|escalation|note "<text>" [--result accepted|refused] [--date YYYY.MM.DD] [--who <name>]
  steward_report.py show [--peek] [--all]

The file steward_report.json sits in the skill dir; tick.py --brief shows summary_line() while something is unread.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 consoles crash on non-ASCII text
SKILL_DIR = Path(__file__).resolve().parents[1]
REPORT_FILE = SKILL_DIR / 'steward_report.json'
STATE_FILE = SKILL_DIR / 'tick_state.json'
CAP = 500
KINDS = ('order', 'escalation', 'note')


def load(path: Path | None = None) -> list:
    try:
        d = json.loads(Path(path or REPORT_FILE).read_text(encoding='utf-8'))
        return [e for e in d if isinstance(e, dict)] if isinstance(d, list) else []
    except Exception:  # noqa: BLE001 - missing or corrupt: start empty
        return []


def save(entries: list, path: Path | None = None) -> None:
    path = Path(path or REPORT_FILE)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(entries, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def newest_snapshot_date(state_path: Path | None = None) -> str:
    try:
        h = json.loads(Path(state_path or STATE_FILE).read_text(encoding='utf-8')).get('history') or []
        return max((x.get('date') or '' for x in h), default='')
    except Exception:  # noqa: BLE001
        return ''


def trim(entries: list, cap: int = CAP) -> list:
    """Keep at most `cap` entries; the oldest read ones go first, then the oldest unread."""
    over = len(entries) - cap
    if over <= 0:
        return entries
    drop = set()
    for e in entries:  # entries are in time order
        if over - len(drop) <= 0:
            break
        if e.get('read'):
            drop.add(id(e))
    for e in entries:
        if over - len(drop) <= 0:
            break
        drop.add(id(e))
    return [e for e in entries if id(e) not in drop]


def add_entry(entries: list, kind: str, text: str, result: str | None = None, date: str = '', who: str = 'steward', now: float | None = None) -> list:
    e = {'kind': kind, 'text': text, 'date': date or '', 'who': who, 'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now or time.time())),
         'read': False}
    if result:
        e['result'] = result
    return trim(entries + [e])


def summary_line(entries: list) -> str | None:
    un = [e for e in entries if not e.get('read')]
    if not un:
        return None
    dates = sorted(e['date'] for e in un if e.get('date'))
    orders = [e for e in un if e.get('kind') == 'order']
    refused = sum(1 for e in orders if e.get('result') == 'refused')
    esc = sum(1 for e in un if e.get('kind') == 'escalation')
    notes = sum(1 for e in un if e.get('kind') == 'note')
    parts = []
    if orders:
        parts.append(f"{len(orders)} order{'s' if len(orders) != 1 else ''}" + (f' ({refused} refused)' if refused else ''))
    if esc:
        parts.append(f"{esc} escalation{'s' if esc != 1 else ''}")
    if notes:
        parts.append(f"{notes} note{'s' if notes != 1 else ''}")
    span = f'{dates[0]}..{dates[-1]}, ' if dates else ''
    return f"STEWARD REPORT unread: {span}{', '.join(parts)} -> steward_report.py show"


def render_show(entries: list, include_read: bool = False) -> list[str]:
    pool = [e for e in entries if include_read or not e.get('read')]
    if include_read:
        pool = pool[-50:]
    groups = [('ESCALATIONS', [e for e in pool if e.get('kind') == 'escalation']),
              ('ORDERS refused', [e for e in pool if e.get('kind') == 'order' and e.get('result') == 'refused']),
              ('ORDERS accepted / other', [e for e in pool if e.get('kind') == 'order' and e.get('result') != 'refused']),
              ('NOTES', [e for e in pool if e.get('kind') == 'note'])]
    L = []
    for title, rows in groups:
        if not rows:
            continue
        L.append(f'{title} ({len(rows)})')
        for e in rows:
            L.append(f"  {e.get('date') or e.get('time', '')[:10]} [{e.get('who', '?')}]{' (read)' if e.get('read') else ''} {e.get('text')}")
    return L or ['nothing to show']


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('add')
    a.add_argument('kind', choices=KINDS)
    a.add_argument('text')
    a.add_argument('--result', choices=('accepted', 'refused'))
    a.add_argument('--date', default=None)
    a.add_argument('--who', default='steward')
    sh = sub.add_parser('show')
    sh.add_argument('--peek', action='store_true')
    sh.add_argument('--all', action='store_true')
    args = ap.parse_args(argv)
    entries = load()
    if args.cmd == 'add':
        entries = add_entry(entries, args.kind, args.text, args.result, args.date or newest_snapshot_date(), args.who)
        save(entries)
        print(f'recorded ({len([e for e in entries if not e.get("read")])} unread)')
        return 0
    for line in render_show(entries, args.all):
        print(line)
    if not args.peek:
        for e in entries:
            e['read'] = True
        save(entries)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
