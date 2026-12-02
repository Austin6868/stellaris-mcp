# Periodic review (every 5 game years, and at start)

Campaign 5 played 75 years without planet governors, council seats, zone buildings or planet automation.
Each item below was missed at least once. Rules come from the official wiki (verified for 4.5/4.6), the
Paradox 4.0 dev diaries #370/#371 and stellaris-build.com/resources (4.3 economy guides). We own only the base
game + Utopia + Horizon Signal, so skip advice that needs Arc Furnaces, Dyson Swarms or Galactic Paragons agendas.

## 1. Council (highest value, check after every leader change)
Empty seats carry big penalties:
- **Head of Research** (scientist): +2% research speed per level. **Empty: -25% research speed.**
- **Minister of Defense** (commander): -2% ship/army/starbase upkeep per level. **Empty: -25% naval capacity.**
- **Minister of State** (official): +2% envoy / relations / first-contact speed per level. **Empty: -25% diplomatic weight.**
- Ruler: +5 edict fund per level.

Keep a council agenda running. An agenda needs 7000 progress (+0.1% per empire-size point over 100); each
councilor adds 10 + level per month. Unity can pay the rest to launch early. It lasts 10 years, then a 30-year
cooldown. "Expand the Council" adds seats.
Tool: `list_council` / `assign_council` (requested 2026-12-02; until it exists, tell the tool session).

## 2. Leaders
- **Governors:** every developed colony gets an official governor (`assign_leader {leader_id, planet_id}`).
  - An official gives about +2% job output per level.
  - A scientist governor on a research world is also fine.
- **Sector governors:** apply to every colony within 4 hyperlanes of the sector capital.
- **Leader cap:** 3 per class by default. Each leader over the cap raises that class's upkeep proportionally;
  upkeep is 2 unity per level per month. Hiring over the cap is still usually worth it for governors.
- **Commanders and scientists:** a commander on every military fleet, a scientist on every science ship.
  Keep one science ship for anomalies and dig sites.
- **Galactic Community:** an official assigned there gives +10% diplomatic weight per level.

## 3. Every colony: buildings, specializations, queue
- **Queue never idle:** a colony builds one item at a time ("always be building").
- **Building slots:**
  - The city district has 6 slots; each specialization (zone) adds 3. Max 21 per colony.
  - Duplicate zone types add no slots.
  - Read `list_build_options {planet_id}` per zone. Don't trust `growth_report`'s free-slot estimate: it said
    0 for Earth while the UI showed 12 empty.
  - Useful fills: `building_*_districts_1` (boosts its district), factory / food processing,
    research labs.
- **Specializations:**
  - The city district takes 2; the second needs a tier II capital. Resource districts take 1 each.
  - Each costs 1000 minerals and takes 1 year.
  - Resource zones need techs: Global Energy Management, Mineral Purification, Food Processing.
- **District cap:** "This Colony can only support N Districts" (Earth 16, Dis 12 in 2327). Past it, grow
  through buildings and zones only.
- **Capital tiers:** need 1000 / 2500 / 5000 pops plus tech. Upgrade as soon as allowed.
- **Stability:** each point above 50 = +0.6% job output; below 50 = -1% per point.
  - Crime matters from 30.
  - Disable unneeded buildings (e.g. Holo-Theatres when amenities are high) to save upkeep.

## 4. Designation and planetary automation
- Set each planet's designation by hand (`set_designation`); automation builds to match it.
- Turn automation on for every planet once the tool exists, but keep building districts and zones yourself:
  automation under-builds districts.
- **Job-automation buildings (4.3+):** limit 1 per planet.
  - They automate a share of matching jobs and cost energy per 100 automated jobs.
  - The 4.3 guide builds the rural ones on every planet.

## 5. Population
- **Civilians** = unemployed. Give them jobs (zone buildings, specializations) or resettle them.
- **Resettling:** costs 100 energy + 10 unity per 100 pops and needs the Allowed Resettlement policy.
- **Small colonies:** growth is negative below ~1000 pops, so seed new colonies by resettling.
- **Migration:** goes to planets with >= 20% habitability, but not from colonies younger than 61 months.

## 6. Empire size, edicts, policies
- **Empire size:** each system +1, colony +20, district +0.5, 100 pops +0.5. Each point over 100 adds
  +0.2% tech and tradition cost and +1% edict cost.
- **Edicts:** unity edicts come out of the edict fund first, so keep it full.
- **Policies:** 10-year cooldown. Review at start, at war, at peace. Allow resettlement.

## 7. Traditions, perks, colony ascension
- Adopt a tradition whenever affordable. Each finished tree = 1 ascension perk slot (max 8).
- **Colony ascension:**
  - Cost = unity x (10 + 6 x tiers already in the empire) x empire size.
  - Each tier gives +10% designation effect and -5% of that planet's empire size.
  - Tier cap = perk slots - 2.

