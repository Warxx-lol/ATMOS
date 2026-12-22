"""Archive individual model runs from Open-Meteo's public S3 bucket.

Uses `data_run/` (one complete run per directory). The bucket's `data/` tree is
a stitched series of short lead times with no run identity, so it must not be
used to train lead-time dependent corrections. See docs/DATA_SOURCES.md.
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import xarray as xr
from omfiles import OmFileReader

from . import geometry
from .remote import NotAvailable, RangeFile, request

BUCKET = "https://openmeteo.s3.amazonaws.com"
ATTRIBUTION = "Open-Meteo.com (CC BY 4.0) and the originating weather service"

# Observed by cross-checking magnitudes; the files themselves carry no units.
UNITS = {"temperature": "degC", "dew_point": "degC", "relative_humidity": "%", "pressure_msl": "hPa",
         "cloud_cover": "%", "precipitation": "mm", "snowfall_water_equivalent": "mm",
         "wind_direction": "degree", "wind": "m s-1", "cape": "J kg-1",
         "convective_inhibition": "J kg-1", "visibility": "m", "shortwave_radiation": "W m-2",
         "direct_radiation": "W m-2", "diffuse_radiation": "W m-2"}


def unit_of(variable, overrides=None):
    if overrides and variable in overrides:
        return overrides[variable]
    return next(unit for prefix, unit in UNITS.items() if variable.startswith(prefix))


def run_url(model, init):
    return f"{BUCKET}/data_run/{model}/{init:%Y/%m/%d/%H%M}Z"


def raw_path(root, model, init):
    return Path(root) / "raw" / "open_meteo" / model / f"{init:%Y/%m}" / f"{model}_{init:%Y%m%dT%HZ}.nc"


def _parse(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def latest_init(session, model):
    meta = request(session, "GET", f"{BUCKET}/data_run/{model}/latest.json").json()
    return _parse(meta["reference_time"])


def list_runs(session, model, day):
    """Initialisation times available for one UTC day."""
    prefix = f"data_run/{model}/{day:%Y/%m/%d}/"
    body = request(session, "GET", BUCKET, params={
        "list-type": 2, "delimiter": "/", "prefix": prefix}).text
    parts = [p.split("</Prefix>")[0] for p in body.split("<CommonPrefixes><Prefix>")[1:]]
    return [datetime.strptime(p[len(prefix):], "%H%MZ/").replace(
        year=day.year, month=day.month, day=day.day, tzinfo=timezone.utc) for p in parts]


def _open(session, url, block=262_144):
    file = RangeFile(session, url, block)
    return OmFileReader.from_fsspec(file, url), file


def _full(reader):
    return reader.read_array(tuple(slice(None) for _ in reader.shape))


def _read_cells(reader, subset, steps=None):
    tail = () if steps is None else (slice(0, steps),)
    return np.concatenate([reader.read_array(window + tail)[keep]
                           for window, keep in zip(subset.slices, subset.selectors)])


def load_geometry(session, model, spec, bbox, cache_dir):
    """Region cells of a model with the model's own terrain height (cached)."""
    static = f"{BUCKET}/data/{model}/static"
    reader, _ = _open(session, f"{static}/HSURF.om")
    extra = {}
    if spec["geometry"] == "unstructured":
        cache = Path(cache_dir) / f"{model}_coordinates.npz"
        if not cache.exists():
            coords, _ = _open(session, f"{static}/coordinates.om", block=2**20)
            cache.parent.mkdir(parents=True, exist_ok=True)
            np.savez(cache, **{k: _full(coords.get_child_by_name(k))[0] for k in ("lat", "lon")})
        with np.load(cache) as stored:
            extra = {"lat": stored["lat"], "lon": stored["lon"]}
    subset = getattr(geometry, spec["geometry"])(bbox, reader.shape, **extra)
    height = _read_cells(reader, subset)
    return subset, np.where(height <= -999, 0, height)  # -999 marks sea


def align_steps(values, stored, expected, wanted):
    """Put a variable on the run's time axis, starting at initialisation.

    Accumulated and averaged variables have no value at the analysis time and
    are stored one step short, beginning at the SECOND valid time. Confirmed
    against solar geometry (docs/DATA_SOURCES.md); aligning them to the first
    would shift rainfall by an hour.
    """
    if stored == expected:
        return values
    if stored != expected - 1:
        raise ValueError(f"{stored} steps stored, run has {expected}")
    padding = np.full((len(values), 1), np.nan, values.dtype)
    return np.concatenate([padding, values], axis=1)[:, :wanted]


def fetch_run(session, model, spec, bbox, horizon, init, root, workers=6):
    """Download one run for the region. Returns the file path.

    Values stay on the model's native cells: no interpolation, no unit change.
    A run is written only when every requested variable was read. Intermediate
    cycles can be shorter than `horizon` (ICON-EU 03/09/15/21Z: 30 h).
    """
    target = raw_path(root, model, init)
    if target.exists():
        return target
    base = run_url(model, init)
    meta = request(session, "GET", f"{base}/meta.json").json()
    if _parse(meta["reference_time"]) != init:
        raise ValueError(f"{base}: metadata is for run {meta['reference_time']}")
    valid = [_parse(t) for t in meta["valid_times"]]
    steps = sum(t <= init + timedelta(hours=horizon) for t in valid)
    subset, height = load_geometry(session, model, spec, bbox, Path(root) / "static")

    def read(variable):
        with requests.Session() as own:
            reader, file = _open(own, f"{base}/{variable}.om")
            values = _read_cells(reader, subset, min(steps, reader.shape[-1]))
            return variable, align_steps(values, reader.shape[-1], len(valid), steps), file.etag

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(read, spec["variables"]))

    naive = pd.DatetimeIndex(valid[:steps]).tz_localize(None).as_unit("ns")
    data = xr.Dataset(
        {name: (("cell", "valid_time"), values.astype("float32"),
                {"units": unit_of(name, spec.get("units")), "source_etag": etag}) for name, values, etag in results},
        coords={"valid_time": ("valid_time", naive, {"time_zone": "UTC"}),
                "latitude": ("cell", subset.lat), "longitude": ("cell", subset.lon),
                "model_elevation": ("cell", height.astype("float32"), {"units": "m"})},
        attrs={"kind": "model_forecast", "model": model, "model_label": spec["label"],
               "native_resolution_km": spec["resolution_km"],
               "initialization_time": init.isoformat(),
               "source_created_at": meta["created_at"],
               "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "source_url": base, "attribution": ATTRIBUTION,
               "source_crs_wkt": meta.get("crs_wkt", "")})
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".partial")
    data.to_netcdf(partial, encoding={v: {"zlib": True, "complevel": 4} for v in data.data_vars})
    os.replace(partial, target)
    return target
