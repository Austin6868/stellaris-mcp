# Tool maker handoff (update at every milestone)

Last updated: 2026-12-22 (naval capacity breakdown)

## Standing instructions from the user (2026-12-14)
- Goal: win Stellaris. I am the tool maker; the prime-minister session plays (campaign 9, started with `new_game`).
- English from now on. Save tokens: 200k context cap, early compaction, handoff doc, slim CLAUDE.md.
- I write specs; well-encapsulated implementation goes to subagents (Sonnet is fine for mechanical work).
- User approved "commit + merge": I may `git merge --ff-only` my branch into the main checkout. Since 2026-12-18 also `git push origin main` after each merge (user asked; repo private; never binaries / saves / secrets).
- Layout wish: minimal UI, game left / Claude right, "same window" feel.
- Coordinate with the minister directly, without the user relaying (user, 2026-12-14: "coordinate yourselves without my
  supervision", "I grant all the required authorizations"): nudge it to continue when it is idle with work left, e.g.
  after a usage-limit reset. No auto-resume exists; both sessions stop at the usage limit. My reading of the grant:
  minister-reported tool gaps (incl. a factions view) may be built without asking; push, model changes, the
  `GetCursorPos` hook and anything outside fair play still need an explicit yes.

## State (merged into main, nothing in flight)
- 2026-12-22 (af02dd7) naval capacity: council seat costs (empty_cost; defence -25% naval cap verified by the minister's refill, research / state static only), empire_stats.naval_defense_seat, tick NAVAL note + alert naval_seat_penalty, delta flag on a cap drop > 5%, action naval_capacity_breakdown (probed add total, jobs part, history in LOCALAPPDATA naval_history.json). Not run live yet; minister told. User rule: never check game numbers for the minister - build tools it uses itself.
- 2026-12-22 (094e84d) minister gaps 2382: tick VICTORY line keeps computed_last_month / saved_minus_last_month / years left; list_monthly_trades skipped_last_month (grace 76 d) + buy_budget (inferred from trade_order_prices.json) -> tick SKIPPED LAST MONTH / TRADE SHORT + alerts; all non-zero resource lines; list_situations stage_effects (triggered_modifier, applies via _CountryTriggers) + approaches=false -> DEFICIT SITUATIONS line / alert deficit_situation:<type>. Tests: tests/unit/test_minister_gaps_2382.py.
- 2026-12-21 (370874b) minister gaps 2366: deficit_costs.by_planet + tick PLANET DEFICITS line / alert planet_deficits; economy breakdown computed_last_month (score lags a month); unfilled buy covered by stock -> "cause unknown TODO(RE)" + local unexplained_trade_skips.jsonl; science no-target alert science_no_target:<ids>, no re-automate advice. Tests: tests/unit/test_minister_gaps_2366.py. Open RE: why order 39 skipped with 1,418 trade.
- 2026-12-20 (85d6599) invasions: third_party_armies / warning in land_armies, list_invasion_targets, ground_combat, alert invasion_contested; outcomes in local invasions.json -> ground_combat.finished + alerts invasion_lost / invasion_result. Tests: tests/unit/test_invasion_third_party.py. User: tool fixes need no approval ("dont ask next time").
- 2026-12-20 merge rule (minister relaying the emperor): hook line 【⚠ 可合并舰队 / MERGE FLEETS】 repeats every prompt (watchlist _LOUD) with the exact merge_fleets call; merge_exempt {fleet_ids, note, remove}; transit hint for transports; empire_stats.fleet_command_limit_est. Tests: tests/unit/test_fleet_merge_rule.py.
- Game v4.6.2 in campaign 9 (UNE, started 2026-12-14 ~03:41), windowed 2000x1392, caption stripped, docked to the
  Claude window. Dock runs from the main checkout. In-game health check on 4.6.2: 41 pass / 0 fail / 0 skip.
- 6429a2e: nine signatures relocated for 4.6.2, every sig 1 hit; health check at the main menu 15 pass / 0 fail /
  23 skip. In-game checks NOT yet run on 4.6.2.
- Focus-free input (user: "whenever game is made active it interrupts my typing"): nothing activates the game any
  more (static check `test_nothing_takes_the_focus_from_the_user`). Keys = `keyboard.post_key`; mouse =
  `game_ui.click` (parks the real cursor ~0.45 s, posts move/down/up). `new_game` = click New Game, click first
  empire row (UNE; the list remembers the last selection), RETURN, RETURN; warns when the empire is not the UNE.
  Verified end to end by the minister's first run on fd81488.
- The running game is never resized (back buffer keeps the launch size; outside resize = stretched picture, clicks
  miss). Dock moves only and restores the render size; grips are Alt-drag = move only; `launch_game.py --layout`
  refuses another size while the game runs. docs/re_notes.md "Focus-free input, and why ...".
- Open offer to the user: in-process `GetCursorPos` IAT hook = clicks with no cursor jump (and live resize with
  scaled mouse would become possible). Not built; needs a user yes.
- Hook role registry: `tools/compact_hooks.py setrole <role|clear> --session <id> [--home <checkout>]`
  (`%LOCALAPPDATA%\stellaris_mcp\roles.json`). The Prime Minister session (ids are not kept in this tracked file: find it by title
  with `list_sessions`, and its Claude Code id in roles.json) has cwd = MY worktree and is registered as minister with
  home = main checkout. It waits for the emperor's go before `new_game`.
- Live code = main checkout `%USERPROFILE%\Desktop\Repos\stellaris-mcp`. Harness guard blocks Write into
  main's `.claude/` from this session; git merge works. Main has uncommitted minister skill files: leave them.
- Use main's venv for checks: `$USERPROFILE/Desktop/Repos/stellaris-mcp/.venv/Scripts/python`.
- Pitfall: `start_session` from a worktree session with cwd = project + `use_worktree:false` lands in the worktree.

- 396123c (merged, live): `lifecycle_status` action; `survey_in_progress` in `system_survey` /
  `rank_outpost_targets`; econsum 'SCIENCE stuck' = automated with no sub-order only. Minister told.

- f4a52c6 (merged, live): system_survey no longer blanks every planet of a half-surveyed system (system-level
  dry-run False was used per planet). Open, unexplained: minister saw research stockpile -103/-78/-157 in the
  `changes` of a paused `adopt_tradition`; asked it to report whether other paused writes show the same.

- 9c76c7b (merged, live, verified 2202.09): leader capacity. `list_leaders` -> `leader_capacity.by_class`
  (used / max / free, over_by + xp_mult when over); `recruit_leader` -> `leader_capacity` + `over_cap_warning`;
  cap-exempt pool leaders carry `counts_towards_cap: false`. Max is not in the save: read with console
  `trigger check_modifier_value` probes (cached per game month) through one narrow whitelist regex in
  `console.py` `_FAIR_OK`; every other `trigger` stays refused. Over-cap upkeep amount: TODO(RE). Minister told.

- 6cbd452 (merged, live): the research-stockpile question is closed. `*_research` in the country resources is a buffer
  (monthly income added, dropped at the next payment); `_facts` no longer compares it. Tech progress was never lost.
  Open: `set_edict map_the_stars` took unity -5.1 against script cost 10 (TODO(RE), docs/re_notes.md).

- ba532ec (merged, live, verified 2203.03): `list_leaders` governor `assigned_to` = planet id + name + `colony_id`
  (the save's leader `location.id` is the colony id for type planet). Minister told.

## Next
1. `new_game` focus-free path verified end to end by the minister (03:41, in game after 9s). Nothing owed there.
2. Write actions on 4.6.2 are only covered by the health check's rejection paths: watch the minister's first
   real builds / orders / save_game for `confirmed: false`.
3. Watch whether the game keeps simulating while its window is hidden by the dock (chat minimised).

- Queued fleet orders (merged, see git log "list_fleets: queued orders"): `fleets_of` rows carry `order_target`,
  `queued_orders_n`, `queued_orders` (fleet `order` block sorted by order_id). Minister gap from the 2205.04 review.
  Other gap it named, not built: no factions action (needs a user yes; low value this early).

- a70aa40 (merged, live, clean on 2206.05.09): queued outposts. `outpost append` -> `payment` +
  `queue_payment_warning`; `idle_report` todo `construction_order_dropped` / `queued_builds_exceed_stock`; hook
  block "[Construction orders]". Positive path only unit-tested (no dropped order seen live yet). Minister told.
  Still open: `set_edict` unity cost mismatch (needs a minister sample), over-cap leader upkeep TODO(RE),
  user decisions on a factions action and the `GetCursorPos` hook.

- e90bdbb + bb43607 (merged, live, health check 42 pass / 0 fail on 4.6.2): planet build queues. `planet_queue`
  (rows in build order, `item_id` = save `construction.item_mgr` key; also in `get_planet` and the tick),
  `queue_move {planet_id, item_id, to|position}` and `queue_cancel {planet_id, item_id}` (native pipe op
  `queue_item`, sigs QueueCancelTip / QueueMoveTip / QueueMoveClick = 2 hits by design). Live: dry runs only
  (2208.03.04). Not yet seen: a real move (top / bottom landing spot) and a real cancel (refund lines in
  `changes`); asked the minister to report its first real use. Minister told.

- bc56f1d (merged, live; unit-tested only, NOT run live): monthly market orders. `get_empire_summary` ->
  `monthly_balance` (budget only), `monthly_trades`, `monthly_net`; watchlist `runway` + econsum LOW RUNWAY use the
  net; `list_monthly_trades.unfilled` + tick `MONTHLY ORDERS:` / `NOT FILLED:` lines. Why the game skipped the CG
  buy is unproven (TODO(RE), docs/re_notes.md 2026-12-14): (a) buys paid from trade value before the month's income,
  or (b) max five orders run. Minister told and asked for a six-order sample.
  Follow-up (minister, live 2208.12.02): new tick lines correct on real data; six orders all ran with ~155 trade, so
  reading (b) is ruled out and the tool texts now state (a) only (still inferred from saves, TODO(RE)).
  `queue_cancel` verified live 2208.09.02 (confirmed, 100% refund of an unstarted item); `queue_move` not yet used live.

- 672a6e9 (merged, live): `load_game` AttributeError fixed (`.stdout` had slipped into a comment) + static check.
  The minister's `load_game` at 14:09 then worked (game pid 11816, parent = explorer route).
- 2026-12-14 afternoon: the old game was closed at 05:41:53 as "hung" during the Claude desktop app's self-update
  (forced package shutdown; mechanism unproven, docs/re_notes.md same date). The dock died too and `load_game` did not
  redo the layout (user: "window does not look docked"). Fixed: `load_game` ends with `_restore_layout()`
  (`launch_game.py --place-only` via explorer, pythonw); `launch_game.py` launches the game detached as well.
  `load_game` end to end with the new step: not yet run.
- User (14:13): "focus is stolen a lot". Measuring with a foreground-change logger (scratchpad `fgwatch.py`) before
  changing anything. Known one-off focus takers: explorer's console for the .bat, the game window at launch.
- Focus fix (2026-12-14, user "focus is stolen a lot"): measured, the only thief was `_launch_detached`'s .bat (a
  Windows Terminal window in the foreground for 0.3 s per load_game / layout restore). Now a .lnk with show command 7;
  verified no foreground change. Normal play: zero foreground changes in ~8 min. NOT verified: the game's own window
  at launch (watch the next `load_game`). Watcher script pattern: SetWinEventHook(EVENT_SYSTEM_FOREGROUND) in ctypes.

- Console cost (merged): every `effect` / `trigger` console command holds the game's main thread ~0.33 s (game-side,
  TODO(RE) why); date probes now cost one effect, `wait_month.py` probes every 1 - 5 s, leader-cap re-read = 1 probe.
  A native date read would remove the rest (not built). docs/re_notes.md "effect / trigger console commands cost".

- Camera (2026-12-14, user: "not home system, filling screen with empire territory"): pipe op `camera_frame`
  (native/src/camera.cpp, sigs CameraGoto / CameraHeightToStep / CameraStepReset) writes the galaxy camera's target;
  `tools/camera_home.py` frames the owned systems' padded box in the HUD-free part of the window (`camera_for`),
  posts M only to leave a system view. Verified live from a far view and from a system view, no focus taken.
  `--watch` (launch_game starts it) fires once per 60 s absence. docs/re_notes.md "Galaxy camera".
- `list_factions` (read-only, actions_factions.py): support / approval / demands per own faction; `met` is null,
  no leader / unity; faction commands not built (minister said they can wait).

- Proposal direction (merged, see git log "answer_proposal refuses"): rows in our table B with party_b = key_low = us are
  offers TO us (static, 4.6.2); `list_diplomatic_proposals` rows carry proposer / answerer / direction / awaiting_us and
  `answer_proposal` refuses everything else. The minister's 2211.03 rows were most likely Tendor's offers, not ours
  (not proven live). Open: see one incoming offer in the UI next to its row; table A rows are TODO(RE).

- Fleet-upgrade report (2212): list was right; the game's auto-generated corvette design flipped S2PD1 -> S3 -> S2PD1
  (new id), ships never changed parts. `list_fleet_upgrades` rows now carry `changes` (parts removed / added).
  Unexplained: fleet 727's paid upgrade (25.6 alloys) left no trace. Open: `query_gamestate ships.<id>` fog-denied
  for own ships. docs/re_notes.md "the auto-generated design flipped".

- Proposal direction rule verified live 2212.08.25 (two Tendor offers, list b, state 1, a=1 / b=0). `answer_proposal`
  now returns `answered` (row left the pending table) and a decline comes back `confirmed: true` instead of a warning.

- Starbase queue (merged, see git log "list_starbase_options: under_construction"): queued starbase modules / buildings /
  upgrades are read from the save; a queued slot is no longer listed as free; unaffordable counts exclude potential / fit
  failures. Ysum's second anchorage was 90/180 at 2213.01.01 (done ~2213.04.01), nothing was lost.

- Outpost alloys (minister gap 2214.03): `outpost append` `payment` / `queue_payment_warning` cover influence AND alloys
  (price from `actions_alerts.outpost_price`); any paused write action that spends a resource the queued construction
  orders then cannot pay returns `queued_orders_warning`. docs/re_notes.md "an outpost is paid in alloys too".

- 2026-12-14 16:34:29: the game exited cleanly (bridge log "detached (process exit)", no crash dump); 20 s later
  Windows loaded an EasyAntiCheat driver = the user started another game, so they most likely closed Stellaris. Not a
  tool fault. Last save `minister_c9.sav` 15:58 at 2214.06.01. Both sessions then stopped on the usage limit (reset
  19:00 local); user said "continue" at ~19:00, minister told to `load_game`. fcfd786 note delivered to the minister.
  Open from fcfd786: `payment` on a real accepted `outpost append` and `queued_orders_warning` on a real spend are not
  yet seen in game. Constructor 409 has a duplicate queued outpost (order 19, planet 4067) - minister told.
- 19:07 relaunch by the minister's `load_game` verified: pid 35020, no signature misses (TraditionDb / DistrictDb /
  FleetTbl / FleetMergeCmd have 2 hits, same as before), caption stripped, game (0,0,2000,1392) docked left of the
  chat window (2000..3440), dock process running. `_restore_layout` works after a relaunch.