## 8. Resources, market, stations
- **Shortages:** any stockpile at 0 with negative income starts a shortage situation. At 100 progress the
  empire defaults: buildings downgrade and half the navy is disbanded.
- **Storage:** capped at 15k per resource (50k for trade); anything above is lost.
- **Market prices** rise as you buy and recover over time; buy in chunks. Don't sell minerals you will need
  for buildings (campaign 5 sold at 1.2 and bought back at 3.4).
- **Stations:** a mining / research station on every deposit (no pops needed).
- **Starbase cap:** 3 + 1 per 10 systems. Each upgraded starbase over the cap adds +25% to all starbase upkeep.

## 9. Factions, species rights, situations, diplomacy
- **Factions:** approval above 50 gives happiness and unity.
- **Living standards:** higher ones cost consumer goods but give unity or research.
- **Situations:** review with `list_situations`.
- **Galactic Community:** vote and back proposals.

## 10. Fallen Empires (read every FE popup in full)
- FE popups can be **demands**. The machine FE's "Custodian protocol" asked for no new colonies for 10 years;
  campaign 5 clicked "That's not good..." without reading the body, kept colonizing and failed it ("Uh-oh...").
- A failed or refused demand gives that FE about -100 opinion and a punishment casus belli for as long as the
  opinion lasts. Its humiliation war costs all influence, -33% influence and -10% happiness for 10 years, and
  can kill the ruler.
- Before answering any FE popup, read its text via `list_popups`.
- Comply when the cost is small (pausing colonization, giving a few resources).
- Never fight a dormant FE.

## 11. Military and defense
- **Hulls (4.6):**
  - corvette: 5 capacity / 200 hull
  - destroyer: 10 / 1200
  - cruiser: 20 / 2400
  - battleship: 40 / 4800
  - Each of those hull techs gives +10 command limit. Titans need Apocalypse, which we don't own.
- **Against the AI, range wins.**
  - Mid game: carrier or missile cruisers, since the AI rarely brings point defense.
  - Late game: kinetic artillery + torpedo cruisers, or artillery battleships.
- **Designs:** auto-designs follow the Fleet Doctrine, Weapon Preference and Defense Preference policies.
  New designs do NOT refit existing ships; run `upgrade_fleet` at a shipyard after every weapon/armor tech.
- **Capacity:**
  - Naval capacity: going over it raises upkeep by the same percentage.
  - Command limit is 50 base; Galactic Force Projection gives +100.
  - The Minister of Defense seat being empty costs -25% naval capacity.
- **When the AI attacks:** only when it uses >= 50% of its naval capacity and has >= 6 assault armies; it
  attacks a system only when 20% stronger than the fleets there. It is 2-4x more likely to attack when it
  can't expand.
- **Deterrence:** keep the main fleet at least equal to any neighbor's at our chokepoints, behind upgraded
  starbases:
  - FTL Inhibition tech (physics tier 2) puts an inhibitor on every starport+.
  - Gun batteries add weapons and platform slots.
  - Star Fortress needs engineering tier 3, Citadel tier 4.
  - Starbases and platforms repair 5x faster out of combat in 4.6.
- **Wars:**
  - A defender picks its war goal within 1 year.
  - War exhaustion 100% for 24 months lets either side force status quo; status quo keeps occupied claimed
    systems.
  - Defend chokepoints, bleed their ships, retake claimed systems before accepting.

## 12. Endgame
- **Crisis timing:** the end-game year defaults to start + 200 = **2400**; a crisis check runs every 5 years
  after that.
  - Base-game crises: Prethoryn Scourge, Unbidden, Contingency.
  - Prepare by ~2390: full naval capacity, citadels at the borders, stockpiles, artillery/torpedo cruisers.
- **Contingency:** it wakes the Ancient Caretakers FE, which has a 1/3 chance of attacking everyone.
- **FE awakening:** after the end-game year, if any empire passes 70k fleet power.
- War in Heaven, Custodian and Imperium need DLC we don't own.

## 13. Megastructures, terraforming, exploration
- **Mega-Engineering** (rare engineering tier 5) needs Star Fortress + Zero-Point Power + Battleships.
  - It unlocks Ring World, Dyson Sphere, Science Nexus (+100/200/300 research) and Sentry Array.
  - It also gives +3 starbase capacity and +20k storage.
  - Only one multi-stage megastructure can be under construction at a time.
  - Each of our **4 ruined ring-world segments** costs 10,000 alloys and 3600 days to repair, then gives a
    planet with 100% habitability for every species (still has to be colonized).
- **Terraforming:** Terrestrial Sculpting -> Ecological Adaptation (needed for inhabited planets) -> Climate
  Restoration. Gaia worlds need the World Shaper perk.
  - Every 1% habitability below 100 costs +1% upkeep and -0.5% job output and growth.
- **Gateways:** Gateway Activation (rare physics tier 4); a repair costs 6000 energy + 2500 alloys.
- **Anomalies:** 5% per surveyed body. A scientist far below the anomaly's level takes forever, so keep one
  levelled scientist on a science ship for anomalies and dig sites.
