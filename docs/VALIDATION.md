# Checking the water map against real elephants

**Question:** in the dry season, do GPS-collared elephants come near the water on our map?
Elephants rarely go more than about three days without drinking, so if they do not, the
map is missing water.

**Method** (`python scripts/validate_water.py`): for each elephant, June to October, the
share of 3-day periods with a position within 1 km of water. "Chance" is the same share
after sliding its whole track 5 km in eight directions. The method was fixed before the
results were seen, except where marked below.

**Tracks** (public domain, CC0): 15 elephants in Etosha, 2008-2014 (Getz et al. 2018,
doi.org/10.5441/001/1.3nj3qj45) and 14 in Kruger, 2007-2009 (Slotow et al. 2019,
doi.org/10.5441/001/1.403h24q5). One Etosha animal has too few dry-season positions.

## Result, run 2027-01-01

| Water counted | Etosha visits | chance | Kruger visits | chance |
|---|---|---|---|---|
| Marked year-round only (our first rule) | 20% | 4% | 12% | 5% |
| **+ small waterholes with a name (our rule now)** * | **68%** | 14% | **52%** | 31% |
| + all unmarked waterholes | 86% | 22% | 60% | 46% |
| + those marked as drying up | 89% | 54% | 67% | 61% |

\* Thought of after seeing the other rows, so it needs testing somewhere else.

## What it means

1. **Counting only marked waterholes missed most of the water elephants use**, so stress
   came out too high. It looked cautious; the elephants disagreed, and we changed the rule.
2. **Counting everything is not the answer.** With water mapped everywhere, a track gets
   near some by luck. Waterholes with a name beat chance by the most in Kruger (+21
   points, against +14 for all unmarked) and do nearly as well in Etosha (+54, +64).
   We count them up to 1 km²: without that cap, Lakes Natron and Eyasi came in as fresh
   water. The cap changes neither park.
3. **Kruger's rivers look wrong.** The river data calls the Sabie, Crocodile, Olifants and
   Letaba all likely to stop flowing. The 26-river check in the backlog was too kind.

## Limits

- Two parks, one species, 29 animals, tracked 13 to 20 years before the map was made.
- The rule was chosen on these same animals, so these figures flatter it. It needs a
  third place.
- Being within 1 km is not proof of drinking.
- Etosha positions are about 100 minutes apart, so short visits are missed.
- The three-day figure is general knowledge, not taken from these studies.

Print and publish summary shares only, never positions or places animals return to.
