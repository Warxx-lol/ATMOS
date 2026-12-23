# ATMOS

Regional weather prediction for Eastern Slovakia (Košice and Prešov regions).

**Status: Phase I, data infrastructure.** ATMOS archives real forecasts from five
numerical models, station measurements and radar. It does not issue forecasts yet.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
createdb atmos                      # PostgreSQL with the PostGIS extension available
export ATMOS_DATABASE_URL=postgresql:///atmos
```

## Use

```bash
python main.py grid                       # 2.5 km grid, region mask, terrain
python main.py check-geometry             # do model cells sit on the right terrain?
python main.py fetch                      # newest run of every model
python main.py fetch --days 90            # backfill everything still online
python main.py stations --days 29         # SHMÚ 1-minute stations, last month
python main.py radar --product pac01      # radar composites (zmax, cappi2km, etop, pac01)
python main.py observations --year 2024 --year 2025
python main.py load                       # into PostgreSQL; safe to repeat
python -m pytest
```

**Start archiving early.** Run `fetch --days 2` and `stations --days 2` on a schedule
(every 3 hours is enough). SHMÚ deletes its data after about 30 days and Open-Meteo
deletes individual runs after about 94; neither can be recovered afterwards. Nothing
schedules this yet. Models and stations need roughly 100 MB per day, each radar product 60-160 MB.

## Layout

| Path | Purpose |
|---|---|
| `config/region.yaml` | region, grid, models and variables, stations |
| `acquisition/` | downloads; raw values on native model cells, never altered |
| `processing/` | grid, unit harmonisation, plausibility checks |
| `database/` | schema and loader |
| `data/` | downloaded data (not in git) |
| `prediction/`, `evaluation/`, `interface/` | later phases, not created yet |

Read [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) before using any data, and
[docs/DECISIONS.md](docs/DECISIONS.md) for why things are built this way.
