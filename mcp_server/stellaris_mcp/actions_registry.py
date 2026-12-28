"""Hot-reloadable action registry (exposed through the fixed MCP tools list_actions / run_action).

Why a registry: the desktop app ignores tools/list_changed (verified 2026-11-29), so new capabilities are registered here
instead of as new MCP tools, and server.py hot-reloads them by file mtime.

Layout (split 2026-12-02 from one 7600-line file):
- actions_core.py: Action / REGISTRY / @action decorator, argument check, before/after save comparison, shared helpers.
- actions_<domain>.py: the actions of one domain (fleets, planets, war, ...). A domain module uses another domain's helper
  as actions_<other>.<name> (module imported as a whole, so import cycles between domains are harmless).
- this module: imports (or, on reload, re-imports) every part in order and re-exports their names, so callers can keep
  using actions_registry.<name> (server.py, watchlist.py, the minister's war_loop / war_watch scripts, tests).

Writing an action:
    @action('name', 'one-line description (for the minister)', params={'param': 'description'})
    def _impl(ctx, **params) -> dict: ...
ctx: ctx.snapshot(max_age_s=None), ctx.pipe(), ctx.console, ctx.config.
"""
from __future__ import annotations

import importlib
import sys

PARTS = ['actions_core', 'actions_general', 'actions_events', 'actions_government', 'actions_planets', 'actions_market',
         'actions_expansion', 'actions_anomalies', 'actions_digs', 'actions_fleets', 'actions_leaders', 'actions_factions', 'actions_diplomacy', 'actions_war', 'actions_federation', 'actions_lifecycle',
         'actions_species', 'actions_reports', 'actions_automation', 'actions_economy', 'actions_plans', 'actions_alerts', 'actions_combat',
         'actions_design', 'actions_advisor', 'actions_map',
         'actions_strategic']


def _load_parts() -> None:
    """Import every part; parts already imported are reloaded (core first, so REGISTRY is rebuilt from scratch)."""
    for name in PARTS:
        full = f'{__package__}.{name}'
        mod = sys.modules.get(full)
        if mod is None:
            importlib.import_module(full)
        else:
            importlib.reload(mod)


def _export_parts() -> None:
    g = globals()
    for name in PARTS:
        g[name] = sys.modules[f'{__package__}.{name}']  # actions_registry.actions_plans etc. (a part nobody imports was missing)
        for k, v in vars(sys.modules[f'{__package__}.{name}']).items():
            if not k.startswith('__') and k not in ('annotations', 'importlib', 'sys'):
                g[k] = v


_load_parts()
_export_parts()
