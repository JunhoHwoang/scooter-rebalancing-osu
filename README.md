# Scooter tracker

Collects Veo Columbus vehicle data every 2 minutes for the ISE 3230 rebalancing project.

- `collect.py` polls Veo's public GBFS feed once and appends every vehicle in Columbus to `data/YYYY-MM-DD.csv.gz`.
- `check.py` reports whether collection has been healthy over the last 24 hours.

Both use only the Python standard library.

## Model and analysis

The rebalancing model and its inputs are in `analysis/`, `model_data/` and `experiments/`. `model_data/README.md` describes every input and how to rebuild it.

| Path | Contents |
|---|---|
| `analysis/load.py` | Loads the raw day files into a DuckDB database |
| `analysis/build_model_data.py` | Derives trips, zones and every model input |
| `model_data/` | Zone-level inputs, the loader `load_inputs.py`, and a data dictionary |
| `analysis/backtest_outliers.py` | The model (`solve()`) and the demand backtest |
| `analysis/sensitivity.py` | The van and demand parameter sweeps |
| `analysis/zone_map.py` | Draws the zone map, `report/figures/zone_map.png` |
| `experiments/surplus_objective/run.py` | The fleet-size and surplus-penalty extensions |

The raw day files are not in this repository. It holds zone-level totals only.

## Set up the VM (once)

Done in the Google Cloud console. Menu names are from memory and may differ slightly.

1. Go to **Compute Engine > VM instances > Create instance**.
2. Fill in:

   | Setting | Value |
   |---|---|
   | Name | `scooter-tracker` |
   | Region | `us-central1` (or `us-east1`, `us-west1`; these are the free-tier regions) |
   | Machine type | E2 series, `e2-micro` |
   | Boot disk | Debian 12, **Standard persistent disk**, 30 GB |
   | Provisioning model | Standard (not Spot) |
   | Firewall | Leave "Allow HTTP" and "Allow HTTPS" unchecked |

3. Click **Create**, then click **SSH** next to the VM to open a terminal in the browser.
4. Use the **Upload file** button in that terminal window to upload `collect.py` and `check.py`. They land in the home folder.
5. In the terminal, move them into place:

   ```bash
   mkdir -p ~/scooter-tracker && mv ~/collect.py ~/check.py ~/scooter-tracker/
   ```

6. Run `crontab -e` (pick nano if asked) and add this line, then save:

   ```
   */2 * * * * cd ~/scooter-tracker && python3 collect.py >> collect.log 2>&1
   ```

7. Wait five minutes and run the daily check below to confirm it started.

Set a budget alert of a few dollars under **Billing > Budgets & alerts**. The VM and disk should fall in the free tier, but the external IP address may be charged.

## Daily check

Click **SSH** next to the VM in the console and run:

```bash
cd ~/scooter-tracker && python3 check.py
```

It ends in `HEALTHY` or a `PROBLEMS:` list. A healthy day is about 720 polls of roughly 2,000 vehicles each.

| Problem reported | What it means | What to do |
|---|---|---|
| collection has stopped | No poll in the last 5 minutes | Look at `tail -20 ~/scooter-tracker/collect.log` and `crontab -l` on the VM |
| gap(s) over 5 minutes | Two or more polls in a row were missed | Note the time; check `collect.log` for errors around it |
| under half the usual vehicles | Veo returned a short feed | Usually a blip on Veo's side; worry if it repeats |
| missing an id, position or number | Veo changed the feed format | Fix `collect.py` quickly; the missing fields can't be recovered later |
| cannot read a file | A day file is damaged | Copy the file off the VM before touching it |
| GB of disk left | Disk is nearly full | Copy data off and free space |

## Get the data

In the SSH terminal, bundle the folder into one file:

```bash
tar -cf ~/data.tar -C ~/scooter-tracker data
```

Then use the **Download file** button in the terminal window and enter `data.tar`. Delete it afterwards with `rm ~/data.tar` so it doesn't use up the disk.

The VM disk holds the only copy. For a nightly backup, create a bucket under **Cloud Storage > Buckets**, give the VM's service account write access to it, and add this cron line on the VM (untested):

```
15 0 * * * gcloud storage rsync ~/scooter-tracker/data gs://YOUR_BUCKET/data
```

Teammates can then download day files from the bucket page without logging in to the VM.

## What is in the data

One row per vehicle per poll. Expect about 48 MB a day, 0.7 GB over two weeks.

| Column | Meaning |
|---|---|
| `last_updated` | Poll time, epoch seconds UTC. Files also roll over at midnight UTC (7 PM Eastern). |
| `bike_id` | Veo's public ID. It changes after every trip. |
| `lat`, `lon` | Position. Parked vehicles drift a few metres between polls. |
| `vehicle_type_id` | Scooter or e-bike; see `data/vehicle_types.json`. |
| `current_range_meters` | Remaining battery range. |
| `is_reserved` | True while the vehicle is rented. |
| `is_disabled` | True when the vehicle is out of service. |
| `pricing_plan_id` | Fare plan; see `data/system_pricing_plans.json`. |
| `number` | The vehicle's own number. It does not change after a trip. |

## Reading trips out of it

Found in a 30-minute test on Nov 12, 2026. These replace the proposal's "disappearing ID means pickup" rule.

- **Pickup:** `is_reserved` flips from false to true. The vehicle stays in the feed during the ride and its position keeps updating.
- **Drop-off:** the reserved `bike_id` disappears and the same `number` reappears as available under a new `bike_id`.
- **Link a trip start to its end** with `number`, not `bike_id`.
- **Ignore stuck reservations:** five vehicles stayed reserved for the whole 30-minute test without moving. They are not trips and not available inventory.
- **Operator moves (Veo's own repositioning):** a rider trip is always flagged reserved and never leaves the feed, so any other change of place is Veo. Seen in two daytime snapshots 45 minutes apart, not yet checked overnight:
  - a `number` vanishes from the feed or appears from nowhere without being reserved (21 new vehicles appeared within about 80 m of each other in one batch);
  - a vehicle moves over 100 m while keeping its `bike_id` and never being reserved;
  - range jumping to full with no move is a battery swap in place, not a move.
- **Keep per-trip data inside the team** and report zone-level totals only; GBFS rotates IDs so that single trips can't be traced.

## Tests

```bash
python3 -m unittest
```
