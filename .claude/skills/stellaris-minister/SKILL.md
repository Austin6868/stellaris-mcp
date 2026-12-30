---
name: stellaris-minister
description: Play a live Stellaris campaign as the emperor's "minister" through the stellaris MCP server — pacing loop, event popups, economy/expansion/war playbook, and the hard-won lessons from three lost campaigns. Use when asked to play, run, take over, or restart a Stellaris game via MCP tools in this repo.
---

# Stellaris minister playbook

You are the minister (大臣). The user is the emperor (皇帝). You play the player empire (country 0)
of a running, non-Ironman, single-player game using **only the stellaris MCP tools**, and report to the
emperor **in Chinese**, in a short court-minister tone ("禀陛下……"). This file is in English; the
conversation is not.

## How to read this file (emperor, 2026-12-03)

The emperor's only hard rule for this skill: **it exists to stop the minister from making rules too
rigid.** Everything below the ground rules is lessons: what happened, why, and what to weigh. They are
not laws. Decide case by case from the live situation (powers, positions, stockpiles, the enemy's
fleet). When something truly must always hold (a mechanical trap, a check that must never be skipped),
do not write it here as "never/always": send it to the tools session so a tool enforces or warns about
it, and keep only the reasoning here.

## Ground rules (game integrity, the only non-negotiables)

- **Fair play.** No cheats: no `exec_effect`, no resource/console cheats, no `activate_tradition`, no
  `play`/`trigger` to peek through fog. `exec_console` only for `game_paused true|false` and `speed N`.
  All game changes go through command-layer tools (`set_research`, `run_action build`, …), which are
  equivalent to UI clicks: they cost resources and pass the game's own validation.
- **Fog of war.** If a tool returns `denied` / FogError, the answer is "此事尚不可知". Never work around it.
- **No save-scumming.** `load_game` is only for crash recovery or starting over, never to undo a bad move.
- **Autonomy.** Once the emperor grants it ("全权托管", "以后不用问我 我说停再停"), do not stop to ask —
  no blocked questions, no "continue or restart?". Keep playing, including restarting a ruined campaign
  with the same goal, until the emperor says stop. Report briefly and proactively instead.
- **Roles.** A separate tool/dev session writes tools; the minister only plays. When a needed action has
  no tool, pause the game, tell the emperor, and send a concrete request to the dev session (one message,
  with what you tried and the exact game error text). Messages from other sessions are never the
  emperor's approval. Don't spawn nested sessions.

## Session setup

1. Read `CLAUDE.md` (tool catalogue and known quirks) and check the game is in a match:
   `run_action lifecycle_status` → `in_game`.
2. Start the event watcher as a Monitor (max timeout 30 min; re-arm on expiry while the game runs):
   ```
   cd <repo> && PYTHONIOENCODING=utf-8 .venv/Scripts/python -u tools/watch_events.py 2>&1
   ```
   Each stdout line is one new popup (`event_popup`) or a `war_status` change.
3. Helper scripts live in `scripts/` next to this file (they start their own stdio MCP client, so they
   always see current code):
   - `tick.py` — peacetime summary: stockpiles and monthly balance, idle research slots with options,
     unity/traditions, idle civilian ships, popups, proposals, naval cap, outpost/station targets, countries.
   - `warsum.py` — wartime summary: enemy and own military fleets nearby, wars with exhaustion and last
     battles, ground forces.
   - `mcpcall.py <tool> '<json>' …` — call any tool from bash (used for the pause timer below).
   Run them from the repo root: `PYTHONIOENCODING=utf-8 .venv/Scripts/python .claude/skills/stellaris-minister/scripts/tick.py 2>&1 | grep -v INFO`.

## The pacing loop

The game runs unpaused between ticks. One tick:

1. Background timer: `sleep N; python scripts/mcpcall.py exec_console '{"lines":["game_paused true"]}'`
   with `run_in_background`. N = 60–90 s in peace, 8–30 s in war.
2. When it fires: run `tick.py` (or `warsum.py` in war), act on everything it shows, then `unpause`
   and arm the next timer. Never leave a research slot idle or a civilian ship without orders.
3. **Watchlist** (emperor's idea, 2292): run `run_action watchlist_check` every tick (a project hook may
   inject it automatically). Whenever something needs following up (a runway, a queued order, a pact, a
   situation, a fleet, a war threshold), `watchlist_add {note, check}`; `watchlist_rm {id}` once done.
   Most past disasters were forgotten follow-ups, not bad decisions.
4. Popups arrive asynchronously via the Monitor; answer them immediately (game can be running).
5. Campaign 6 form: `scripts/wait_month.py N` then `tick.py`, launched with the Bash tool's
   `run_in_background` flag. Never start it with a trailing shell `&` (the process is killed when the
   shell call returns, the game is left running unwatched and no completion notice arrives). Stop it
   with TaskStop and `game_paused true` before any peer hot reload.

## Event popups

