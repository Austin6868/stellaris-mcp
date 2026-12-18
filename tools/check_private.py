"""Keep personal details out of a public repository.

The repository went public on 2026-12-18 after its history was scrubbed: tracked files had carried absolute paths
with the local account name, and the handoff file carried session ids and a city. This scanner is the one place
that knows what counts as personal; it runs wherever such text can enter:

    check_private.py tracked            every tracked file (unit test, CI)
    check_private.py staged             what `git commit` is about to record (pre-commit hook)
    check_private.py message <file>     a commit message (commit-msg hook)
    check_private.py push               commits about to be pushed, read from stdin (pre-push hook)
    check_private.py history [<rev>]    every blob and message reachable from <rev> (default HEAD)

Exit code 1 and one line per finding when something is found. Findings name the file and line, never the text.
Turn the hooks on once per clone with `git config core.hooksPath .githooks`.

Besides the patterns below, the scanner refuses the local account name and every term listed (one per line) in
`.git/info/private_terms.txt` (never tracked, never pushed): put a real name, city or mail address there.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# A user profile path with a real name in it. Placeholders (you, Public, Default, <name>, %VAR%, $VAR) pass.
PROFILE_PATH = re.compile(r'(?i)\b(?:Users|home)[\\/]+(?!you\b|Public\b|Default\b|runner\b|runneradmin\b)[A-Za-z0-9][A-Za-z0-9_.-]*')
# A desktop-app session id, or any bare UUID (Claude Code session ids are UUIDs).
SESSION_ID = re.compile(r'\blocal_[0-9a-f]{8}-[0-9a-f]{4}-|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b')
# A mail address other than the no-reply ones commits are signed with.
MAIL = re.compile(r'(?i)\b[a-z0-9_.+-]+@(?!users\.noreply\.github\.com\b|anthropic\.com\b|example\.)'
                  r'[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|edu|gov|ca|cn|io|dev|me|co|uk|de|fr|jp)\b')
# Secrets that tools print and people paste.
SECRET = re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}'
                    r'|AKIA[0-9A-Z]{16})\b|-----BEGIN [A-Z ]*PRIVATE KEY-----')
PATTERNS = (('user profile path', PROFILE_PATH), ('session id', SESSION_ID), ('mail address', MAIL),
            ('secret', SECRET))


def local_terms() -> list[str]:
    """Machine-specific words that must not appear: the account name and the user's own list. Never in the repo."""
    terms = []
    if sys.platform == 'win32':
        terms += [Path.home().name, os.environ.get('USERNAME', '')]
    try:
        common = Path(_git('rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip())
        terms += (common / 'info' / 'private_terms.txt').read_text(encoding='utf-8').splitlines()
    except (OSError, subprocess.CalledProcessError):
        pass
    generic = {'runner', 'runneradmin', 'administrator', 'default', 'public'}
    return sorted({t.strip().lower() for t in terms if len(t.strip()) >= 5} - generic)


def scan_text(text: str, terms: list[str] | None = None) -> list[tuple[str, int]]:
    """(label, line number) for every kind of personal detail in the text, first occurrence of each kind."""
    found = []
    for label, rx in PATTERNS:
        m = rx.search(text)
        if m:
            found.append((label, text.count('\n', 0, m.start()) + 1))
    low = text.lower()
    for term in (local_terms() if terms is None else terms):
        at = low.find(term)
        if at >= 0:
            found.append(('local private term', text.count('\n', 0, at) + 1))
            break
    return found


def scan_bytes(data: bytes, terms: list[str] | None = None) -> list[tuple[str, int]]:
    if b'\0' in data:
        return []      # binary: nothing in the repository's own text lives there
    return scan_text(data.decode('utf-8', 'replace'), terms)


def _git(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(['git', *args], cwd=ROOT, input=stdin, capture_output=True, check=True,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def scan_tracked() -> list[str]:
    terms, bad = local_terms(), []
    for name in _git('ls-files', '-z').decode('utf-8').split('\0'):
        p = ROOT / name
        if name and p.is_file():
            bad += [f'{name}:{line}: {label}' for label, line in scan_bytes(p.read_bytes(), terms)]
    return bad


def scan_staged() -> list[str]:
    terms, bad = local_terms(), []
    names = _git('diff', '--cached', '--name-only', '-z', '--diff-filter=ACMR').decode('utf-8').split('\0')
    for name in filter(None, names):
        blob = _git('show', f':{name}')
        bad += [f'{name}:{line}: {label} (staged)' for label, line in scan_bytes(blob, terms)]
    return bad


def scan_message(path: str) -> list[str]:
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    text = '\n'.join(line for line in text.splitlines() if not line.startswith('#'))
    return [f'commit message:{line}: {label}' for label, line in scan_text(text)]


def scan_commits(revs: list[str]) -> list[str]:
    """Messages and identities of the given commits (rev-list arguments) and every blob they can reach that the
    excluded commits cannot. Two git calls for the lists and one `cat-file --batch` for all the content."""
    terms, bad = local_terms(), []
    log = _git('log', '--format=%H%x01%an <%ae>%n%cn <%ce>%n%B%x00', *revs).decode('utf-8', 'replace')
    for rec in log.split('\0'):
        sha, sep, msg = rec.strip().partition('\x01')
        if sep:
            bad += [f'{sha[:9]} message:{line}: {label}' for label, line in scan_text(msg, terms)]
    names: dict[str, str] = {}
    for row in _git('rev-list', '--objects', *revs).decode('utf-8', 'replace').splitlines():
        sha, _, name = row.partition(' ')
        if name:
            names.setdefault(sha, name)
    if not names:
        return bad
    out, pos = _git('cat-file', '--batch', stdin=('\n'.join(names) + '\n').encode()), 0
    while pos < len(out):
        end = out.index(b'\n', pos)
        head = out[pos:end].split()
        if len(head) != 3:                              # "<sha> missing": nothing to read
            pos = end + 1
            continue
        size = int(head[2])
        data, pos = out[end + 1:end + 1 + size], end + 2 + size
        if head[1] == b'blob':
            sha = head[0].decode()
            bad += [f'{names[sha]}:{line}: {label} (blob {sha[:9]})' for label, line in scan_bytes(data, terms)]
    return bad


def scan_push(stdin_text: str) -> list[str]:
    """pre-push stdin: `<local ref> <local sha> <remote ref> <remote sha>` per ref."""
    bad = []
    for row in stdin_text.splitlines():
        parts = row.split()
        if len(parts) != 4 or set(parts[1]) == {'0'}:
            continue                                   # deleting a ref pushes no content
        local, remote = parts[1], parts[3]
        revs = [local, '--not', '--remotes'] if set(remote) == {'0'} else [f'{remote}..{local}']
        bad += scan_commits(revs)
    return bad


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else 'tracked'
    if mode == 'tracked':
        bad = scan_tracked()
    elif mode == 'staged':
        bad = scan_staged()
    elif mode == 'message':
        bad = scan_message(argv[2])
    elif mode == 'push':
        bad = scan_push(sys.stdin.read())
    elif mode == 'history':
        bad = scan_commits([argv[2] if len(argv) > 2 else 'HEAD'])
    else:
        print(__doc__)
        return 2
    for row in bad:
        print(row)
    if bad:
        print(f'check_private: {len(bad)} finding(s). Use %USERPROFILE% / $USERPROFILE for paths; keep session ids, '
              'names, places and addresses out of tracked files and commit messages.', file=sys.stderr)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