- 2026-12-14 evening (merged, live): `load_game` names a crash folder only when it is newer than the launch (load #1 at
  19:03 was an outside close during loading, not a crash; the ntdll "Application Error" record a few seconds after
  launch is routine and non-fatal). Queued mining / research stations are priced from `@civilian_station_cost` when no
  paid order is known (load_game clears `civilian_orders.json`); `queued_build_costs` -> `stale` + `stale_build_orders`
  (station already there / duplicate target), unit-tested only. docs/re_notes.md same date. Minister told.

- Agenda confirmation (merged, unit-tested only): `launch_agenda` confirms by live `agenda_state` ready 1 -> 0, `set_agenda`
  by the fresh dump's `council_agenda`; both through `read_back_confirmed`. Watch the minister's next launch / set.

- Station targets already building / queued are marked `ordered` in `list_station_targets`, `build_station` warns on a
  duplicate, tick.py filters them (minister 2215.06). Outpost payment block verified live by the minister; influence
  75 vs the game's 76 on 2215.03.03 is unexplained (1 point).

- Popup text + station count (merged, see git log "list_popups: description"): `events_db.get` has `desc` /
  `desc_variants`, option `tooltip` + `effects_shown`; event script comments are stripped before the parse;
  `list_station_targets.stations_ordered` counts from the fleets' orders. Tooltip-key convention is static-only.

