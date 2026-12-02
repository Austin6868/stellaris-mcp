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

## Tool gaps (raise with the tool session)
1. Council seats and agendas (biggest gap: three empty seats cost -25% each).
2. Planet automation toggle.
3. Sectors and sector governors.
4. Job priorities, disabling buildings.
5. Resettling pops.
6. Factions.
7. Living standards.
8. Monthly market trades.
9. Auto-research.