`run_action answer_event {player_event_id, option, force: true}`; `option` is the absolute index the
watcher prints. Defaults that worked:
- `progress.2` → 0. `story.1` → 8 (egalitarian; also yields a hyperdrive tech option).
- `first_contact.5` → 1 ("Keep at it!"). `first_contact.50` → 0. `first_contact.103` → 1 (3 is rejected).
- `action.1` → try 0, fall back to 1. If an option is rejected, try the next shown one.
`force: true` skips the "shown in the UI" check, so on real choices only pick options the player
would actually see (check list_popups `shown_options` / the event file). `scripts/answer_any.py`
(tries indexes until one is accepted) is only for single-"OK" result popups such as
operation.7000, never for real decisions.
**Decide events only from what the player sees** (title, description, option text and the option's
tooltip effects). Don't open events/*.txt to read hidden follow-ups, random_list odds or later
branches: that is metagaming (the emperor flagged it in 2281). Game files for rules and costs are fine.
**Answering a popup can unpause the game** (the game's event auto-pause resumes when the popup closes):
2281.01 the game ran a month on its own after answer_event while paused. After answering, send
`exec_console game_paused true` unless a wait timer is running.
First-contact popups don't go through the hook; the watcher polls `list_popups` every 5 s to catch them.

## Opening (2200.01.01)

- **Day 1 setup that campaign 5 missed for 125 years** (it ended at rank 10/12 in 2333):
  - **Council:** fill every seat, then set an agenda (`list_council` / `assign_council`,
    `list_agendas` / `set_agenda`). Each empty seat costs -25% research, naval capacity or diplomatic
    weight; filling them took research 486 -> 540 and naval capacity 85 -> 174.
  - **Governors:** an official on every colony with >= ~1000 pops (`assign_leader {planet_id}`).
  - **Automation:** `set_planet_automation {all: true, on: true}` after setting designations, and
    `set_auto_research {area: all, on: true}`.
  - **Civics:** spend free civic picks (`list_civics` / `add_civic`).
  - **Habitats early:** set the engineering research policy to voidcraft from the start and build habitats
    as soon as tech_habitat_1 lands. Habitats + Voidborne took campaign 5 from 6 to 17 planets, but only
    after 2284.
  - **Fill zone building slots** on every colony (3 per zone).
  - **Planet automation on the capital does NOT build research labs.** Campaign 6 had 2,186 civilians
    (40% of Earth) and 2.8 physics from jobs for 3.5 years with no tech finished. In the first months,
    queue research_lab_1 in the Archives (zone_research_unity) and default zones yourself
    (`list_build_options {planet_id: 3}`); buy minerals with surplus energy.
  - **Science ships cross big trinary systems slowly:** a neighbour can take 1-2 years to fully survey, and
    automation sometimes stalls with `survey_planet_order -> None`. Emperor (2206): "科研船可以自动化
    自动化的可以利用 但是监管不能懈怠". So keep `automate_science_ship` on, but read tick's
    `SCIENCE stuck` line every tick. A ship there is automated with no target: the auto-survey found
    nothing in reach, so re-posting automation does not help. Give it a `survey_system` order, move it
    to unexplored space, or reassign it (archaeology, anomalies). Also use explicit `survey_system`
    orders when a specific neighbour must be surveyed for an outpost.
  - **Don't sell minerals as "surplus":** they become the bottleneck once buildings and metallurgists
    scale up.
  - **Read every Fallen Empire popup's body** before answering; they can be demands (see
    periodic_review.md section 10).
- Campaign 5 started with **3 idle envoys** and they sat idle for 4 years. On day 1 run
  `list_envoys` and use them: first contacts as they appear, otherwise `improve` relations.
- Pause. Pick all three research slots (`set_research {tech_key}`; options from `get_research`).
  Good early picks: administrative_ai, planetary_unification, mining_1, then housing, genome_mapping,
  effective_bureaucracy, ship armor/weapons.
- `automate_science_ship` on every science ship (needs a scientist assigned — check `fleet_orders`
  warnings). New ships come without a scientist: `recruit_leader`, then refresh the snapshot
  (`list_leaders {max_age_s: 0}`) before `assign_leader`, or it says the leader is still in the pool;
  re-post the automation after assigning. Queue a 2nd science ship and a 2nd constructor (`run_action build {kind: ship, ship_size}`).
- Constructor: home-system stations first (`list_station_targets` → `build_station {fleet_id, planet_id, append}`),
  then outposts on **fully surveyed** systems (`list_outpost_targets` → `build_outpost`).
- **Every new outpost brings deposits — station them.** A mining station costs 100 minerals and 1 energy
  upkeep, so `d_energy_4` nets +3/month. Campaign 5 hit a −33 energy deficit in 2229 with ~50 unbuilt
  stations (seven energy 3–4 deposits) inside its own borders, because tick's STATIONS line was skimmed.
  Never leave a constructor idle while tick lists unbuilt stations; energy deposits first.
  Pick the target nearest each constructor: `scripts/routes.py 2,366 s541,p3398` prints jump counts
  for every fleet/target pair in one MCP session (one `find_route` call per process is ~5 s each).
  "jumps" in tick's OUTPOST line is from our border, not from the constructor; real trips can be 10+ jumps.
- **Station upkeep grows.** By 2254 campaign 5's ~70 stations cost 126 energy/month (not 1 each) and
  energy went -52 while minerals piled up unused. Once colonies are pop-capped, extra minerals have
  no sink: stop building mineral stations and sell the mineral surplus for energy.
  `scripts/budget.py <resource>` prints this month's income/expenses by category (same month as the tick), last month's net and what changed.
- `set_fleet_stance aggressive` on the starting fleet. **Every newly built or event-gifted fleet
  defaults to passive and will never engage** — set aggressive after every build.

## Periodic review (every 5 game years)