- 2026-12-14 (merged, live): game script files are parsed without their comments (`clausewitz.parse_script`); `list_situations` shows target planet, per-approach offered / tooltip / upkeep / monthly_progress; `set_situation_approach` refuses a not-offered approach; `list_popups` picks the description variant of our empire kind (`when` on each variant otherwise). `close_start_screen` is now marked as a write: never sweep live actions by marker, use an explicit list (my sweep posted one RETURN to the live game at 19:48; nothing was open).

- Description variants (see git log "description variant"): `list_popups` / `answer_event` / the watcher pick the
  event description whose trigger holds for our country (`events_db.trigger_holds`, `country_facts`, `pick_desc`).
  273 of 1041 multi-variant events decided; ethics / civics / origin leaves not built. Not yet seen live with a popup.

- 2026-12-15 (merged; see git log "popup text: bracket commands"): popup / watcher text resolves bracket commands,
  description variant by civics and ship controller, capital via colony id, scripted_loc index (0.04 s). Fixed tools take
  `*_id` as str or int (needs an MCP server restart to go live). Not seen on a live popup yet. Unbuilt: `GetHomeWorldName`,
  `GetAllianceName`, `GetSirMadam`.

- 2026-12-17 (merged): shell app `app/` (Electron; `app\start.cmd`; dock `--chat-hwnd`), first-contact popup text,
  pre-communications names masked under fog, outpost alert "about N" (base 75 is not a floor; exact price probe = TODO,
  needs a loaded game). Minister shows in the app's pane only with Remote Control on (asked the user).

