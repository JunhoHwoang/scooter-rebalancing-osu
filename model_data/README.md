# Model inputs

Zone-level inputs for the rebalancing MILP in the project proposal, built from the Veo polls of Nov 12 to Nov 27, 2026 (10,755 polls, 21.5 million rows). `analysis/build_model_data.py` writes every file here except `load_inputs.py`.

The model targets full-day imbalance: `d(i)` is the stock a zone needs at 04:00 to get through the whole service day. The proposal's morning-rush demand is kept as `d_am`.

```python
from load_inputs import load
data = load()                                    # typical class day, full-day demand
data = load(day="2026-11-19")                    # that day's starting inventory
data = load(demand="day_mean")                   # mean demand, not the worst class day
data = load(day="2026-11-14", demand="actual")   # the home game: its inventory and what it needed
```

`load()` returns plain dicts keyed by zone, or by `(i, j)` for arcs. Node 0 is the depot and zones are numbered from 1, north to south.

## Files

| File | Rows | Contents |
|---|---|---|
| `zones.csv` | 40 | One row per zone: centre, typical class-day inventory and demand, capacity, residence flag. |
| `scenarios.csv` | 600 | One row per day and zone for Nov 13 to Nov 27, with `day_type` of `class`, `gameday`, `weekend` or `break`. |
| `travel_time.csv` | 1,681 | Every ordered pair of nodes, depot included: road distance in km and drive time in minutes. |
| `zone_hour_flows.csv` | 960 | Class-day mean pickups, drop-offs and available vehicles per zone and local hour, for building other time windows. |
| `params.json` | | Fare, assumed van parameters, depot, and the definitions used in the build. |

## Proposal symbols

| Symbol | Meaning | Source | Where |
|---|---|---|---|
| `s0(i)` | Starting inventory | Measured: rentable vehicles in the zone at the 04:00 poll | `zones.csv` `s0` (median class day), `scenarios.csv` `s0` (each day) |
| `d(i)` | Full-day demand | Measured: the most stock the zone needed over a service day, across the eight class days | `zones.csv` `d` |
| `cap(i)` | Parking capacity | Proxy: the most vehicles ever parked in the zone at once on a class day | `zones.csv` `cap` |
| `m(i)` | Minimum stock at residence zones | Assumed: morning pickups `d_am` rounded up, zero elsewhere | `zones.csv` `m`, `is_residence` |
| `t(i,j)` | Drive time | Computed: straight-line distance times 1.4, at 25 km/h | `travel_time.csv` |
| `f` | Fare per trip | Measured: $1 unlock plus $0.39 a minute over campus class-day trips | `params.json` |
| `K`, `Q`, `L`, handling time, `γ` | Vans, van capacity, shift length, minutes per vehicle, overflow penalty | Assumed | `params.json` `assumed` |

## How demand is measured

A service day runs from 04:00 to 04:00. Within it, each pickup in a zone takes one vehicle out and each drop-off puts one back. The stock requirement is the deepest point that running total reaches: the number of vehicles the zone must hold at 04:00 so that no pickup that happened would have found it empty. A zone with 30 pickups and 30 drop-offs can need 2 vehicles or 20, depending on which come first.

`scenarios.csv` has that figure for every day and zone as `day_required_stock`. `zones.csv` summarises the eight class days: `d` is the largest and `d_mean` the average.

## Columns

`zones.csv`:

- `zone`, `lat`, `lon`: zone number and centre. `near` is the closest named campus building within 250 m, if any.
- `s0`, `s0_mean`, `s0_min`, `s0_max`: rentable vehicles at 04:00 across the eight class days. `ebike_share` is the e-bike fraction of that stock.
- `d`, `d_mean`: full-day stock requirement, worst class day and mean. `day_pickups` is the mean number of pickups over the service day.
- `d_am`: mean pickups from 07:00 to 11:00, scaled up for time the zone was empty. `am_pickups` is the same count without the scaling and `am_dropoffs` the morning drop-offs.
- `am_required_stock`, `am_required_stock_max`: the stock requirement for the morning window alone (mean and worst class day).
- `am_stockout_share`: fraction of morning polls with no rentable vehicle in the zone.
- `cap`, `is_residence`, `m`, `residence_halls`: capacity proxy, residence flag, minimum stock, and the halls that put the zone in the residence set.

`scenarios.csv` has the per-day versions: `s0`, `s0_ebike`, `unrentable` (parked but disabled or at zero range), the morning columns `am_pickups`, `am_dropoffs`, `am_required_stock`, `am_stockout_share`, and the full-day `day_pickups`, `day_dropoffs`, `day_required_stock`.

## How the numbers were made