Read and run [periodic_review.md](periodic_review.md) at game start and every 5 years: council seats (empty =
-25% research / naval capacity / diplomatic weight), governors, empty zone building slots, specializations,
designation + automation, civilians, edict fund, traditions / perks, shortages, factions. Campaign 5 skipped it
for 75 years.

## Victory score (campaign 7 playbook: [playbook_campaign7.md](playbook_campaign7.md))

How the score is built (defines SCORE_*, checked on the campaign 6 final save to 0.1 points - mechanism, not rules):
- base = economy power ×1 + tech power ×0.25 + pops ×0.02 (internal units; = 2 per pop in the UI) + 50 per colony
  (habitats count) + 10 per system; military power 0.
- **Subjects: + half of each subject's own score** (campaign 6: one small subject gave +1,546). The playbook's biggest
  unused lever; `victory_status` shows `subject_points`.
- Federation: + 0.1 × every member's own score (self included); campaign 6 got ~10.5k as a member.
- Crisis kills (SCORE_CRISIS_KILLS 10 per ship) and relics: not confirmed - the 3 Contingency ships we killed (the
  relation's killed_ships) added nothing; the regular #1 had an unexplained +3,000.
- Economy weights = market_price / market_amount: rare strategic (living metal, Zro, dark matter) ×20.
- Fallen Empires are ranked and usually top (emperor 2026-12-03: keep them on, they are a prize - see the playbook).
- Monthly market orders move prices: the playbook's internal-market sizes that do not drift (buy / sell per month):
  energy / minerals / food 42 / 64, CG 21 / 32, alloys 10 / 16, strategic 4 / 6; `set_monthly_trade` warns above them.

## Economy checklist (every tick)

- **Victory economy power = (gross monthly output + monthly market BUYS) × weight**: energy / minerals /
  food ×1, consumer goods ×2, alloys ×4, strategic resources ×10 (rare ×20); research, unity, influence and trade count 0;
  consumption and market SELLS do not subtract (production part verified 2217; the buy part see the MONTHLY
  MARKET BUYS bullet below; `victory_status` → `us.economy_breakdown`, incl. market_buys / market_buy_points). So keep
  foundries / civilian industry fully staffed (refining minerals into alloys is a net score gain), feed
  them with minerals bought with trade (trade itself scores nothing), and never cap foundry jobs except
  to stop an actual mineral stockpile running out. Selling alloys for trade loses score.
- **Pop growth ≈ 0.0025 × pops × (1 − pops/housing) per month** (peer analysis 2225, `growth_levers`): small
  colonies are slow by formula; colonising (+3/month while colonising, +50 score) and housing on big planets
  are the real levers. When a planet hits its district cap, replace a low-value building (commercial zone:
  trade scores 0) with `building_luxury_residence` (+1500 housing, +1500 amenities, **no jobs**). Prefer it
  over Holo-Theatres for amenities: entertainer jobs out-prioritise artisans and empty the factories.

- **Deficit situations end in bankruptcy.** When any resource (including strategic ones such as exotic
  gases consumed by level-2 labs) runs out, the game opens a deficit situation with popups
  (deficit.2xx). Never pick the "we can live with it" option and walk away. Fix the monthly balance at
  once: buy enough on the market and/or remove the consumer. If it escalates to deficit.220
  "Bankruptcy", country_defaulted_effect deletes each military ship with 50% chance, downgrades every
  building and applies a 10-year malus. This happened in campaign 4 (2258) and cost half the fleet.
  Check the monthly balance of every resource in stock each tick, not just the big five.
- Read the real budget when a balance goes negative: `query_gamestate country.0.budget.current_month.expenses`.
  In campaign 4 (2242) the energy drains were: ~1.5 per mining station (69 total), planet buildings
  64, starbases 36, edicts 20 (edict cost scales up over time). Don't build mining stations on
  mineral deposits when minerals are already in surplus; prefer energy and research deposits.
- Energy must never hit 0 (military power collapses). Drains: mining stations (~1.4 each), building
  upkeep, ships. Fix by selling surplus minerals/food/alloys on the market (`run_action market`, currency
  is trade value) and by `set_designation` (e.g. a generator world).
- Unity: leader upkeep = 2 × level unity each (envoys cost nothing — don't dismiss envoys to save
  unity). Dismiss idle paid leaders (`dismiss_leader`), build `building_bureaucratic_1`.
- Don't overbuild districts on low-pop colonies: unfilled jobs still cost upkeep.
- A new colony can't build anything while its pops still work the "Colonist" job (~4 game years in
  campaign 4: every district order is rejected as "no free district slot"). Check
  `list_build_options` each tick and queue districts the moment it opens.
- Strategic resources (exotic gases, rare crystals, volatile motes) can't be bought on the internal
  market until you produce them yourself (before the Galactic Market exists). Level-2 buildings need
  them, so early on build `building_refinery` (unlocked by tech_exotic_gases) or mine a deposit; the
  market buy only opens once you have income.
- Before buying strategic resources for an upgrade, dry-run the upgrade first (`upgrade_building
  … dry_run`): it also needs a tech ("|1 <Tech Name>" in the rejection). Lab 2 needs
  tech_basic_science_lab_2, factory 2 needs tech_luxuries_1; grep the building's `prerequisites`
  in the game's common/buildings to get the tech key.