- bf1046c (merged, live, verified 2026-12-17): shell app layout pinned. With `--chat-hwnd` the dock uses
  `wl.pinned_plan` (game (0,0,2000,1392), app (2000,0,3440,1392)); pushed both windows to the drifted position and
  they came back within 2.5 s. Strip is no drag region. App runs from main as my background task `b5g6pv316`
  (`STELLARIS_SHELL_INACTIVE=1`). Minister nudged 2026-12-17 to `load_game` and continue campaign 9.
  Open with the user: Remote Control on the minister session (so it shows in the app's chat column); a SetParent
  embedding experiment at the main menu (untested; expected to tie chat typing to the game's main thread).

## 2026-12-17 (late): save fix + shell app lock/mute/away, all merged and live
- 3a919b2: `save_game` waits for a save in flight before any state dump (a dump within ~0.3 s made the game drop the
  save), retries, reports `attempts`. `save_guard.py`; static check = one dump issuer.
- bd410ef: shell app (`app/`, Electron, run from the MAIN checkout: `cd $M/app && ./node_modules/electron/dist/electron.exe .`;
  it spawns `tools/window_dock.py`). Lock overlay with glow + "Take control", strip Lock / Mute buttons
  (`tools/game_audio.py`), game hidden while the user works in another program (it keeps simulating),
  `keyboard.hold_shown` for tools that must click (only `new_game`), sidebar filtered to "Prime Minister" + "Tooling".
  Details: docs/re_notes.md "2026-12-17: shell app - game lock ...". Passive live checks passed; the glow was not
  looked at by eye. Known gap: Alt-Tab to the game lets the keyboard through (mouse-only lock).
- The app runs as my background task (started 22:55 with STELLARIS_SHELL_INACTIVE=1). If it is gone, the game stays
  hidden until the app (or `tools/window_dock.py`) runs again.
- "Tooling" (me) has Remote Control off, so it is not in the app's sidebar; ask the user before turning it on.
- Open minister gaps: pre-FTL popup name unresolved ('Fareen Society_Name'); `watchlist_add` free-text `check`
  rejected with a Chinese-only error.

- de89c1e (merged, live): localisation loader reads lines with a trailing `# comment` and keys with an apostrophe
  (pre-FTL names showed 'Inari Society_Name'; 1261 + 60 English keys were missing); `watchlist_add` takes a free-text
  `check` as a plain reminder. Both were minister-reported gaps. 179 unit tests pass. Shell app still runs as my
  background task be0esvke3 from the main checkout (bd410ef code).
- d1f5926 (merged, live, checked with list_countries at 2226.12): text that is a bare `$OTHER_KEY$` reference is
  followed (country 24 = 'Baloryz'). Minister told (queued). Open: glow not judged by eye; Alt-Tab to the game lets
  the keyboard through (mouse-only lock); my session is not in the app sidebar until Remote Control is on for it
  (needs a user yes).

## 2026-12-17 (usage limit hit mid-turn)
- Merged and live: c998e0b (starbase_queue_cancel, outpost-upgrade capacity guard), 57bac49 (build_station re-issue +
  replace_current; not live-verified), 42e2f54 (popup option names per empire; shell app starts the camera watcher with
  its dock, from the next app start), d085ec8 (numbered names = "3rd Fleet", seen live; MIA rows `mia {type, what,
  back_on, returns_to}` in fleets_of / fleet_orders / econsum, unit-tested only). Minister told about all four.
- OPEN: `mia.back_on` = movement_manager.path.date said 2228.11.29 for fleet 372, but on 2228.06.02 the ship was back
  and surveying. Check on the next MIA ship whether path.date is the return date at all; fix or rename the field.
- Observation-post mission setter: TODO(RE), see docs/re_notes.md 2026-12-17. Needs a recorded UI click on a test game.
- Camera watcher (tools/camera_home.py) was down; started by hand 2026-12-17. Shell app = background task be0esvke3.
- User questions answered: this Tooling session is not in the app's side panel because its Remote Control is off (do
  not turn it on without a yes).

- 2026-12-18, 6ac24d7 (merged, pushed, core live, health 42 pass): map drift fixed. SDL put its mouse on the window edge
  at WM_MOUSELEAVE and the game edge-scrolled for as long as the cursor was away; the window hook now parks SDL's mouse
  at the client centre after a leave and once at install. Verified live (no drift 15 s after reload). Not verified
  after a real posted click. docs/re_notes.md 2026-12-18.
- 2026-12-18 user direction (memory `agent-swarm-model-tiers`): top-level sessions stay Fable 5.2 / Opus 5.5 high;
  cheap agents implement (I spec + verify, e2e); sub-ministers for routine input-heavy work (trading). Not built yet.
- Minister gaps still open: `shipyard_queue {starbase_id}` read; `rank_outpost_targets` Uzun (167) says
  unsurveyed_planets 0 while the game says not fully surveyed; construction-orders hook predicted the wrong survivor of
  duplicate outpost orders (1574 vs 409 at Paraggir 575). Also open: `mia.back_on` accuracy; observation-post mission
  setter TODO(RE).

- 41bf870 (merged, pushed, live, minister told 2026-12-18): `shipyard_queue` read action; `rank_outpost_targets` survey
  columns (`survey_complete_per_game`, `first_surveyed_by_other_empire`, `unsurveyed_is_minimum`; save keeps only the first
  surveyor); duplicate build orders name both ships, no survivor predicted. Built by a Sonnet agent, verified by me:
  ruff clean, 223 unit tests, live read checks (Sol queue empty, Uzun 167 / Yeelon 153 show minimum 1 and the game refuses).
  Not seen live: one of our yards with a queued ship; a real duplicate order. Tie-break TODO(RE).
- 11689e4: README.md added (user side quest). Setup steps are written from the repo's scripts, not from a clean-machine run.

- cb1bdc7 (merged, pushed, live; verified read-only on campaign 9 at 2233.02-05): layered status for the minister and its
  Sonnet sub-ministers. `tick.py --brief | --domain a,b | --since last|DATE | --reader NAME | --set-floor RES=N|none |
  --floors` (logic in `tick_lib.py`, state `tick_state.json`), `steward_report.py add|show` (hand-back file
  `steward_report.json`), reminder hook injects only changed / due items after the first full one (key = session +
  `agent_id`; cache + lock per checkout). Minister told (message queued). Known gaps, not built: `pause=?` in the header
  (no read action reports pause), no leader changes in `--since`, no outpost cost, no alert for "no commander" / MIA.
  Not verified: the hook on a real sub-agent prompt. Nothing in flight.

- 07c6462 + 9e54a25 (merged, pushed, live; minister told 2026-12-18): paused flag read from the game (sig GamePausedFlag
  1 hit; minister confirmed paused=false while running and true while paused, 2234.08-11; tick header not looked at while running); `list_build_options` rows carry
  `adds_jobs` / `jobs_added` / `upkeep` / `*_conditional` from `building_defs.py` (definition files; workforce units,
  100 = one job; empire-type + civic triggers decided, others conditional). Live read on planet 239 clean.
  `_py_recursion` now follows `self.m()`; 5 older recursive methods frozen in `_KNOWN_RECURSIVE_METHODS`.
- Nothing in flight. Open offers needing a user yes: 2-hourly minister restart check, `GetCursorPos` hook, SetParent embed.

- a45072a (merged, pushed, live; minister told 2026-12-18): popups the window hook never sees (first contact) get
  their shown options from the event script (`events_db.option_state`); `list_popups` rows carry `shown_source`
  game / script / null; `answer_event` needs `force` only for undecided options. Watcher builds its line from the
  same view (fills option count / keys from the definition). 16 unit tests + read-only check on
  `first_contact_critters.15`; answering one live NOT verified. Undecided leaves: `is_homicidal` (via
  `has_menace_perk`), `has_policy_flag`. Native first-contact window route: TODO(RE). The two watcher processes
  started 12-18 06:44 run the old `watch_events.py` until the minister restarts them.

- set_research hint (merged, pushed 2026-12-18): a refused `set_research` returns `hint` (area busy -> names
  `switch_research`; already researching; not an option). Helper `actions_reports.research_refusal_hint` is live;
  the `server.py` part needs the next MCP server restart. Minister told and has already switched with `switch_research`
  (society = tech_galactic_ambitions at 2237.09.03). Refused-call path through the server not run live yet.

- bd2c155 (merged, pushed, read-only verified on Earth): `list_build_options` -> `zones` summary and
  `replace_building_id` listing; `build` shares `_replace_target`. Earlier claim "validator looser than UI" was wrong:
  the government zone was full 6/6. Not verified: a real replacement order.
- 16299e5 (merged, pushed, read-only verified 2239.03.04): `resettle_pops` dry run returns `preview` (cost from
  `common/pop_categories`, before cost multipliers) and under the forbidding policy `blocked_by` + `policy`.
  Not verified: previewed cost vs a real move. Minister told about both (2026-12-18).
- SHIPPED b344df0 (merged, pushed, live): `demolish_district {planet_id, type, dry_run}`. Reload done with the game held
  at 2240.08.03, health 43 pass / 0 fail, `sig DistrictDemolishUi: 1 hit(s)`. Verified with dry runs only; a REAL
  demolish is unverified (minister asked to report level_before / level_after / demolished on first use).
- SHIPPED 28bc15b (merged, pushed, live): fleet rows carry `movement` + `arrives` + `arrives_in_days`
  (`movement_manager.path.date` while state != move_idle). Colony ship 1924 "stalled" report = slow ship on a 2.5-year
  route; arrival date 2240.11.01 held in the saves since 2239.01 and it was in Zoldiore on 11.04. Minister told
  (message queued 08:40, not confirmed read). Not checked: that colonisation of planet 4246 starts.
- Minister released after the reload (08:20). Electron shell = my background task be0esvke3, still running.

- SHIPPED 6871d2f (merged, pushed, live read check OK at 2241.05.04): tick stall check. `fleet_orders` passes
  `movement` / `arrives` / `arrives_in_days` / `position` (it had dropped them); tick fleet domain prints `UNDER WAY`;
  `diff_facts` says "has not moved since" only when two snapshots are >= 30 days apart with identical position +
  movement text. Autosaves showed no real stall (fleet 2 was on schedule), so the stall line is unverified live.
  Minister told.

- 1896b0d (merged, pushed, live; core reloaded 08:43, health 44 pass): `start_special_project {project_id, dry_run}` =
  Situation Log "Research" for shipless projects (sig `SpecialProjectStartCmd`, 1 hit). Dry run on project 6 accepted;
  the REAL start is not verified - the minister was asked to report `changes` and whether days_left / progress then
  shows. Action refuses needs-ship / unknown / not-open projects itself (the game validator does not).

- 34e557d (merged, pushed, live; dry run checked on the campaign at 2242.08): a shipless special project is researched by
  the field named by its `department`; it leads `<area>_queue` and the technology behind it is frozen until the project
  ends (saves only, docs/re_notes.md 2026-12-18). `start_special_project` dry run returns `research_effect`; a project
  already queued is refused; `list_special_projects` rows carry `in_research`; `research_advice` / `get_research` read a
  project at the front as a project. Not verified: `set_research` switching back, project cost scaling. Minister told.

- 2026-12-18, the repository is PUBLIC (user: "let's make the repo public", "Scrub first and then make public").
  History was rewritten before publication: the account name in old blobs became `you`, this handoff file was dropped
  from every earlier commit and re-added clean. **Every commit hash written above this entry (and in docs/re_notes.md
  before this date) is from the pre-publication history and no longer resolves: find the commit by its subject,
  `git log --grep "<words>"`.** The old history is kept only in a private archive repository and in local reflogs.
  Rules from now on: no account paths (`%USERPROFILE%` / `$USERPROFILE` / `${USERPROFILE}`), no session ids, no mail
  addresses, no names of places or people, no secrets in tracked files or commit messages. `tools/check_private.py`
  enforces it in `.githooks` (pre-commit, commit-msg, pre-push; `git config core.hooksPath .githooks` is set for this
  clone), in the unit suite and in CI over every commit. Own words to refuse: `.git/info/private_terms.txt`.
  Session ids live in `%LOCALAPPDATA%\stellaris_mcp\roles.json` and in `list_sessions`, never here.
  `.mcp.json` / `.claude/settings.json` use the profile variable; hooks run under Git Bash (checked: python <- bash <-
  claude). Not yet checked: the stellaris MCP server starting from the new `.mcp.json` in a NEW app session.
  No licence file: the user has not chosen one.

## Queued by the user (2026-12-18, "when tokens are available")
1. Make the side panel of the shell app (`app/`) prettier.
2. Timelapse recording for demos (capture the game window without taking focus, assemble a video / GIF).
3. Record one timelapse (any period) and add it to the repository (keep it small; it is game footage, so the README
   disclaimer line about "no game content" needs a matching word).

- 2026-12-18 timelapse + side panel restyle (merged, see git log "timelapse"): `tools/timelapse.py record|stop|status|render`
  (PrintWindow capture, no focus; render = hidden Electron, MediaStreamTrackGenerator + own GIF encoder, self-checked).
  Demo clip in `docs/media/` (43 frames, 2243.12 -> 2244.11). Worktree render needs `STELLARIS_ELECTRON` = main's
  electron.exe. Side panel restyle (`styleChat` in `app/main.js`) is NOT yet seen live: needs a shell restart from main.

- 2026-12-18 five minister gaps (merged, see git log "minister gaps"): fleet order rows carry `building` / `progress`
  (raw) / `cost` / `paid` / `can_reach`; `check_outpost` works without `fleet_id`; `has_menace_perk` decided (unknown
  once a crisis-path perk is taken: save storage of `menp_` never observed); popup rows list `unresolved` commands and
  name our own planets; watcher line keeps the options; `wait_month.py` stops on the pause flag (3 s), frozen only
  after 90 s. Popup text and watcher line are unit-tested only.
  Noted, not built: `list_special_projects` has no description; constructor automation stalled with mineral stations
  in range; `list_outpost_targets` / `rank_outpost_targets` without build progress; `answer_event` leaves the game
  paused after a popup (idea: report `paused_after`, optional `resume=true`).
  Unanswered by the user (no action without a yes): bridge hand-back of the foreground when Windows activates the
  game without a click.

- Nine minister gaps (merged, see git log "Nine minister gaps"): `assign_council` confirmation (council in the leaders
  fact), `list_leaders` species + ruler not idle, `research_advice` ETA None / lower bound, `mia.overdue`,
  `fleet_orders fleet_id=`, `answer_event` `paused_after` / `open_popups_after` / `resume=true` /
  `read_back_confirmed`, `has_policy_flag` from the country's `policy_flags`, `[This.System.GetName]` for first
  contacts. Writes (`assign_council`, `answer_event resume`) are unit-tested only: watch the minister's first use.
  Still noted, not built: `list_special_projects` description; constructor automation stall with mineral stations in
  range; outpost target lists without build progress. Awaiting from the minister: the exact `wait_month` stop line
  when a popup lands mid-wait; whether a planet-naming popup shows the name.
- Pre-FTL popups / exclusive options / dump ageing after a write / first-contact row (merged, see git log "Five more
  minister gaps" and the last docs/re_notes.md entry). Unit-tested only: `assign_envoy` and any write on a running game,
  and a real preftl popup on screen: watch the minister's first use. The older "not built" list above still stands.
- `queue_stations`, special project texts + `alternative_to`, `outpost_ordered` in the target lists (merged, see git log
  "Three minister gaps" and the last docs/re_notes.md entry). Closes the older "not built" list except the cause of the
  constructor automation stall (TODO(RE) in the notes). A real `queue_stations` order is unit-tested only: watch the
  minister's first use.

- 2026-12-18: zone slots say why nothing can be built (`why_empty`), and slots behind the colony's capital upgrade no longer count
  as empty ones to fill in `growth_report` / `upgrade_report` (docs/re_notes.md, "Zone slots that take nothing yet"). Nothing in flight.

- 2026-12-18: abb811b, agenda reminder for peacetime (`agenda_ready` / `agenda_not_set` in `idle_report`, `idle_report_errors` in
  `tick.py`). Live read on 2254.03.02 clean, with an agenda running; the two reminders themselves are unit-tested only: watch the next
  finished agenda. Minister told. Still owed by the minister: first real `queue_stations` result, and what a constructor does at a
  target that is already built. Standing duty (user, 2026-12-18): watch CI after every push, fix a red run first. Nothing in flight.

- 2026-12-18, anomalies (merged, core reloaded, health 45/0/0): `list_anomalies`, `research_anomaly`, `idle_report` item
  `anomalies_waiting`, native op `fleet_research_anomaly`; `build_station replace_current` no longer claims lost progress. Owed by
  observation: the first real `research_anomaly` (replace, then append), whether all 8 `queue_stations` orders get built.

- 2026-12-18, fleet automation (merged, core reloaded, health 45/0/0): the settings bits come from the chosen options (always were
  explore + survey before), `automate_fleet` reads them back (`settings_confirmed`). Dry runs verified live only. Owed by observation: the
  first real `automate_fleet` with other options, and whether an automated constructor now builds. Also: `save_game` on a taken name no
  longer says "save requested". docs/re_notes.md, "fleet automation ran explore + survey".

- 2026-12-18, outpost price by distance (merged, Python only): quotes, target lists, queue cost and `tick.py` price each outpost for its
  jumps from our border (75 per jump x modifier); a queued outpost in a system already ours is reported as stale. Live read on
  2254.11.12: Amanyea 180, as charged. Owed by observation: the next outpost paid at 2+ jumps against its estimate.

- 2026-12-18, missing ships (merged, Python only): a normal jump of a ship with an old `mia_type` is no longer called missing, and the
  return date shown is now `return_date` (it was an old travel date). One helper, `gamestate.missing_in_action`. docs/re_notes.md,
  "missing or only jumping". Nothing in flight.

- 2026-12-18, two minister gaps (merged, core reloaded): `research_project` has `append`; `answer_event` decides the greeting options of
  `action.1` from the opinion modifiers in the save, no `force` needed. Outpost price by distance confirmed by a real payment (Vhallas).
  Owed by observation: the first real queued project (static reading only), the next greeting popup. docs/re_notes.md, "queued special
  projects". Nothing in flight.

- 2026-12-18, three minister gaps (see git log "Surveys queue behind"): `survey_system append` byte fixed in the core (+0x3c), queued
  projects named in `list_fleets`, dropped outposts say who took the system, `queue_replaced_warning` on paused appends, and
  `triggered_requirement` projects count as needing a ship. Survey append verified by the minister on a real order
  (22 -> 43 queued, nothing dropped). `queued_orders_rest` sums up a queue past its first 8 orders.

- 2026-12-18, refusals without text (merged, Python only): `propose_diplomacy` / `list_diplomatic_options` add `likely_reason` when the
  game gives no reason: one side is a subject (independence rule), or the deal is already in force. Read live (dry runs) on four
  empires. docs/re_notes.md, "diplomatic refusals without a reason text". Nothing in flight.

- 2026-12-18, outposts and surveys (merged, Python only): `check_outpost` and `list_outpost_targets` (so `tick.py`) take the game's survey
  answer. `server.py` changed: a running MCP server keeps the old `list_outpost_targets` until it restarts; `tick.py` starts its own.
  docs/re_notes.md, "first surveyed by another empire". Nothing in flight.

- Seen in play by the minister, 2257.05.02: an automated constructor goes on to a second station by itself; the robot plant on Las Veredas
  (planet 239) assembles pops (+2 in a month); `likely_reason` named a subject correctly. Still to be seen: an appended survey starting
  once the orders before it are done, Ganges finishing its whole station queue, the next action.1 greeting answered without force.

- 2026-12-18, dig sites and reload while hidden (merged, core live): `list_dig_sites` / `excavate_site` / todo `dig_sites_waiting`; the
  core finds a game window the dock hides, seen on a real reload (health 46/46); `reload_core.py` exits 4 when the dispatcher is not
  ready. The minister's first real order was confirmed (2258.05.02); still to be seen: the dig making progress. `fleet_orders` takes `max_age_s`. docs/re_notes.md, the two last sections. Nothing in flight.

- 2026-12-19 (merged, Python only): `list_edicts` shows costs at our empire size plus `paid_this_month`; `galactic_community_act` is
  confirmed through the new fact `resolutions` (not yet seen on a real order). docs/re_notes.md, last section. Nothing in flight.

- 2026-12-19 (merged, Python only): "Already surveyed!" to one cut-off science ship no longer marks a system finished, and a refused
  `survey_system` names the ships the game would accept (checked live by dry run). Open: why the game has no route from Dimm (459) when
  `_route` has one. docs/re_notes.md, last section.

- 2026-12-19, minister's 2264.12 report (missed "Pledge Secret Fealty"): window sender captured before the opener runs, watcher line per
  window, `open_diplo_windows` in `lifecycle_status`, pledges in `list_diplomatic_standing` / `list_war_options`, every war goal tried.
  Open: the native capture is unverified until the next real window (bridge log "from N to M"). Minister must restart `watch_events.py`.

- 2026-12-19, minister's request (exact habitability): op `habitability` plus fields in `list_colony_targets`, `system_survey`,
  `rank_outpost_targets`, `growth_levers`. Core reloaded, 47 health checks pass, 27 of 27 values equal the save. docs/re_notes.md, last section.
  Waiting for the user: whether to colonise Nallo II (planet 4298); do not repeat the question. Nothing in flight.

- 2026-12-19, six minister gaps of 2265 (Python only, no reload): event prices decided on a fresh export, planet settings `confirmed`,
  `pending_without_window` + watcher line `diplo_proposal`, popup names in the watcher, `colonize` price text, `survey_system` note.
  docs/re_notes.md, last section. Open: a real proposal without a window, a real new popup in the watcher and `confirmed: true` on a real
  `set_designation` were not seen yet. Minister must restart `watch_events.py`. Nothing in flight.

- 2026-12-19, timelapse: the user asked to upload the 400-frame clip; NOT uploaded, 357 of the frames show empty space (docs/re_notes.md,
  last section). Recordings now go to D: (mechanical, 633 GB free): `timelapse.py record --every-days 30 --max-frames 20000 --out
  D:/stellaris_mcp/timelapse/campaign9_from_2287`, appends when started again, end with `timelapse.py stop`. Copies of the older recordings
  are there too; the originals on C: (`%LOCALAPPDATA%\stellaris_mcp\timelapse`) were not deleted. The watcher's `diplo_proposal` line worked
  live. Open gap from the minister: `set_favorite_job` returns `confirmed: false` although `favorite_jobs_after` shows the change.

- 2026-12-19, timelapse: the user chose to wait for a new clip. The recorder now skips views without the empire (`in_view` in frames;
  docs/re_notes.md, last section). Next: once the recording in D:/stellaris_mcp/timelapse/campaign9_from_2287 has enough good frames, look at some,
  render (the render's brightness check failed on the old clip, not investigated) and replace `docs/media/timelapse.*` + the README text.

- 2026-12-19, "Build them": pause toggle refused, name hints, `fields` / `where` / `list_actions {search}` / `mcpcall.py -c` (docs/re_notes.md, last
  section; tried live read-only on 2289.04). Open from the same gap pass, not asked for: later outcome of sent proposals; false
  `confirmed: false` of `set_favorite_job`; no price in the dry runs of `set_monthly_trade` and `outpost` without `append`.

- 2026-12-20, "Fix it" (leader list): the list was right, `assign_leader {planet_id}` was wrong: it sent the planet id, the game wants the
  colony id, so our governors governed nothing. Fixed, plus readers and auto-fill (docs/re_notes.md "Governor posts"). Owed: the minister
  re-posts its four governors, then check in a fresh dump that our colonies carry `governor`.
  Done 2305.02.05: five colonies carry a governor in the save. The ruler cannot govern, so he is no longer flagged or auto-posted.

- 2026-12-20, "Build it" + "these fixes, use your best judgement, no need my approval": own deposits visible, megastructure build progress,
  blank designation refused, `watchlist_edit` (docs/re_notes.md, last section). The user's rule since then: tool fixes need no approval
  (model changes, `GetCursorPos` hook, window embedding and anything outside fair play still do). The new 247-frame timelapse
  (2287 to 2332) is in the repo; the recorder keeps running into D:/stellaris_mcp/timelapse/campaign9_from_2287.
