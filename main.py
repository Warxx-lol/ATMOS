"""ATMOS command line. Run `python main.py --help`."""
import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import xarray as xr
import yaml

from acquisition import observations, open_meteo, radar, shmu, terrain
from acquisition.remote import NotAvailable
from database import load
from processing import grid, validation
from processing.harmonise import harmonise

log = logging.getLogger("atmos")
DATABASE = os.environ.get("ATMOS_DATABASE_URL", "postgresql:///atmos")


def provider(spec):
    return shmu if spec.get("provider") == "shmu" else open_meteo


def open_run(path, model, spec):
    """Any archived run, in common names and units."""
    if spec.get("provider") == "shmu":
        return harmonise(shmu.open_run(path, model, spec))
    with xr.open_dataset(path) as data:
        return harmonise(data.load())


def recent_days(count):
    now = datetime.now(timezone.utc)
    return [now - timedelta(days=d) for d in range(count, -1, -1)]


def cmd_grid(config, args):
    data = grid.build(config, args.data)
    target = Path(args.data) / "processed" / "grid.nc"
    target.parent.mkdir(parents=True, exist_ok=True)
    data.to_netcdf(target)
    inside = data["region_mask"].values == 1
    heights = data["elevation"].values[inside]
    log.info("%s: %s cells, %d in region (%.0f km2), terrain %.0f-%.0f m", target, dict(data.sizes),
             inside.sum(), inside.sum() * (data.attrs["spacing_m"] / 1000) ** 2, heights.min(), heights.max())


def cmd_check_geometry(config, args):
    """Model terrain must match the independent DEM if indices map correctly."""
    dem = terrain.load_dem(config["region"]["bbox"], args.data)
    failed = False
    with requests.Session() as session:
        for model, spec in config["models"].items():
            if spec.get("provider") == "shmu":
                path = shmu.fetch_run(session, model, spec, None, config["forecast"]["horizon_hours"],
                                      shmu.latest_init(session, model), args.data)
                run = shmu.open_run(path, model, spec)
                lat, lon, height = (run[c].values for c in ("latitude", "longitude", "model_elevation"))
            else:
                cells, height = open_meteo.load_geometry(
                    session, model, spec, config["region"]["bbox"], Path(args.data) / "static")
                lat, lon = cells.lat, cells.lon
            truth = terrain.mean_elevation(lat, lon, dem, spec["resolution_km"] * 500)
            known = np.isfinite(truth)
            truth, height = truth[known], height[known]
            r = np.corrcoef(truth, height)[0, 1]
            failed |= r < 0.9
            log.info("%-32s %5d cells  terrain correlation %.3f  bias %+.0f m",
                     model, len(height), r, (height - truth).mean())
    return int(failed)


def cmd_fetch(config, args):
    """Archive every run still missing locally over the last --days days."""
    failures = 0
    with requests.Session() as session:
        for model in args.model or config["models"]:
            spec = config["models"][model]
            source = provider(spec)
            try:
                if args.days:
                    runs = [r for day in recent_days(args.days) for r in source.list_runs(session, model, day)]
                else:
                    runs = [source.latest_init(session, model)]
            except (requests.RequestException, NotAvailable) as error:
                log.error("%s: cannot list runs: %s", model, error)
                failures += 1
                continue
            for init in runs:
                try:
                    path = source.fetch_run(session, model, spec, config["region"]["bbox"],
                                            config["forecast"]["horizon_hours"], init, args.data)
                except (requests.RequestException, NotAvailable, ValueError, OSError, RuntimeError) as error:
                    # One bad run (often still uploading) must not stop the archive.
                    log.error("%s %s: %s", model, init, error)
                    failures += 1
                    continue
                problems = validation.check_run(open_run(path, model, spec))
                log.info("%s (%.1f MB) %s", path, path.stat().st_size / 1e6, problems or "ok")
    return int(failures > 0)