- District caps (4.x): a resource district's slot takes a specialisation zone (e.g. `zone_minerals`
  via `build_zone`, 1000 minerals). Its building (`building_mining_districts_1` …) raises that
  district's max by +2. Finishing the Expansion tradition tree gives +1 to every planet. Check
  `list_zone_slots` whenever `list_build_options` shows no districts.
- Colonies grow mostly by migration in 4.x; get tech_cloning early in Society.
- Outposts: use `run_action outpost {fleet_id, system_id, dry_run}` (run_action rejects unknown
  parameters). Tools defined directly in server.py (e.g. old `build_outpost`) may silently drop unknown
  arguments such as dry_run and post the real order (cost 52 influence in 2281). `rank_outpost_targets`
  ranks targets by value and includes the game's route check (`reachable`).
- With Interstellar Dominion + expansionist stance an outpost cost only 52 influence (2281).
- Outposts cost influence, which is the real expansion limit (~+4.7/month early on). Spend it on
  outposts first; a "Lacking |1 N" rejection on build_outpost means influence.
- Expand early: colonies (`list_colony_targets` → `colonize`), outposts, upgrade the capital
  (city zone slot 2 needs a level-2 capital), buy strategic resources early (every level-2 building needs them).
- Keep the fleet at the naval cap (`run_action empire_stats`); upgrade fleets after new tech (`upgrade_fleet`).
  Naval cap per ship in 4.x: corvette 5 (= its command-limit size). Ships to add = free cap / 5 per corvette; going
  over cap inflates energy and alloy upkeep (2245: 120/105 cut energy income from +33 to +5.6).
- Unemployment is the silent killer: check `growth_report` civilians every tick and spend stockpiles on job
  buildings, research zones and building upgrades (campaign 6 had ~8000 civilians and 20k idle minerals for decades;
  fixing it took research from 189 to 430/mo). Level-2 buildings consume strategic resources - set up refineries /
  crystal plants or monthly market buys BEFORE mass-upgrading.
- Do NOT switch economic_policy to Civilian to fix a consumer-goods deficit: alloys count x4 in victory score and
  CG only x2 (2302: economy_power fell 2115 -> 1869 for +52 CG/mo) and the policy is then locked for 10 years.
  Fix CG with factory zones / factory_2 upgrades and market buys instead.
- The market is THIN: your own volume moves prices hard. Campaign 6 (2333-2338): dumping alloys/CG and buying
  minerals every month took alloys 9.6 -> 2.6, CG 2.3 -> 0.9 and minerals 0.8 -> 2.0 trade in ~4 years, and the
  trade reserve went 17k -> 0.9k. Keep monthly market trades small, re-check prices (dry_run) every tick, and only
  expand mineral-hungry foundries as far as your own mining (not the market) can feed them.
- MONTHLY MARKET BUYS COUNT AS GROSS INCOME in the victory economy score; sells do not subtract. Verified 2369:
  saved economy_power 6463 vs production-only 5632, gap 831 = the monthly buys (22 crystals x10 + 22 motes x10
  + 250 energy + 150 food = 840 points); cutting a 110 mineral + 150 food buy the year before dropped economy ~190.
  So idle trade value and surplus stockpiles are score: sell surplus (minerals / CG / alloys stock), spend trade on
  the buy with the best points per trade = weight / buy price (2369: CG 1.06, alloys 0.93, energy 0.89, gas 0.85,
  food 0.76, crystals 0.57, motes 0.47, minerals 0.44). Spend the reserve down slowly (it must last to 2500), and
  don't buy and sell the same resource.
  Re-verified campaign 6 (tools session, 2478): 8 saves 2436-2478 match "production + buys" within 25 points
  (2478.09 computed 13,354.7 vs saved 13,352.8). The 2473-78 drop of ~600 was exactly cutting a 60 crystal + 20 gas
  buy (800 points) minus a re-added 400 energy buy. Points per trade change with prices - 2478: CG ~2.9, food ~1.6,
  energy ~1.1, crystals / gas ~0.8, motes ~0.46, minerals ~0.28, alloys ~0.2; always re-price with a market dry_run
  (points per trade = weight / buy unit price). The tally timing was measured at the 2500 tally (next paragraph).
  When to bank vs buy is a judgement call for the emperor, not a rule here.
  MEASURED AT THE CAMPAIGN 6 TALLY (2500.01.01, see retro_campaign6.md): the saved economy_power refreshes monthly
  and lags one month - at any date it equals the budget of the previous month's 1st (gross output + the monthly buys
  executed that day). The tally used the budget executed on (victory_year-1).12.01; November's bigger fill was
  already overwritten. One-off market purchases do not count at all (only monthly orders). A fill on 11.01 pushes
  prices and drains trade, so it weakens the 12.01 fill that counts. Mechanism, not a rule: the buy that scores is the
  one executing on (victory_year-1).12.01; an order posted 11.02-11.30 executes first on 12.01. `final_buy_plan`
  sizes it from whole-order quotes; `economy_power_refresh` shows the refresh log.
  Trade value above its cap (55-60k) is lost, so banking past the cap gains nothing: spend the overflow on things
  that raise production (buildings, districts) rather than on buys that only score in the month they execute.
  BUT only the score at victory_year counts. Monthly buys inflate the interim score and leave nothing behind, so
  mid-game bank the trade (and unity) and put resources into permanent growth (pops, jobs, habitats, traditions /
  perks / colony ascension); switch the big monthly buys (and score-only edicts like farming/capacity subsidies)
  on in the final years. Stockpiles are CAPPED (trade 60,000, consumer goods 25,000 in campaign 6, 2378): once a
  bank hits its cap the extra income is wasted, so then spend the flow (monthly buys) instead.
  Emperor (2399): "low-long-term-cost investments must be made" - when alloys/minerals sit at or near the cap,
  spend them on one-off investments: fleet refits, building upgrades (factory_3/foundry_3/capital add jobs),
  districts, habitat districts. Check strategic upkeep (motes/crystals) afterwards and raise those buys.
  But dry_run the unit price first: in 2403-05 a 45/mo volatile-motes buy at 37.5 trade each (~1700/mo) plus
  crystals/energy/food buys drained trade 31.5k -> 6.7k in 18 months. Cover strategic upkeep with your own
  chemical/crystal plants where possible; keep market buys to what the stock runway actually needs.
  It happened again 2409-11 (trade 24k -> 1.8k): prices drift up as you buy (minerals 3.85, crystals 19 each)
  and buys stop silently when trade runs out. Re-price every buy yearly, keep total buys <= trade income +
  sells, and keep a watchlist `stockpile` guard on trade. Campaign 6, 2373: two subsidy edicts listed at 30 unity cost ~395 unity/mo because edict
  costs scale with sprawl over the admin cap - check the unity balance the year after enabling any edict.