- **Relics:** activation costs 3000 unity, with a shared 10-year cooldown.

## 14. Technology and research
- **Draws:** 3 cards per draw. A card shown and not picked is half as likely next time.
  - +1 card from the Science Division tradition, tech_self_aware_logic, or a scientist with Inquisitive /
    Erudite.
- **Research stockpile:** monthly progress = output x speed + min(stockpile, output), so a stockpile can
  double progress. Don't panic about stored research.
- **Research agreements:** +25% speed on techs the partner already has (0.25 influence/month, +0.1 trust).
  Sign one with every partner that will accept.
- **Builder techs to take whenever offered:**
  - genome_mapping (+10% growth)
  - housing_1/2
  - planetary_infrastructure_1/2 and habitat_2/3 (+1 habitat district each)
  - collective_production_methods / resource_processing_algorithms / synthetic_thought_patterns (+2.5% all
    jobs each)
  - neuro_quantum_links (+2.5% specialists)
  - administrative_ai / new_numbers / positronic_implants / sapient_ai (+5% research each)
  - psionic_theory (-5% sprawl from pops)
- **Skip:** tech_synthetic_workers (our robots-minor rule).
- **AI policy:** keep full rights or outlawed; robots in servitude can start a machine uprising.

## 15. Diplomacy, government, species
- **Envoys:** an envoy on improve-relations gives +0.25 opinion/month (x3 with an embassy, cap +150) and is
  locked for 1 year.
- **Trust:** caps at 50 by default, 75 with a non-aggression pact, 100 with a defensive pact.
- **Threat:** colony x8, upgraded starbase x4, system x2. A non-aggression or defensive pact halves it.
- **Useful pacts:** commercial, research and migration pacts need an embassy plus positive opinion or
  >= 20 trust.
- **Pre-FTL civilisations:**
  - An observation post on a pre-FTL world gives +8-10 society research.
  - "Provide Technology" makes them reach FTL as our subject: +50% of their victory score.
  - Uplifting a pre-sapient species: tech_epigenetic_triggers, 3000 society research.
- **Democracy:** 10-year terms with mandates; backing a candidate costs unity. "Embrace faction" (5000
  unity) changes our ethics.
- **Pop growth:** logistic, peaks at half capacity, capped at 5/month per planet.
  - Overcrowding at 1.15x housing stops growth; at 1.25x pops decline.
  - New colonies only send migrants after 61 months.
- **Living standards:** Utopian Abundance (egalitarian) gives +20% happiness and civilians make +0.5 of each
  research and unity, at consumer-goods upkeep 1.0 for every stratum. Worth it once consumer goods are in
  surplus.
- **Horizon Signal:** take the early rewards, refuse the options that change the founder species.
- Enclaves need Leviathans, which we don't own.

## 16. Economy extras and victory score
- **Storage:** 15k per resource (trade 50k), raised by Resource Silos and Mega-Engineering.
- **Trade policy:** default 1 trade value -> 0.5 trade + 0.5 energy. The Mercantile tradition unlocks the
  consumer-goods or unity versions.
- **Market:** prices swing -80% to +400% and return to base over 1800 days. Buy when cheap; monthly orders
  exist in the UI.
- **Strategic resources:**
  - Refinery / Chemical Plant / Crystal Plant: one per planet, +0.1 of the resource per industrial job.
  - Living metal, Zro and dark matter come only from deposits.
- **Victory score (end year 2500):**
  - +50 per colony, +10 per system, +2 per 100 pops
  - +1 per economic power, +0.25 per tech power
  - +50% of each subject's score
  - relics 1000-20000 each
  - **Military power counts 0.**
  - So: more colonies (habitats count), systems, pops, economy and subjects.

## Tool gaps (raise with the tool session)
Done 2026-12-02: council seats + agendas (`list_council`, `assign_council`, `list_agendas`, `set_agenda`),
planet automation (`set_planet_automation`), auto-research (`set_auto_research`), civics (`add_civic`).

Still open (priority order, 2333):
- A. Fallen Empire / diplomatic standing read-out (opinion modifiers, who holds a casus belli on us).
- B. Megastructures beyond habitats + ruined ring-world restoration.
- C. Defense platforms (current tool broken) + starbase defense layout.
- D. Living standards / migration and population controls.
- E. Terraforming orders.
- F. Pre-FTL: observation posts + missions, Provide Technology / guidance, uplift.
- G. Relic activation.
- H. Monthly market orders.
- I. Ship designer.
- J. Sectors + sector governors.
- K. Resettlement.
- L. Factions / elections.
- M. Open/close borders, rivalries, guarantee.

Original list (2327):
1. Council seats and agendas.
2. Planet automation toggle.
3. Sectors and sector governors.
4. Job priorities, disabling buildings.
5. Resettling pops.
6. Factions.
7. Living standards.
8. Monthly market trades.
9. Auto-research.