def cmd_observations(config, args):
    with requests.Session() as session:
        for year in args.year:
            for station in config["stations"]:
                try:
                    path = observations.fetch_year(session, station["id"], year, args.data)
                    log.info("%s: %d reports", path, len(observations.parse(path)))
                except NotAvailable:
                    log.warning("no ISD file for %s in %d", station["name"], year)


def cmd_stations(config, args):
    """Archive SHMÚ 1-minute station files (kept online for about 30 days)."""
    failures = 0
    with requests.Session() as session:
        for day in recent_days(args.days):
            try:
                new, failed = shmu.fetch_station_day(session, day, args.data)
            except NotAvailable:
                log.warning("%s: no station data online", day.date())
                continue
            failures += failed
            log.info("%s: %d new station files, %d failed", day.date(), new, failed)
    return int(failures > 0)


def cmd_radar(config, args):
    failures = 0
    with requests.Session() as session:
        for day in recent_days(args.days):
            try:
                new, failed = radar.fetch_day(session, args.product, day, args.data)
            except NotAvailable:
                log.warning("%s: no radar data online", day.date())
                continue
            failures += failed
            log.info("%s %s: %d new files, %d failed", args.product, day.date(), new, failed)
    return int(failures > 0)


def cmd_load(config, args):
    root = Path(args.data) / "raw"
    with load.connect(args.database) as connection:
        load.init(connection, config["stations"])
        for path in sorted(root.glob("observations/isd/*/*.csv")):
            frame = validation.flag_observations(observations.parse(path))
            log.info("%s: %d new rows, %d flagged", path, load.load_observations(connection, frame, "noaa_isd"),
                     (frame["qc_flags"].str.len() > 0).sum())
        minute_files = sorted(root.glob("shmu/aws1min/*/*.json.gz"))
        if minute_files:
            minutes = shmu.read_minutes(minute_files, [s["id"] for s in config["stations"]])
            frame = validation.flag_observations(shmu.hourly(minutes))
            log.info("SHMÚ stations: %d new hourly rows, %d flagged",
                     load.load_observations(connection, frame, "shmu_aws"),
                     (frame["qc_flags"].str.len() > 0).sum())
        for model, spec in config["models"].items():
            pattern = ("shmu/aladin/*/*/*.grb" if spec.get("provider") == "shmu"
                       else f"open_meteo/{model}/*/*/*.nc")
            for path in sorted(root.glob(pattern)):
                common = open_run(path, model, spec)
                log.info("%s: %d new rows", path, load.load_run(
                    connection, common, path, config["stations"], validation.check_run(common)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/region.yaml")
    parser.add_argument("--data", default="data")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("grid", help="build the computational grid").set_defaults(run=cmd_grid)
    commands.add_parser("check-geometry", help="verify model geolocation").set_defaults(run=cmd_check_geometry)
    p = commands.add_parser("fetch", help="archive model runs (latest, or a backfill)")
    p.add_argument("--model", action="append")
    p.add_argument("--days", type=int, default=0, help="also archive runs from the last N days")
    p.set_defaults(run=cmd_fetch)
    p = commands.add_parser("observations", help="download historical station reports")
    p.add_argument("--year", type=int, action="append", required=True)
    p.set_defaults(run=cmd_observations)
    p = commands.add_parser("stations", help="archive current SHMÚ station data")
    p.add_argument("--days", type=int, default=1)
    p.set_defaults(run=cmd_stations)
    p = commands.add_parser("radar", help="archive SHMÚ radar composites")
    p.add_argument("--days", type=int, default=0)
    p.add_argument("--product", choices=radar.PRODUCTS, default="zmax")
    p.set_defaults(run=cmd_radar)
    p = commands.add_parser("load", help="load archived files into PostgreSQL")
    p.add_argument("--database", default=DATABASE)
    p.set_defaults(run=cmd_load)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return args.run(yaml.safe_load(Path(args.config).read_text()), args)


if __name__ == "__main__":
    sys.exit(main())
