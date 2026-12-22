# ATMOS

Regional weather prediction for Eastern Slovakia (Košice and Prešov regions).

**Status: Phase I, data infrastructure.** ATMOS archives real forecasts from four
numerical models and historical station measurements. It does not issue forecasts yet.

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
python main.py observations --year 2024 --year 2025
python main.py load                       # into PostgreSQL; safe to repeat
python -m pytest
```

Run `fetch --days 2` on a schedule (every 3 hours is enough): sources delete
individual runs after about 94 days, and they cannot be recovered afterwards.
Expect roughly 40 MB per day for all four models.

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
