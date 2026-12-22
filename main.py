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

from acquisition import observations, open_meteo, terrain
from acquisition.remote import NotAvailable
from database import load
from processing import grid, validation
from processing.harmonise import harmonise

log = logging.getLogger("atmos")
DATABASE = os.environ.get("ATMOS_DATABASE_URL", "postgresql:///atmos")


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
            cells, height = open_meteo.load_geometry(
                session, model, spec, config["region"]["bbox"], Path(args.data) / "static")
            truth = terrain.mean_elevation(cells.lat, cells.lon, dem, spec["resolution_km"] * 500)
            r = np.corrcoef(truth, height)[0, 1]
            failed |= r < 0.9
            log.info("%-32s %5d cells  terrain correlation %.3f  bias %+.0f m",
                     model, len(height), r, (height - truth).mean())
    return int(failed)


def cmd_fetch(config, args):
    """Archive every run still missing locally over the last --days days."""
    failures = 0
    now = datetime.now(timezone.utc)
    with requests.Session() as session:
        for model in args.model or config["models"]:
            spec = config["models"][model]
            try:
                if args.days:
                    runs = [r for d in range(args.days, -1, -1)
                            for r in open_meteo.list_runs(session, model, now - timedelta(days=d))]
                else:
                    runs = [open_meteo.latest_init(session, model)]
            except (requests.RequestException, NotAvailable) as error:
                log.error("%s: cannot list runs: %s", model, error)
                failures += 1
                continue
            for init in runs:
                try:
                    path = open_meteo.fetch_run(session, model, spec, config["region"]["bbox"],
                                                config["forecast"]["horizon_hours"], init, args.data)
                except (requests.RequestException, NotAvailable, ValueError, OSError, RuntimeError) as error:
                    # One bad run (often still uploading) must not stop the archive.
                    log.error("%s %s: %s", model, init, error)
                    failures += 1
                    continue
                with xr.open_dataset(path) as data:
                    problems = validation.check_run(harmonise(data))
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


def cmd_load(config, args):
    root = Path(args.data) / "raw"
    with load.connect(args.database) as connection:
        load.init(connection, config["stations"])
        for path in sorted(root.glob("observations/isd/*/*.csv")):
            frame = validation.flag_observations(observations.parse(path))
            log.info("%s: %d new rows, %d flagged", path, load.load_observations(connection, frame, "noaa_isd"),
                     (frame["qc_flags"].str.len() > 0).sum())
        for path in sorted(root.glob("open_meteo/*/*/*/*.nc")):
            with xr.open_dataset(path) as data:
                common = harmonise(data)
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
    p = commands.add_parser("load", help="load archived files into PostgreSQL")
    p.add_argument("--database", default=DATABASE)
    p.set_defaults(run=cmd_load)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return args.run(yaml.safe_load(Path(args.config).read_text()), args)


if __name__ == "__main__":
    sys.exit(main())