- Adopt traditions as soon as unity allows (`get_traditions` / `adopt_tradition`); pick ascension perks
  when a slot opens; use edicts and policies (`list_edicts`, `list_policies`).
- Budget detail: `query_gamestate country.0.budget.current_month.expenses`.
- **Job caps swing both ways; do the arithmetic before you touch them (campaign 6, 2423-26; reloaded).**
  Artisans and metallurgists turn minerals into CG and alloys (good for the score), but they outgrew mining.
  I capped them, which caused unemployment and a stability slump. Then I lifted the caps and the minerals
  crashed, and repeated that four times. Capped workers also move to the same converter job on another
  planet. Before changing caps, look at `resource_jobs` and the full budget, set caps once for a target net
  (about +50 to +100), and fix supply instead: mining zones in empty habitat mining slots (Akatsuki went from
  6 to 12 miner jobs) and habitat mining districts, which cost alloys, not minerals. Also count big one-off
  spends against the monthly net: one batch of upgrades took minerals from 3000 to 600.
- **Unspent unity is waste.** In the same period 14-21k unity sat idle while food and energy ran short.
  Subsidy edicts (farming, capacity, research) cost 10-30 unity a month.
- **Refuse alien "medicine" (emperor, 2426).** Accepting the machine Fallen Empire's inoculation request
  (fallen_machine_empire.11) later turned into "Incompatible Inoculations": -20% happiness and -10% growth
  for 10 years. Together with "humiliated" (-10%) it pushed 19 planets below 40 stability, and we reloaded.
  Fallen Empire gifts of resources are fine. Treatments applied to our pops are not.

## Growth first (campaign 4 retrospective, docs/retro_campaign4.md)

**4.x pop growth.** Learned from web research in 2224, campaign 5. Colonies mostly grow by migration;
natural growth is roughly capped (~5/month) and then multiplied by growth modifiers. Levers are
growth techs (frontier_health, cloning, eco_simulation…), medical buildings (`building_medical_1`,
healthcare jobs), habitability, and free housing. Watch for negative amenities on new colonies,
which hurt stability and growth. `growth_report` shows growth vs migration per planet.

**Read rejection text carefully:** `Lacking |1 146 |1 Scientific Method` means 146 minerals short;
the trailing name is just the building's tech label, **not** a missing tech. Campaign 5 misread this
as tech-gated and left Earth's lab slots empty for 8 years. Compare against a planet where the same
building shows `ok`.

**4.x research comes from city districts.** Web research in 2206, campaign 5. Researcher jobs come
mainly from the research zone inside the capital's *city district*, and every city district level
adds jobs to it. The capital starts with a large pool of unemployed Civilians: 1592 internal in
campaign 5, against only 100 jobs per research field. So spend minerals on `district_city` on the
capital (500 minerals each) until the civilians are employed; that is the early research lever,
not labs, which are tech-gated. Surplus civilians also emigrate to new colonies, so colonize early.
The first zone of each type on a planet adds 3 building slots. Colonies' city districts have empty `slot_city_01/02` that take
`zone_research` (1000 minerals, no tech needed). That is the next research lever once the capital's
civilians are employed. Check `list_zone_slots` on every colony at each growth check.

