"""Kept for the old habit / docs that say "run tests/test_registry_unique_names.py after editing actions_registry.py".
The checks now live in tests/unit (static pitfalls incl. duplicate names); this runs all of them."""
import subprocess
import sys
from pathlib import Path

if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    rc = subprocess.call([sys.executable, '-m', 'pytest', '-q', str(root / 'tests' / 'unit')], cwd=root)
    print('OK: no duplicate top-level names' if rc == 0 else 'FAILED: see pytest output above')
    raise SystemExit(rc)
