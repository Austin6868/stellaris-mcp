# Stellaris MCP Bridge

Goal: win a fair single-player Stellaris game through chat. An injected DLL exposes the game's own player
commands over a named pipe; a Python MCP server wraps them; a "prime minister" Claude session plays with MCP
tools only, a "tool maker" session builds and fixes the tools.

**This file is deliberately short (it is loaded into every session). The full history - every reverse-engineering
finding, layout, pitfall and verification note - is in [docs/re_notes.md](docs/re_notes.md). Grep it by signature
name, command name or tool name before re-deriving anything; do not read it whole.**

## Hard constraints
- Single-player custom games only: no Ironman, no multiplayer. Never distribute the injected binaries.
- Windows x64, Steam. Game dir `D:\SteamLibrary\steamapps\common\Stellaris`; user dir
  `Documents\Paradox Interactive\Stellaris`. The game auto-updates (4.6.0 -> 4.6.1 -> 4.6.2 so far): after a patch
  check `sig <Name>: N hit(s)` lines in `<game dir>\mcp_bridge.log` (110 MB: tail / grep only) and relocate misses.
- Addresses come from AOB signatures in `native/src/signatures.h` only. Never hardcode an RVA or invent an
  offset, signature or calling convention; unknowns are marked `TODO(RE)` and reported.
- Fair play: the minister changes the game only through the command layer (same as clicking the UI). No
  `exec_effect`, no resource cheats, no reading through fog of war (`fog=False` is whitelisted per file), no
  save-scumming; `load_game` is for crashes / campaign switches.

## Architecture
```
Claude <-> MCP server (Python, mcp 2.x MCPServer, stdio) <-> \\.\pipe\stellaris_mcp_bridge (JSON lines)
       <-> bridge_core.dll (hot-reloadable) loaded by version.dll (proxy loader) <-> game main thread
```
- `native/`: `loader.cpp` (version.dll proxy; only loader changes need a game restart), core = signatures, hooks,
  main-thread dispatch via the subclassed game window, pipe ops, command replay (`actions.cpp`, `empire.cpp`,
  `fleet.cpp`, `planet_build.cpp`, `market.cpp`, `events.cpp`, `diplo_view.cpp`, ...).
- `mcp_server/stellaris_mcp/`: `server.py` (fixed tool list; everything new goes through `list_actions` /
  `run_action`), `actions_core.py` + `actions_<domain>.py` behind the `actions_registry.py` facade, `pipe.py`,
  `gamestate.py` (reads the `debug_dumpgamestate` text dump, fog-of-war filtered), `watchlist.py`.
- `.claude/skills/stellaris-minister/`: the minister's skill, scripts (`war_loop.py`, `wait_month.py`, ...) and
  local state (watchlist, leashes, rosters). The tool maker maintains the scripts; the minister never patches tools.
- `tools/`: `health_check.py`, `reload_core.py`, `launch_game.py`, `watch_events.py`, `watchlist.py` (hooks),
  `compact_hooks.py`, `re/` (pe_tools, make_sig, vtscan, peek = read-only memory, command_catalog).

## Which checkout is live
The MCP server (`.mcp.json`), the hooks (`.claude/settings.json`) and the venv all point at the **main checkout**
`%USERPROFILE%\Desktop\Repos\stellaris-mcp`. Code edited in a worktree is not live until it is merged there.
The minister session must run with cwd = the main checkout (its skill state lives there).

## Tool-maker workflow
- Native: `native\build.cmd` -> `.venv\Scripts\python tools\reload_core.py` (copies the core, hot-reloads, runs
  the health check). Pause the game before a reload and do not chain reloads (a reload while running crashed the
  game once). `native\deploy.ps1 install|core|uninstall|status` for cold deploys.
- Python: modules hot-reload on mtime change (touch `actions_registry.py` to force older servers); `server.py`
  itself needs the MCP server restarted. The desktop app ignores `tools/list_changed`, hence `run_action`.
- Before every commit: `.venv\Scripts\ruff check mcp_server tools tests .claude/skills/stellaris-minister/scripts`
  and `.venv\Scripts\python -m pytest -q tests/unit`. Every new bug class becomes a check in
  `tests/unit/test_static_pitfalls.py` first, then gets fixed.
- After every push, watch that commit's CI run to the end (`gh run watch <id> --exit-status`, in the background) and fix
  a red one before anything else. CI has no game: `tests/unit/conftest.py` hides the game folder from the unit tests
  too; a test about the real files is marked `@pytest.mark.game_files`.
- The repository is public. Tracked files and commit messages carry no account paths (`%USERPROFILE%`), session
  ids, mail addresses or secrets: `tools/check_private.py` runs in the git hooks (`.githooks`), the unit suite and CI.
- `tests/e2e_stdio.py` and `tests/m3_pipe_test.py` change the game: they need `STELLARIS_TEST_GAME=1` and must
  never run on a campaign in progress.
- Launch with `tools/launch_game.py`; `-quick` loading is unreliable, the game loads the newest `.sav` by mtime
  (`load_game` handles it). No console `save` command: `save_game` action.

## Patterns that keep recurring (details in docs/re_notes.md)
- A player command = object with a 0x20 header, validate at vtable slot 0x40, clone at 0x60, then PostCommand.
  The validator's reason argument is a PdxString: pass one and return the game's own refusal text.
- Game validators are often looser than the UI (no potential / DLC / ownership checks): the Python layer must add
  the UI's filters, otherwise a tool becomes a cheat or issues orders that silently do nothing.
- Never construct-then-destroy game objects for a dry run unless the UI does exactly that (heap overrun crash).
- Every game-memory read sits in `__try` (`safe_read_*`); no recursion; no uninitialised pointers; never free
  objects the game owns.
- Write actions are marked "会改动游戏" and get a before/after save comparison (`confirmed`, `changes`).
- Save-file facts are easy to misread (colony ID vs planet ID, zone ID vs district ID, war sides): check the notes.

## Working conventions
- Talk to the user in English (changed 2026-12-14; older notes and tool descriptions are partly Chinese).
- Direct feedback; say plainly when a plan has a problem. Report what was verified vs only built.
- Roles: the tool maker writes specs and delegates well-encapsulated implementation to subagents (Sonnet is
  fine for mechanical work); the minister plays and reports tool gaps instead of working around them.
- Token discipline: context is capped at 200k and compacts early (`.claude/settings.json`). Keep durable state in
  the handoff file for your role - `.claude/handoff/toolmaker.md` or `.claude/handoff/minister.md` in the main
  checkout - and update it at every milestone; it is re-injected after each compaction. Tail / grep big files
  (bridge log, dumps, docs/re_notes.md); keep tool output out of the conversation.
- New findings go to `docs/re_notes.md` (append, dated, verified vs static-only), not into this file.
