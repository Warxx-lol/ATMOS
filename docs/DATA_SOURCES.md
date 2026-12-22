# Data sources: what was verified

Checked 2026-12-22 by downloading and inspecting real data. "Not verified" means exactly that.

## Summary

| Source | Status | Use |
|---|---|---|
| Open-Meteo S3 bucket | working | model runs (ALADIN, ICON-EU, IFS, GFS) |
| NOAA Global Hourly (ISD) | working, ends 2025-08-24 | historical station observations |
| Copernicus DEM 90 m, Natural Earth | working | terrain, region outline |
| SHMÚ open data (`opendata.shmu.sk`) | **not verified**: blocked by the development network | stations, ALADIN, radar |
| Open-Meteo JSON APIs | **not verified**: blocked by the development network | not needed so far |
| Radar | **not verified** (depends on SHMÚ) | Phase IV |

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
- The ALADIN here is the Czech institute's run, not SHMÚ's ALADIN or ALA2E.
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

- **The archive ends on 2025-08-24, model runs start in September 2026. They do not
  overlap**, so no forecast can be verified yet. SHMÚ observations are needed for this.
- Gusts are almost never reported (over 99.8 % missing), so gusts cannot be verified with ISD.
- Wind speed is rounded to whole m/s, which limits how small a wind MAE can be measured.
- No stations in Bardejov, Michalovce or Spišská Nová Ves.
- Humidity is derived from temperature and dew point.
