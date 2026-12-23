# Data sources: what was verified

Checked 2026-12-22/23 by downloading and inspecting real data. "Not verified" means exactly that.

## Summary

| Source | Status | Use |
|---|---|---|
| Open-Meteo S3 bucket | working | model runs (ALADIN, ICON-EU, IFS, GFS) |
| NOAA Global Hourly (ISD) | working, ends 2025-08-24 | historical station observations |
| Copernicus DEM 90 m, Natural Earth | working | terrain, region outline |
| SHMÚ open data (`opendata.shmu.sk`) | working, ~30 days online | station data, ALADIN 4.5 km, radar |
| Open-Meteo Previous Runs API | working, rate limited | multi-year training pairs (Phase III) |
| ALA2E, RUC/ALA1, A-LAEF | **not found** on SHMÚ's open server | none |

## SHMÚ open data

Free, no registration, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (stated in
the server's `README.txt`). Everything below covers roughly the last 30 days only.

**Stations** (`climate/now/data`): ~95 automatic stations, 1-minute values, a file every 5 minutes.
Includes gusts, which NOAA lacks. This is the only source that overlaps the archived model runs.

- **Times are UTC, although the metadata says CET ("SEC").** The radiation-weighted middle
  of 22 December was 10:46; solar noon there is about 10:41 UTC.
- Prešov (11955) is missing. About 30 more stations (11931-11995, some outside the region) report, but the server gives no
  coordinates, so they are archived and not used. **Coordinates for these are needed.**
- Košice airport and Lomnický štít have no visibility; Lomnický štít has no rain gauge.

**ALADIN 4.5 km** (`weather/nwp/aladin`): GRIB2, 4 runs a day, hourly, 72 h (102 h at 00Z),
published 3.1-6.7 h after initialisation (15 runs seen). Terrain correlation 0.987.

- **Rain is hourly in mm.** The metadata says accumulated since the start and the file says metres.
  Values fall between steps, which an accumulation cannot do, and only mm is physically plausible.
- Cells outside Slovakia are blank, so there is no upstream information across the border.
- No 2 m humidity, visibility, solar radiation or snowfall.
- Winds are along grid axes and are rotated to true north on reading (about 3° here).
- Mountain stations sit far above their cell: Lomnický štít 2635 m vs 1858 m.

**Radar** (`weather/radar`): ODIM HDF5 composites every 5 minutes (`zmax`, `cappi2km`, `etop`,
`pac01` = 1 h rain) and volume data from 4 radars. Pixels are about 0.33 x 0.48 km. `pac01` against
station gauges: r = 0.79 (252 pairs, 98 wet), 0.55 with the map mirrored north-south as a control.

## Open-Meteo Previous Runs API

Forecasts by lead time in whole days (`_previous_day1` ...). Samples at Košice returned GFS
temperature for June 2021 (rain was empty) and ECMWF temperature and rain for July 2024. ICON-EU was
empty for June 2023; its real start date was not determined. Together with NOAA observations to
August 2025 this gives more than a year of training pairs. The free API is rate limited
and hit limits during testing.

## Do forecasts and observations line up in time?

Forecasts (+1 to +24 h) were compared with SHMÚ observations shifted by -2 to +2 h, on identical
samples with station bias removed. The error must be smallest at shift 0.

| Model | Pressure error at -1 / **0** / +1 h (hPa) | Result |
|---|---|---|
| ALADIN ČHMÚ | 0.311 / **0.302** / 0.379 | aligned |
| ICON-EU | 0.331 / **0.263** / 0.325 | aligned |
| IFS | 0.515 / **0.455** / 0.480 | aligned |
| ALADIN SHMÚ | 0.319 / **0.304** / 0.348 | aligned |
| GFS (temperature, °C) | 0.973 / 0.867 / **0.819** | archive aligned, model lags |

GFS fits best at +1 h, so the archive was compared with NOAA's original GRIB files: four steps
matched exactly at shift 0 and not at ±1. The lag is an error of GFS itself in this period.

These few December days validate the plumbing. They say nothing reliable about which model is best.

## Model runs: `openmeteo.s3.amazonaws.com/data_run/`

No account needed. Licence CC BY 4.0, attribution required
([licence](https://open-meteo.com/en/licence), [registry](https://registry.opendata.aws/open-meteo/)).

| Model | Spacing | Cells in window | Runs/day | Published after | Oldest run online |
|---|---|---|---|---|---|
| ALADIN Central Europe (**ČHMÚ**) | 2.325 km | 6332 | 4 | 5.1–7.6 h | 2026-09-20 |
| ICON-EU native (DWD) | ~6.5 km | 769 | 8 | 2.8–4.1 h | 2026-10-06 |
| IFS HRES (ECMWF) | ~9 km | 394 | 4 | 5.8–7.1 h | 2026-09-19 |
| GFS (NOAA) | ~13 km | 300 | 4 | 5.4–5.7 h | 2026-09-20 |

All are hourly to 72 h, except ICON-EU 03/09/15/21Z which stop at 30 h.
Runs appear to be kept about 94 days.

Findings that contradict or refine the specification:

- **ICON-D2 (2 km) does not cover Eastern Slovakia.** Its domain ends at 20.34°E; the
  regions span 19.87–22.54°E. ICON-EU is used instead.
- The regular-grid `dwd_icon_eu` and `dwd_icon_d2` feeds stopped on 2026-11-30. Only the
  `_native` versions are updated.
- The ALADIN here is the Czech institute's run, independent of SHMÚ's ALADIN above.
- The bucket also carries ECMWF, ICON-EU and GEFS ensembles, not yet examined.

### Traps, all handled in code

- **Accumulated variables are one step short.** Rain, snow, gusts and radiation (and GFS
  cloud cover) start at +1 h, not at initialisation. Verified against solar geometry:
  correlation is higher with the +1 h alignment for IFS (0.910 vs 0.859), GFS (0.944 vs
  0.898) and ICON (0.976 vs 0.937). ALADIN stores the empty first step (0.927 vs 0.793
  for no shift). Getting this wrong shifts all rainfall by an hour.
- **IFS pressure is in Pa**, the others in hPa. Files carry no units.
- **No coordinates in the files** except native ICON. Derived coordinates were tested by
  comparing model terrain with the DEM: correlation 0.994 (ALADIN), 0.999 (ICON-EU),
  0.971 (IFS), 0.981 (GFS). A deliberately flipped grid gave -0.03.
- CIN is empty where there is no instability. This is normal.
- CIN sign and definition may differ between models; compare before mixing them.

### To watch

GFS solar radiation was far below the other models on overcast days (about 10 vs
55–70 W/m² on 21 December) and in line on 24 December. This looks like thicker cloud in GFS,
not a unit error, but was judged on two days only.

## Observations: NOAA Global Hourly

Hourly SYNOP reports, about 8 360 per station and year, 2024–2025 downloaded (files exist for 2021 and 2023 too).

| Station | Hourly rain | Notes |
|---|---|---|
| 11968 Košice | partial | 7 738 of 13 935 reports |
| 11955 Prešov | none | 12 h and 24 h totals only |
| 11978 Milhostov, 11976 Stropkov-Tisinec, 11952 Poprad | yes | hourly sums match 24 h totals, r ≥ 0.998 |
| 11993 Kamenica n. C. | yes | r = 0.93 |
| 11958 Kojšovská hoľa | partial | 16 % of reports lack temperature, wind and pressure |
| 11933 Štrbské Pleso | yes | **24 h totals unusable**: r = 0.48 with hourly sums, values up to 390 mm |
| 11930 Lomnický štít | none | 2 634 m summit |

Limits:

- **The archive ends on 2025-08-24, individual model runs start in September 2026.** Recent runs
  are verified with SHMÚ stations; this history pairs with the Previous Runs API.
- Gusts are almost never reported (over 99.8 % missing), so gusts cannot be verified with ISD.
- Wind speed is rounded to whole m/s, which limits how small a wind MAE can be measured.
- No stations in Bardejov, Michalovce or Spišská Nová Ves.
- Humidity is derived from temperature and dew point.