1. Each vehicle is followed by its stable `number`. A trip is a run of polls with `is_reserved` true that ends when the vehicle's `bike_id` changes. The origin is the last position before the run and the destination is the first position under the new `bike_id`.
2. Three kinds of record are dropped: reservations longer than 120 minutes (stuck vehicles), unlocks that ended within 2 minutes and 30 m of where they started, and positions outside the Columbus area.
3. Campus is the box from 39.990 to 40.010 north and 83.035 to 83.000 west. That runs from King Avenue to just past Lane Avenue, and from the river-side fields to a few blocks east of High Street.
4. Zones are the 40 k-means clusters of the campus origins and destinations of all trips. The seed is fixed, so a rebuild gives the same zones. A point belongs to the zone with the nearest centre.
5. A vehicle counts as rentable when it is not reserved, not disabled, and has a range above zero. No vehicle at zero range was rented in 650 vehicle-hours on campus.
6. Class days are Nov 13, 16 to 20, 23 and 24. Nov 14 was a home football game and Nov 25 to 27 was Thanksgiving break. Nov 12 is left out because collection began at 16:02.
7. A zone is a residence zone when an OpenStreetMap building tagged as a dormitory falls in it. OpenStreetMap tags 28 halls in the box and misses some, so check the list.
8. The depot is at 39.9559, -82.9453, where about 44 vehicles sit around the clock at zero range. It is 21 to 31 minutes from the zones at the assumed speed.

## The home game and Thanksgiving break

Neither feeds `d`. Both stay in `scenarios.csv` as their own day types.

`analysis/backtest_outliers.py` tested this with the model exactly as the proposal states it. For each class day it estimated demand from the other days, solved the model from that day's real 04:00 inventory, and counted the vehicles short against what the day went on to need. Totals over the eight class days:

| Demand estimated from | Vehicles short | Worst single day |
|---|---|---|
| No rebalancing | 7 | 3 |
| Class days, max | 1 | 1 |
| Class days and break, max | 1 | 1 |
| Class days, mean | 11 | 4 |
| Class days and break, mean | 12 | 4 |
| Class days and game day, mean | 14 | 6 |
| Class days and game day, max | 21 | 8 |
| That day's own demand, known in advance | 0 | 0 |

- The game day makes a max-based estimate worse than doing nothing. Its stadium-side zone needed 137 vehicles against a class-day high of 29, so the model sends vehicles there every day.
- The break days change nothing under the max. They needed 21 to 83 vehicles campus-wide against 104 to 178 on class days.
- A mean-based estimate is worse than doing nothing. The objective lets the model draw a zone down to its planned demand at no cost, and a zone often needs more than its mean.
- The game day is the one instance with a real shortfall. From Veo's actual inventory that morning, with 173 vehicles already at the stadium-side zone, campus was 22 vehicles short, and the model closes that. From a typical class-day inventory it is 95 short, and two vans bring that down to 39.

## What to know before modelling

- Class days are close to balanced. Starting from each day's real inventory, campus was 0 to 3 vehicles short per class day, 7 in total over eight days. Veo keeps about 620 rentable vehicles on campus against a full-day requirement of 104 to 178.
- `d` is the worst class day, which is cautious. With the typical inventory it leaves seven zones short by 12 vehicles in total, $41.28 in fares. With `d_mean` no zone is short.
- The proposal's objective has no cost for moving or driving, so the optimal fare loss is unique but the plan is not. On the typical class day 12 moves are enough and the solver returned a plan with 47.
- Van capacity per visit is what limits the game day. A van visits a zone once and can unload at most `Q` vehicles there, so `analysis/sensitivity.py` shows the shortfall falling with more vans or larger vans and not with a longer shift.
- The morning rush does not bind. A typical class day has 94 pickups from 07:00 to 11:00, and starting stock fell short of the morning requirement in 2 of 320 zone-days.
- Observed pickups are a floor, because they cannot show riders who found a zone empty. Zones had no rentable vehicle in 0.9% of morning polls, so the gap is small.
- There is one game day in the data. Treat its numbers as an example and add later home games as they are collected.
- Vehicles are treated as one type. About 42% of campus stock is e-bikes and 58% scooters.
- Nov 27 is a partial day. Its file stops at 14:32 local time, so its full-day columns are incomplete.
- Trip-level data stays in `data/derived/`, which git ignores. This folder holds zone totals only.

## Rebuild

```bash
python analysis/load.py ~/Downloads        # folder holding the day files
python analysis/build_model_data.py        # add --zones 12 for a smaller instance
python analysis/backtest_outliers.py       # about four minutes; needs gurobipy and a licence
python analysis/sensitivity.py             # about two minutes; writes analysis/sensitivity_results.csv
python analysis/zone_map.py                # writes report/figures/zone_map.png; needs matplotlib and pillow
```

The first two need `duckdb` and `numpy`. `load_inputs.py` needs only the standard library.
