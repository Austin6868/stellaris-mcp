# Playbook for campaign 7 (from the campaign 6 retro + web research, 2026-12-03)

Sources: retro_campaign6.md; Stellaris wiki Empire#Victory_score (verified 4.6); gamerofpassion 4.6 guides
(beginner, energy credits/market, buildings, habitats, strategic resources, fleet composition); switchbladegaming
first-50-years (4.4); Paradox 4.0 page and dev diaries 369-371; Steam threads (mostly pre-4.0, marked). Game-file
checks were done against the local 4.6 install where noted. These are judgment aids, not rigid rules.

## 1. What the score actually rewards (wiki 4.6 + our measurements)

| Component | Value | Note |
|---|---|---|
| Economy power | x1 | monthly gross income, weights: energy/minerals/food 1, CG 2, alloys 4, common strategic 10, **rare strategic 20**, nanites 0, trade 0; monthly market BUYS count (our test), one-off buys do not |
| Subjects | **+50% of each subject's score** | biggest lever we under-used |
| Federation | +10% of each other member's score | campaign 6 got ~12k this way as an associate |
| Colonies / systems | 50 / 10 each | habitats count as colonies |
| Crisis ships killed | **+10 each** | campaign 6's idle fleet earned 0 |
| Relics | "large" each | needs relic sources |
| Tech | 60 + 0.25 per tech level over 60 | small |
| Military power | 0 | fleet size itself is worthless for score |

- Fallen Empires count and usually rank top. **Emperor 2026-12-03: keep FEs on - "this fat prize must not be passed
  up".** An FE is the richest target on the map: conquering its worlds moves its pops/colonies to us, and a subdued FE
  as a subject would pay 50% of its ~60k score. Plan from mid-game: intel on the nearest FE, Galactic Contender perk,
  fleet sized to beat it once it awakens and decays (wg_end_threat_ae vs an awakened FE). Check in the war-goal list
  whether a subjugation-type goal exists against an FE before assuming it.
- If a crisis is active at the victory year, the victory is delayed until it is defeated (gamerempire, 2023).
- Final tally reads the budget executed on (victory year - 1).12.01: post final buys 11.02-11.30, fill once, remove.
- Tools session check (campaign 6 final save, 2500.02): our 41,054.5 = base 29,017.1 + 0.5 x subject's score 3,093.1
  + federation 10,490.9 exactly. Tech counts as tech power x 0.25 (defines SCORE_TECH_POWER; matched every empire to 0.2
  points since 2212), pops x 0.02 in internal units (= the wiki's 2 per pop). Rare strategic x20 = market_price /
  market_amount (100 / 5), now in the tools. Crisis kills are unconfirmed: our 3 Contingency kills added nothing.

## 2. Opening (2200-2250)

- Day 1: one tech per field; 2nd science ship + 2nd construction ship at once; keep corvettes docked.
- Traditions: Discovery, then Expansion; finish one tree before starting the next (cost rises per tree and with size).
- Outposts: chokepoints first, then fill gaps inside our borders; spend early influence on outposts, not pacts.
- Colonize planets with >= 60% habitability, even 2 jumps further; resettle pops from the capital into new colonies
  (4.0 removed the small-colony growth floor). Designate every colony by ~year 40.
- If alloys go negative around year 40, pause outposts and add mining.
- Plan early which neighbour to take: weak neighbours are future subjects (score) and land.

## 3. Economy (4.x)

- **Market**: each base amount traded moves the price ~1%; band 20%-500% of base; the internal market moves 2x and
  recovers 3x slower (~15 years from an extreme). Safe monthly sizes (internal market, derived by gamerofpassion):
  energy/minerals/food buy 42 / sell 64, CG 21/32, alloys 10/16, strategic 4/6. Use the market only as a balancer;
  fix deficits with jobs. Join/form the Galactic Market (half the price move, 3x faster recovery). Fee cuts:
  Insider Trading, Market Nexus, Galactic Stock Exchange, Trader Proxy Office.
- **Trade policy** per 100 trade: Wealth Creation 50 trade + 50 energy; Consumer Benefits 50 + 25 CG;
  Marketplace of Ideas 50 + 12.5 unity. Equal score for WC vs CB; pick by the real deficit (10-year lock).
- **Caps** (energy 25-30k, materials 15-20k, trade 50-55k): a capped stockpile is dead capital. Turn it into
  production: districts, zones, building upgrades, habitats (alloy sink; +50 score each when colonized).
- **Jobs**: pops fill ruler > specialist > worker; new specialist jobs pull workers off basic production. Open them
  when basics can spare workers. Civilians (unemployed) -> Civil Education academies turn them into research.
  Luxury Residences over Holo-Theatres; resource boosters only on planets with ~400+ jobs of that type; disable
  unstaffed job buildings. Second urban zone slot needs Planetary Administration (1000 pops).
- **Empire size**: tech/tradition cost +0.2% per point over 100 (colony 20, system 1, district 0.5, pop 0.005).
- **Strategic resources**: exotic gases first (tier-2 research buildings need them); refineries break even only at
  ~600 industrial jobs; don't upgrade buildings you can't supply. Rare strategic income scores x20.
- Colony ascension: cost = size x 10 x (1 + 0.6 x tiers taken); only on the biggest worlds.

## 4. War, crisis, Fallen Empires

- **Subjects**: subjugate weak neighbours (each gives 50% of its score, and votes with us in the GC). Against big or
  allied targets: conquest wars first until small, then subjugate. Specialist subjects need Overlord (we lack it).
- **Crisis**: hunt crisis ships for +10 each; destroy hubs/core with a real fleet; support the GC crisis focus.
- **Fallen Empires**: never build next to them; fight only an awakened FE after decadence (jobs -66%, weapons and
  hull -25%) with the end-threat war goal (wg_end_threat_ae) and the Galactic Contender perk (+33% damage vs FEs).
- **Fleet (4.6 guide)**: corvettes early; then cruisers/battleships; late one fleet type, kinetic artillery +
  neutron/long-range, 1-2 titans per fleet (area damage vs corvette swarms). Range wins vs AI; PD only vs missiles/
  strike craft. Keep the navy as large as the score plan needs (crisis kills, wars for subjects), not bigger.
- **Galactic Community**: support the Galactic Market and the crisis focus; back free bonuses; oppose rivals'
  agendas. Custodian / Galactic Defense Force need Nemesis (we lack it).

## 5. Campaign 6 numbers to beat

41,040 at 2500 (economy 22.5k, federation ~12k). Regular #1 had 64.8k. Levers we did not use: subjects (+50% each),
crisis kills, a single well-timed final buy (~35-40k), more colonies/habitats, rare strategic income.