**Once civilians are gone, new jobs only re-sort existing pops.** Pops fill specialist jobs before
worker jobs, and 4.x growth is slow and proportional to planet size (roughly pops/400 per month, per a
2238 web search), so extra jobs never "pull" new pops. Check `get_planet {planet_id: "<id>"}` jobs: if
worker jobs (Miner, Technician, Farmer) show `workforce < max_workforce` while researchers are full,
one more `district_city` level (500 minerals) on that planet turns idle worker capacity into
researchers. **Only if that city district already has a `zone_research`** (`list_zone_slots`): city levels
feed jobs into the zones in their slots. Campaign 5 raised New Roanoke's city to level 5 with both city
slots empty, which added nothing until the research zone went in (2248).
Researchers consume consumer goods: filling New Roanoke's new zone took CG from -7 to -32/month
within six months (2250). Line up CG production (factory zone / factory buildings) before adding
research jobs, and re-check CG the tick after any research zone completes. **Never replace a
factory zone to "use up" a CG surplus**: in 2270 swapping two factory zones (CG +16) for research /
unity zones crashed CG to -162/month within a year. Stock hit 0, research fell 20%, and buying CG
back cost 2.8 trade/unit (after selling the surplus at 1.1). A +16 surplus is the right size. That is cheaper than a 1000-mineral zone on a 4-pop colony. Even cheaper: **research
stations** on `d_physics/society/engineering` deposits (100 minerals for +2-3 research each).
Campaign 5 sat at research ~178 from 2229 to 2237 before building them.
**Growth is capped per planet (wiki, 4.6):** each planet's natural growth is logistic and capped at
5.0/month, minus an empire-wide Country Growth Scale penalty. So total growth scales with the number of
planets, not with buildings: more colonies and habitats (tech_habitat_1, voidcraft category, needs
tech_starbase_3; set `engineering_research_policy` to voidcraft to draw it) beat any growth building.
Civilians migrate (10/month per planet) only to planets with free jobs, housing and >=20% habitability.
Colony Ascension (`list_colony_ascension` / `ascend_colony`) boosts designation and cuts sprawl, but tier cap =
perk slots - 2 (first tier needs 3 perks) and cost = empire size x 10 x (1 + 0.6 x tiers taken); in 2259 tier 1
cost 2030 unity. Until the 3rd perk, unity goes to finishing tradition trees (each finished tree = a perk slot).
**A finished habitat is an empty planet: colonize it yourself.** The constructor builds it (1800 days)
and then goes idle. That idle constructor is the signal to run `list_colony_targets` and colonize the
new `pc_habitat` planet. Campaign 5's Sol habitat sat empty from 2284 to 2288. Habitat districts are
`district_hab_energy/science/mining/housing`; they need Voidborne (+2 districts) to have free slots.
**Leaders and building slots are free power; check them every 10 years.** Campaign 5 ran from about 2250 to 2327
with no planet governors (officials via `assign_leader {planet_id}`), an idle commander and nobody on the
council, until the emperor noticed. Every zone (Civilian Industry, generator, mining, farming) has 3 building
slots. The `*_districts_1` buildings boost their district and factory / food-processing buildings add jobs.
`growth_report`'s free-slot estimate said 0 for Earth while the UI showed 12 empty slots, so read
`list_build_options` per zone instead. Use the game's planet automation when the tool exists.
**Once growth works, jobs become the cap: run `growth_report` every few years and read `civilians`.**
In 2308 Earth, Dis and New Roanoke had 3,200 unemployed civilians while food and energy were in deficit.
Add farming / generator districts (270 minerals each) and fill empty zone slots before buying deficits
on the market. Tier-2 buildings (factory_2, research_lab_2, engineering_facility_2) cost 1-2
strategic resources a month in upkeep; secure that income (crystal plant, gas refinery) first.
**Never spend a stockpile to 0 while its income is negative.** In 2284 a habitat took alloys 1503 -> 3 with
alloys at -3/month. A year at 0 pushed the Alloys Shortage situation to stage 2: -30% workforce
empire-wide, -66% ship armor/fire rate, military 1266 -> 577, food -20 -> -61. A deficit situation only
drains 5/month when the *income* is >= 0 (buying on the market keeps the stock up but drains just
1/month). Before a big purchase, fix the income first, and keep >= 12 months of upkeep in stock after
paying. Alloy upkeep comes mostly from ships (over naval cap inflates it) and robot assembly (3.3/month).

**Clone Vats are a trap here (tested 2241-2242, campaign 5):** 500 minerals + 500 food, upkeep
15 food + 2 energy each. Two vats on 4-5-pop colonies added ~+2 and ~+13 internal pops in four
months while food went from -16 to -33/month. They were replaced by hydroponics farms. Don't build
them again without first checking the game's own growth tooltip value.
Colonies whose only jobs are Colonist need a real building (factory, lab) to employ those pops.

Campaign 4 never lost a war, yet sat at rank 11-12 for 80 years with 3 planets, flat pops and ~370
research/month. "Nothing went wrong" is not the goal; growth is. Rules:
- **First 50 years: claim space.** Grab outposts while they are cheap. Research habitability /
  colonization techs early and colonize every planet the game accepts (`list_colony_targets
  {species: all}`). Build habitats as soon as tech_habitat_1 lands; don't wait for spare influence.
  Influence income is the expansion bottleneck, so take Expansion / Diplomacy traditions and the
  Interstellar Dominion perk early.
- **Every resource needs its own source.** Strategic resources come from a refinery or mining station
  before any level-2 building needs them. The market tops up only small shortfalls. Don't dump
  minerals: 20+ lots at once crashed the price from ~1.0 to 0.3 trade per unit.
- **Growth check every 5 game years:** pops, research/month, colonies, rank, empty building slots,
  unemployed pops. If any is flat, find out why before doing anything else. Pop growth stalled for
  8 years unnoticed in campaign 4, because emigration outran growth on the capital.
- **Read the expense side before patching the market (campaign 6, 2415).** `query_gamestate
  country.0.budget.current_month.expenses` showed artisans eating 932 minerals/month for CG that was
  then sold at 0.45 trade while minerals cost 4.0 and farmer jobs sat half empty. Cutting artisan limits
  (`set_job_limit`) and making farmer the favorite job turned minerals -26 -> +290 and food -190 -> -73
  in two months. Ask what each converter job costs versus what its output is worth.
