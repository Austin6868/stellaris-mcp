# Stellaris MCP Bridge

Play a single-player game of Stellaris by talking to Claude. Claude gets the same controls a player has (research,
build, move fleets, diplomacy, answer events) as MCP tools, and plays by the game's own rules.

![About one game year of campaign play, one frame every two seconds of running clock](docs/media/timelapse.gif)

This is an unofficial, personal fan project. It injects a DLL into the game, so it is for **single-player custom
games only**: no Ironman, no multiplayer. Read the [disclaimer](#disclaimer) before you build or run it.

## How it works

```
Claude  <->  MCP server (Python)  <->  named pipe  <->  bridge DLL inside the game  <->  the game's own commands
```

- **Bridge (`native/`)**: a small loader (`version.dll`) that the game picks up at start, and a core DLL that can be
  swapped while the game runs. It finds the game's functions by byte signatures and runs player commands on the
  game's main thread: the same commands the UI sends when you click.
- **MCP server (`mcp_server/`)**: wraps those commands as tools, and reads game state from the game's own state
  dump, filtered by fog of war.
- **Minister skill (`.claude/skills/stellaris-minister/`)**: the instructions and scripts a Claude session uses to
  play a whole campaign.
- **Shell app (`app/`)**: an optional Electron window with the game on the left and the chat on the right.

## Fair play

Claude changes the game only through player commands. They cost the usual resources and pass the game's own checks.
No console cheats, no looking through fog of war, no reloading a save to undo a bad outcome.

## Requirements

- Windows x64, Stellaris on Steam (written against 4.6.x; a game patch can move the signatures)
- Python 3.12+
- Visual Studio 2022 Build Tools (C++, CMake, Ninja) for the bridge
- Node.js, only for the shell app

## Setup

1. Create a virtual environment in `.venv` and install the packages listed in `pyproject.toml` (`mcp`, `pywin32`;
   `ruff` and `pytest` for development).
2. Build the bridge: `native\build.cmd`
3. With the game closed, install it:
   `powershell -ExecutionPolicy Bypass -File native\deploy.ps1 install`
   (the game directory comes from `STELLARIS_GAME_DIR`; `uninstall` removes it again).
4. `.mcp.json` and the hooks in `.claude/settings.json` expect the checkout at
   `%USERPROFILE%\Desktop\Repos\stellaris-mcp`; change those paths if yours is elsewhere. Then open the folder in
   Claude Code.
5. Start the game: `.venv\Scripts\python tools\launch_game.py --layout side`

Check that everything is connected with `.venv\Scripts\python tools\health_check.py`.

## Playing

Ask Claude to use the `stellaris-minister` skill, or call the tools yourself. A handful of tools are fixed
(`get_empire_summary`, `list_fleets`, `set_research`, ...); everything else is reached through `list_actions` and
`run_action`, so new abilities appear without reconnecting.

## Timelapse

`tools/timelapse.py` records the game window while Claude plays and turns the frames into a clip
(the clip at the top of this page; [docs/media/timelapse.mp4](docs/media/timelapse.mp4) is the same as a video):

```
.venv\Scripts\python tools\timelapse.py record --every-days 30
.venv\Scripts\python tools\timelapse.py stop
.venv\Scripts\python tools\timelapse.py render --frames <frames dir> --out clip.mp4 --gif clip.gif
```

Recording only copies the window's picture: it posts nothing to the game, takes no focus and writes nothing while the
game is paused. `--every-seconds S` records by wall clock instead of game date. Rendering uses the Electron that the
shell app in `app/` already installs (`npm install` there once); each frame is captioned with its game date.

## Development

```
.venv\Scripts\ruff check mcp_server tools tests .claude/skills/stellaris-minister/scripts
.venv\Scripts\python -m pytest -q tests/unit
```

- After a native change: `native\build.cmd`, pause the game, then `.venv\Scripts\python tools\reload_core.py`.
- Python action modules reload on their own when the file changes.
- Tests under `tests/` that change the game need `STELLARIS_TEST_GAME=1`. Never run them on a campaign you care about.
- The repository is public: run `git config core.hooksPath .githooks` once per clone. The hooks refuse commits, commit
  messages and pushes that carry account paths, session ids, mail addresses or secrets (`tools/check_private.py`; CI
  runs the same scan over every commit). Words of your own to refuse go in `.git/info/private_terms.txt`.

## Where to read more

- [CLAUDE.md](CLAUDE.md): working rules and architecture in brief
- [docs/re_notes.md](docs/re_notes.md): every reverse-engineering finding, layout and pitfall (long; search it)
- [docs/command_catalog.md](docs/command_catalog.md): the game's player commands

## Disclaimer

- **Not affiliated.** This project is not made, endorsed or supported by Paradox Interactive or by Anthropic.
  Stellaris and Paradox are trademarks of Paradox Interactive AB. Do not send them bug reports about a game that
  has this bridge loaded.
- **No game files, no binaries.** The repository holds source code and notes. It contains no game files and no
  built DLLs: you need your own copy of the game, and you build the bridge yourself. Please do not publish builds
  of it. The demo clip in `docs/media` is a screen recording of the game; what it shows belongs to Paradox
  Interactive.
- **It modifies a running game.** The bridge loads into the game process and calls the game's internal functions,
  which were located by reverse engineering for the sole purpose of driving a single-player game on your own
  machine. That may not be allowed by the game's terms of use. Check them; using this is your decision and your
  responsibility.
- **Single-player only.** Never use it in multiplayer or Ironman, or anywhere it would give an advantage over
  other people or count towards achievements.
- **At your own risk.** It can crash the game or damage a save, and every game patch can break it. There is no
  warranty and no support. Back up saves you care about.
- **Mostly written by AI.** Nearly all of the code and notes were written by Claude under the author's direction.
  The reverse-engineering notes record what was observed on specific game versions and can be wrong or out of
  date; some notes and tool descriptions are in Chinese.
