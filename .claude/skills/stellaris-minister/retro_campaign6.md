# Campaign 6 retrospective (UNE, Ensign, 2200-2500)

Result at the 2500.01.01 tally: **41,040 points, 4th overall, 2nd among regular empires.**
Buvhondon Consciousness (regular #1) had 64,784. Ranks 1-2 were Fallen Empires.
No victory popup; the game simply continued past 2500.

Final breakdown: economy power 22,520 (x1), tech 1,889 (7,555 x0.25), pops 2,508,
33 colonies 1,650, 44 systems 440, federation share ~12,000.

## Arc

| Period | What happened |
|---|---|
| 2200-2410 | Expansion, Deneb exclave, robots capped at 2 plants (humans first) |
| 2411-2429 | SHS wars (plans 1-9): Mauthula, Nueva Sonora, Deneb star fortress, Unity; SHS destroyed 2429 |
| 2433-2443 | Human Hierarchy war (wg_subjugation): won, HH became our subject; Annawan / Firam worlds ours |
| 2423-2499 | Hiffnar (FE) plan never executed: always "far stronger", intel stuck at 30 |
| 2450-2486 | Contingency crisis: defensive posture, then outposted every freed system nearby (34 -> 44 systems) |
| 2470-2500 | Economy snowball; utopian living standard; trade bank for the final buy |

Score (economy power) history: 8.3k (2413) -> 11.2k (2448) -> 13.4k (2478) -> 16.8k (2496 incl. buys) ->
13.8k base (2499) -> 22.5k at the tally.

## The decisive lesson: how the final tally reads economy power

Measured in this game (economy_power_refresh log + the 2498 experiment):

- The saved `economy_power` refreshes once a month and lags: at any date it equals the budget of the
  **previous** month's 1st (gross output + that month's executed monthly market BUYS).
- **The 2500.01.01 tally used the budget executed on 2499.12.01.** Stored value at 2500.01.17 = 22,520.5 =
  December's budget; November's 42,518 (our big fill) was already gone.
- One-off market purchases do NOT count (tested 2499.12.12: buying 1,000 food left budget_points unchanged).
- Only monthly orders count, at weight (energy/minerals/food 1, CG 2, alloys 4, strategic 10).

What we did: the same mega orders filled on 11.01 (+28.7k pts) and 12.01. The 11.01 fill pushed prices
(energy 0.31 -> 1.05, food 1.33 -> 2.49) and drained trade, so the 12.01 fill - the one that counted -
was only ~+8.7k. **Putting the whole 55k bank into a single 12.01 fill (spread over energy / food / CG /
minerals by final_buy_plan) would very likely have added ~35-40k and beaten Buvhondon (we needed +23.8k
over our 41k).**

Rule for next time: bank trade to its cap; post the final orders between 2499.11.02 and 11.30 so they fill
ONLY on 2499.12.01; size them with `final_buy_plan {budget: all trade}`; do not let them fill on 11.01.

## Other lessons

1. **Our own monthly orders move the galactic market a lot.** Alloy sell 400/mo crashed alloys 5.98 -> 0.87;
   crystal buy 60/mo pushed 5.6 -> 18; CG buy 5,000/mo pushed 1.9 -> 5.6 (one month cost 21-23k trade).
   Keep standing orders small; check `monthly_trade_price_drift`.
2. **Trade policy**: we sat on Consumer Benefits for years while CG was surplus and energy was in deficit.
   Wealth Creation fixed energy -539 -> +370 at equal score (CG x2 vs energy x1).
3. **Do not build next to Fallen Empires** (Kazon 2423 humiliation; Debbux nearly repeated it 2490).
4. **Deneb was an exclave cut off by Hiffnar + Corrupted Caretakers borders.** Ships for Deneb must be built at
   Deneb; a 49-jump detour past a 502k fleet is not a route. Check `find_route` before committing to a front.
5. **Population outran jobs** in the late game (~3,500 unemployed). Habitat districts cost alloys (75) while
   alloys overflowed - use them early. Stations cost 100 minerals each: queue in batches and watch minerals
   (`queued_builds_exceed_stock`).
6. **Score counts production and monthly buys, not stock or military.** Capped resources and the navy add
   nothing; Hiffnar never became attackable, so the late fleet build was mostly wasted alloys.
7. **Trade bank math**: buys before the final month add nothing to the tally; overflow above the 55k cap is
   lost. Spend overflow only on things that raise *production* (buildings, districts), not on buys.

## Tools that made the difference / gaps found this game

Added during campaign 6 (tools session): monthly_trade_price_drift, monthly_trades_run_out,
queued_builds_exceed_stock, over_capacity_cheap, economy_power_refresh, final_buy_plan, find_route hostile
destinations, GC default-abstain handling.
Open: final tally ordering is now known (see above) - `final_buy_plan` / alerts should say "fill on 12.01 only".
