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
| Marked year-round only (our first rule) | 20% | 4% | 17% | 8% |
| **+ small waterholes with a name (our rule now)** * | **68%** | 14% | **54%** | 34% |
| + all unmarked waterholes | 86% | 22% | 61% | 47% |
| + those marked as drying up | 89% | 54% | 67% | 62% |

\* Thought of after seeing the other rows, so it needs testing somewhere else.

## What it means

1. **Counting only marked waterholes missed most of the water elephants use**, so stress
   came out too high. It looked cautious; the elephants disagreed, and we changed the rule.
2. **Counting everything is not the answer.** With water mapped everywhere, a track gets
   near some by luck. Waterholes with a name beat chance by the most in Kruger (+20
   points, against +14 for all unmarked) and do nearly as well in Etosha (+54, +64).
   We count them up to 1 km²: without that cap, Lakes Natron and Eyasi came in as fresh
   water. The cap changes neither park.
3. **River gauges fixed some of Kruger's rivers, but did not improve this check.** The
   lower Sabie and the Crocodile are now year-round. Visits rose from 52% to 54% and
   chance from 31% to 34%. We made the change because flow was measured there, not
   because of the elephants.

## Checking which rivers run dry

GIRES predicts which rivers stop flowing for 30+ days a year. We compared it with African
gauges (GSIM) it was not trained on, 242 of them:

| Gauges | GIRES right | flowing rivers called dry |
|---|---|---|
| It was trained on (352) | 89% | 21% |
| It had not seen (242) | about 70% | about 40% |

So where flow was measured we use the measurement (`scripts/fetch_river_gauges.py`), and
carry it along the same river until the catchment changes by half. Hiding 42 gauges in
turn, the neighbouring gauge was right for 34 and GIRES for 29. Raising GIRES' 50% cut-off
instead only swaps one mistake for the other.

Still wrong or unsure: the Letaba and the Sabie at Skukuza have no usable gauge, and the
Olifants inside Kruger follows a gauge that stopped in 1970. Half the gauges stopped
before the late 1990s. Everywhere else is still the prediction.

## Next test: places the rule has never seen

Written 2027-01-01, before any of these tracks were downloaded. Do not change it after
seeing results; report whatever comes out, for every place.

**Question:** does counting small named waterholes find water elephants really use, or did
it only fit Etosha and Kruger?

**Tracks** (Dryad, CC0): southern Africa (doi.org/10.5061/dryad.5mkkwh7m4), the western
Okavango (doi.org/10.5061/dryad.6hdr7src3) and Gorongosa (doi.org/10.5061/dryad.6v5v88g).

- **Method:** exactly as above. June to October, 3-day periods, 1 km, chance from 5 km
  shifts, and the water rule as merged in `feat/river-gauges`.
- **Left out:** animals with positions in the Etosha or Kruger areas already used, and
  captive elephants before their release.
- **A place is** one study area. The southern Africa set is split if its herds do not
  overlap.
- **It can be judged** with 5 or more animals and 3 or more small named waterholes in
  the area. Otherwise it is reported as "no test".
- **The rule holds in a place** if visits minus chance is higher with small named
  waterholes than with marked ones only.
- **If it fails** in most places that can be judged, we go back to marked ones only,
  outside the parks where it was shown to work.

## Limits

- Two parks, one species, 29 animals, tracked 13 to 20 years before the map was made.
- The rule was chosen on these same animals, so these figures flatter it. It needs a
  third place.
- Being within 1 km is not proof of drinking.
- Etosha positions are about 100 minutes apart, so short visits are missed.
- The three-day figure is general knowledge, not taken from these studies.

Print and publish summary shares only, never positions or places animals return to.