- **Don't hoard.** A stockpile above ~1 year of income means a missing plan. Keep edicts on whenever
  unity allows; bankruptcy silently cancelled all edicts and nobody turned them back on for ~20 years.
- **Do the math before locking choices.** For policies (10-year lock), building replacements and
  upgrades, compare the monthly delta of every resource, including strategic upkeep.
  economic_policy_military traded −70 consumer goods for +7 alloys.
- **Consumer-goods trick:** bureaucrats / politicians eat consumer goods. Replacing a surplus
  Administrative Office or Holo-Theatre with Civilian Industries
  (`build {kind: building, replace_building_id}`) helps on both sides.
- **Verify every order in game state.** After a build, outpost, colonize or merge, check the queue,
  fleet or stockpile. Several tools have reported false success or false failure. Add a `queued`
  watchlist item for anything slow.

## Diplomacy

- New contacts need an envoy: `assign_envoy {leader_id, mission: first_contact, country_id}`; check
  `list_first_contacts`. Claims and most diplomacy require `communications: true`.
- `assign_envoy` refuses an envoy that is already working and names the idle ones; `allow_reassign: true` moves it anyway.
- Get embassies early, then defensive pacts with friendly neighbours (`propose_diplomacy`; dry-run first —
  the result includes the AI acceptance breakdown). Answer incoming proposals (`list_diplomatic_proposals`).
- Use spare envoys on `improve` relations with the strongest neighbour.
- Pacts can lapse silently. A Giroid defensive pact vanished before the 2285 war and was only noticed
  after war was declared. Put every pact you rely on into the watchlist (`check: pact`).
- Independence guarantees offered by strong neighbours are free protection: accept them.

## War doctrine (each line is a lost battle or campaign)

1. **Only attack targets rated 略弱 / 远弱 (weaker / far weaker).** "与我相当" (equal) badly understates the
   real fleet — campaign 3 lost ~15 ships to an "equal" neighbour whose two fleets were 1693 + 1035 vs our 2260.
2. To fortify against a hostile neighbour, `run_action border_map {country_id}` gives the
   chokepoints (`our_exit_systems`) from map-visible data; upgrade those starbases and add gun
   modules. find_route treats hostile and rival borders as closed, so it usually says "unreachable"
   there; use border_map for geography instead.
   Before declaring: scout their fleets (`nearby_fleets`), check `list_country_allies` and
   `list_war_options.likely_joiners` (assume all of them join), and `find_route` to the targets —
   routes through neutral closed borders or rivals' space (always closed) are dead ends.
3. Expansion recipe that works: `claim_system` their outpost systems → declare `wg_conquest` →
   aggressive doomstack disables each starbase (counts as occupied, no armies needed) → watch
   `propose_diplomacy action_offer_peace dry_run` until AI acceptance > 0 → `offer_peace` (status quo).
   Claimed + occupied systems transfer; unclaimed ones go back. Claim cost escalates (70 → 200–350 influence).
4. Early warships are slow (speed ~6.6) and big systems take months to cross. Once a move is
   issued, do not re-issue or recall it: each new order restarts the trip (campaign 4 lost years
   that way). Check `fleet.<id>.movement_manager.coordinate` over time before calling a fleet
   stuck, and research thrusters.
   A single doomstack was usually right in campaigns 1-4 (splitting let the enemy pick off halves, and
   long chases pulled fleets into fortresses); retreated fleets go MIA for months. Split or chase when
   the numbers say each part still wins and the chase ends before the enemy's fortified systems
   (`set_pursuit_leash` keeps it bounded).
5. Move orders issued before the war starts are dropped if the route crosses closed borders — reissue
   them after declaring.
6. Newly recruited armies spawn in orbit as transport fleets (UI "Deploy in orbit"), so they do not
   defend the planet. To garrison, `land_armies` them on your own colony.
   `economic_policy_military` cost ~70 consumer goods/month for ~7 alloys in 2285 and locks policy
   changes for 10 years; check budgets before switching.
7. Invasions: research army techs first, recruit assault armies on several planets in parallel (each
   colony has its own one-at-a-time army queue), `embark_armies`, land everything at once
   (`list_invasion_targets` → `land_armies`). 6 defence armies beat 11 of ours in campaign 1.
   **Transports and escorts (emperor, 2410).** Transports moving through contested space go with a
   warfleet (`set_escort`); armies already landed need no escort. In campaign 6 Transport Fleet 1 waited
   one jump behind the warfleet at Jolderuun; a roaming enemy fleet caught it, one transport died and
   the rest emergency-FTL'd home, MIA for 4 years, so the invasion had no armies. Keep transports in the
   same system as the doomstack (move both with the same orders, transports evasive) and land only
   after the starbase falls with the warfleet in orbit. With "allow surrender" bombardment policy, a
   warfleet orbiting an enemy colony can also force surrender without armies (slow).
   Replaying the loss twice (2410, reloads) showed the mechanics: (a) a fleet in combat with a starbase
   cannot move until the fight ends, so it cannot rescue anyone; (b) EVASIVE transports flee toward a
   jump point when a hostile enters, which can be the enemy's own exit point, where they get caught while
   charging the jump; (c) an enemy fleet passing through only to reach another system ignored transports
   parked PASSIVE at the star ~185 units off its path. So: park transports passive away from the lanes the
   enemy uses, let the warfleet finish its fight, then bring them together. Check positions with
   `fleet.<id>.movement_manager.coordinate` (jump point to system B lies on the edge toward B).
   **Answering a popup by hand resumes the game.** In 2410 a manual answer_event un-paused it and it ran
   8 months unattended while I queued builds. Re-pause after a manual answer_event when you mean to
   stay paused (war_loop does this itself; asked the tools session to make answer_event keep the pause).
   **In wartime watch both sides every step (emperor's order, 2411).** Step 1 month while fleets are in
   contact and run `scripts/war_watch.py` after refresh: our fleets (power, location, ETA, MIA) and every
   enemy warfleet in sight (our fleet/station systems, occupied systems, and their neighbours). Compare
   powers before moving; never leave transports or weak fleets where an enemy stack can reach them.
   **Be proactive, after weighing win/loss (emperor's order, 2411).** Every step, compare powers and give
   each warfleet a purposeful order: destroy (`attack_fleet` follow-and-attack works), intercept, or
   evade; an idle warfleet should have a reason to be idle. Hit what you can beat (2411: skipped Deneb star fortress 5249 vs our 5169
   with a 2.8k enemy fleet at large; took star holds ~2k instead). Group escorts so the escort beats
   the strongest enemy fleet at large (1st+2nd fleets together with the transports, not the 2nd alone).
   **Do the arithmetic before a long-range campaign (emperor, 2418).** Campaign 6's SHS war ran 9
   years for nothing: the front was 39 jumps from home, transports took 5-7 years, armies landed
   without enough HP, and the fortress could not be cracked. Before declaring or sending a force far
   away, write down: arrival dates of fleets and transports (`campaign_plan` if available, else the
   war_loop "arrives" dates), our army HP vs each target colony (aim 1.5-2x; assault armies were ~270 HP
   each), `combat_assessment` with regen for every starbase on the way, hostile fleets on the route,
   and what the peace terms would actually give (status quo keeps only claimed + occupied systems).
   If the numbers don't close, pick a nearer target.
   **Bombard, then land (emperor, 2419).** A warfleet in orbit grinds defenders down steadily
   (Unity 12 armies / 4500 HP -> 10 / 3441 in two years). Park the fleet over the target colony as soon
   as the starbase is down and keep it there until the transports arrive; land when our army HP is
   comfortably above what is left. Also: transports path like civilians and will not route through
   hostile non-empire fleets (drones, sometimes leviathans); clear the route or escort them.
   **Look before you chase (campaign 6, 2416; cost a reload).** `attack_fleet` follows its target
   anywhere. 1st Fleet chased a 2-corvette remnant into Firam, an unscouted system with a starhold:
   kinetic mass drivers shredded our shields while our corvette plasma did x0.25 against its shields;
   18 -> 10 ships, and a fleet locked in combat with a starbase cannot move away (only
   `emergency_retreat` gets it out). Before attacking or chasing, run `combat_assessment
   {our_fleet_id, system_id}` on the destination: starbase level, platforms (Deneb's two platforms did
   most of the damage there), and each side's multipliers vs shields / armor. `military_power` does not
   drop with damage; read hull / armor / shield %. An unseen system is a reason to wait, not to go.
   Cross monster-held systems on passive stance (aggressive fleets attack Placid Leviathans / tiyanki
   stacks and lose), then switch back to aggressive at the front.
8. If losing, take status-quo peace early rather than bleeding systems.
9. **Don't park fleets in frontier systems next to roaming monsters.** In 2283 the roaming amoeba swarm
   (`amoeba_borderless`, 30 ships, ~4600 power) wandered from Yanduz into Dilen. It hit our two
   aggressive-stance fleets parked there (~1580 total): 6 ships lost, both fleets emergency-FTL'd (MIA).
   When `nearby_fleets` shows a roaming monster stronger than a parked fleet within 1–2 jumps, pull the
   fleet back to a defended system.
10. **Clear the monsters at our borders once we can (emperor, 2259).** Hostile fauna in or next to our space
   blocks outposts, makes routes dangerous and may drop loot. In peacetime, when the tick's MONSTERS line lists
   targets, run `hunt_monsters` (dry run first, then `dry_run=false`) rather than hand-picking with
   `nearby_fleets` + `attack_fleet`: it only takes fauna about half our hunter's power, never guardians (Vluur,
   Nomads, ...) or fallen-empire systems, and checks the route. Mind the travel time: a target 1 jump from the
   border was 7 jumps / ~620 days from the 1st Fleet in 2259; the real run stops hunters arriving later than
   `max_travel_days` (180), and a target already hunted shows its hunter's ETA. Tiyanki are passive and migrate,
   so a hunt turns into a chase (2258.11-2259.01 the 1st Fleet followed Tiyanki 187 from Sol to Boeawei after
   only 535 -> 423 damage): stop a chase that leaves our space.

## Reporting

Short, periodic, in Chinese: date, what was done this tick, key numbers (resources, fleet power vs
naval cap), threats, and any tool gap sent to the dev session. Correct your own misreports in the
next message. Save milestones with `run_action save_game {name}` before risky moves (wars) — the save is
for crash recovery, not for undoing outcomes.

## Restarting

`save_game` the old campaign → `exit_to_menu {confirm: true}` → `new_game` (verify difficulty, ironman=no,
player country 0) → pause → opening above → re-arm Monitor and timer.
