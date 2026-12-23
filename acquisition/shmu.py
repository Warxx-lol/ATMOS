"""SHMÚ open data (CC BY 4.0): ALADIN 4.5 km runs and 1-minute station data.

Everything here is deleted by the server after about 30 days.
Several facts below contradict SHMÚ's metadata; see docs/DATA_SOURCES.md.
"""
import gzip
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote

import eccodes
import numpy as np
import pandas as pd
import requests
import xarray as xr

from .remote import NotAvailable, request

ROOT = "https://opendata.shmu.sk/meteorology"
ALADIN = f"{ROOT}/weather/nwp/aladin/sk/4.5km"
STATIONS = f"{ROOT}/climate/now/data"
MISSING = 9999.0
ATTRIBUTION = "Slovak Hydrometeorological Institute (CC BY 4.0)"


def listing(session, url):
    """File and directory names in an Apache index page."""
    names = re.findall(r'href="([^"?/][^"]*)"', request(session, "GET", url + "/").text)
    return [unquote(n).rstrip("/") for n in names]


def _write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(body)
    os.replace(partial, path)


# --- ALADIN -----------------------------------------------------------------

def list_runs(session, model, day):
    try:
        names = listing(session, f"{ALADIN}/{day:%Y%m%d}")
    except NotAvailable:
        return []
    return [datetime.strptime(f"{day:%Y%m%d}{n}", "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
            for n in names if re.fullmatch(r"\d{4}", n)]


def latest_init(session, model):
    days = [n for n in listing(session, ALADIN) if re.fullmatch(r"\d{8}", n)]
    return list_runs(session, model, datetime.strptime(max(days), "%Y%m%d"))[-1]


def raw_path(root, model, init):
    return Path(root) / "raw" / "shmu" / "aladin" / f"{init:%Y/%m}" / f"{model}_{init:%Y%m%dT%HZ}.grb"


def fetch_run(session, model, spec, bbox, horizon, init, root, workers=4):
    """Store one run as a single GRIB file: the server's hourly files, concatenated."""
    target = raw_path(root, model, init)
    if target.exists():
        return target
    url = f"{ALADIN}/{init:%Y%m%d/%H%M}"
    names = sorted(n for n in listing(session, url) if n.endswith(".grb"))[:horizon + 1]
    if len(names) < horizon + 1:
        raise ValueError(f"{url}: {len(names)} of {horizon + 1} steps published")

    def get(name):
        response = request(session, "GET", f"{url}/{name}")
        if response.content[:4] != b"GRIB" or response.content[-4:] != b"7777":
            raise ValueError(f"{url}/{name}: truncated GRIB")
        return response.content, parsedate_to_datetime(response.headers["Last-Modified"])

    with ThreadPoolExecutor(workers) as pool:
        parts = list(pool.map(get, names))
    provenance = {"source_url": url, "source_created_at": max(p[1] for p in parts).isoformat(),
                  "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _write(target.with_suffix(".json"), json.dumps(provenance).encode())
    _write(target, b"".join(p[0] for p in parts))
    return target


SURFACE = {"2t": "temperature", "10u": "wind_u", "10v": "wind_v", "ugust": "gust_u", "vgust": "gust_v",
           "prmsl": "pressure_msl", "tcc": "cloud_cover", "cape": "cape", "tp": "precipitation",
           "orog": "orography"}


def open_run(path, model, spec):
    """Decode a stored run to ATMOS names and units on native cells."""
    fields, lat, lon = {}, None, None
    with open(path, "rb") as file:
        while (message := eccodes.codes_grib_new_from_file(file)) is not None:
            get = lambda key: eccodes.codes_get(message, key)
            name, level, layer = get("shortName"), get("level"), get("typeOfLevel")
            step = int(str(get("stepRange")).split("-")[-1])
            if layer == "isobaricInhPa":
                key = f"wind_{name}_{level}" if name in "uv" and level in (850, 500) else None
            else:
                key = SURFACE.get(name)
            if key:
                values = eccodes.codes_get_values(message)
                fields.setdefault(key, {})[step] = np.where(values == MISSING, np.nan, values)
            if lat is None:
                lat = eccodes.codes_get_array(message, "latitudes")
                lon = eccodes.codes_get_array(message, "longitudes")
                angle = np.radians(lon - get("LoVInDegrees")) * np.sin(np.radians(get("Latin1InDegrees")))
                init = datetime.strptime(f"{get('dataDate')}{get('dataTime'):04d}", "%Y%m%d%H%M")
            eccodes.codes_release(message)
    height = fields.pop("orography")[0]
    steps = sorted(fields["temperature"])
    empty = np.full(len(lat), np.nan)
    stack = {k: np.stack([v.get(s, empty) for s in steps], axis=1) for k, v in fields.items()}
    # Winds are stored along the grid axes; turn them to true east/north.
    cos, sin = np.cos(angle)[:, None], np.sin(angle)[:, None]
    for suffix in ("", "_850", "_500"):
        u, v = stack[f"wind_u{suffix}"], stack[f"wind_v{suffix}"]
        stack[f"wind_u{suffix}"], stack[f"wind_v{suffix}"] = u * cos + v * sin, v * cos - u * sin
    stack["wind_gust"] = np.hypot(stack.pop("gust_u"), stack.pop("gust_v"))
    stack["wind_gust"][:, 0] = np.nan  # hourly maximum: undefined at the analysis
    stack["temperature"] -= 273.15
    stack["pressure_msl"] /= 100
    stack["cloud_cover"] *= 100
    # Precipitation: hourly amounts in mm, despite the "m" label and SHMÚ's metadata.
    inside = np.isfinite(height) & np.isfinite(stack["temperature"]).all(axis=1)
    provenance = json.loads(Path(path).with_suffix(".json").read_text())
    return xr.Dataset(
        {k: (("cell", "valid_time"), v[inside].astype("float32"), {"units": ""}) for k, v in stack.items()},
        coords={"valid_time": pd.DatetimeIndex([init + timedelta(hours=s) for s in steps]).as_unit("ns"),
                "latitude": ("cell", lat[inside]), "longitude": ("cell", lon[inside]),
                "model_elevation": ("cell", height[inside].astype("float32"))},
        attrs={"kind": "model_forecast", "model": model, "model_label": spec["label"],
               "native_resolution_km": spec["resolution_km"], "attribution": ATTRIBUTION,
               "initialization_time": init.replace(tzinfo=timezone.utc).isoformat(), **provenance})


# --- 1-minute automatic stations ---------------------------------------------

def fetch_station_day(session, day, root, workers=4):
    """Archive all 5-minute station files of a day, gzipped. Returns (new, failed)."""
    folder = Path(root) / "raw" / "shmu" / "aws1min" / f"{day:%Y%m%d}"
    url = f"{STATIONS}/{day:%Y%m%d}"
    wanted = [n for n in listing(session, url) if n.endswith(".json")
              and not (folder / f"{n}.gz").exists()]

    def get(name):
        try:
            body = request(session, "GET", f"{url}/{quote(name)}").content
            json.loads(body)
            _write(folder / f"{name}.gz", gzip.compress(body))
            return True
        except (requests.RequestException, NotAvailable, ValueError):
            return False

    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(get, wanted))
    return sum(done), len(done) - sum(done)


def read_minutes(paths, station_ids):
    """1-minute records for selected stations. Late files repeat and correct earlier ones."""
    wanted, rows = {int(s) for s in station_ids}, []
    for path in sorted(paths):
        with gzip.open(path, "rt", encoding="utf-8") as file:
            rows += [r for r in json.load(file)["data"] if r["ind_kli"] in wanted]
    frame = pd.DataFrame(rows)
    # Labelled "SEC" (CET) by SHMÚ, but the values are UTC.
    frame["minute"] = pd.to_datetime(frame["minuta"], utc=True)
    frame["station_id"] = frame["ind_kli"].astype(str)
    return frame.drop_duplicates(["station_id", "minute"], keep="last").sort_values(["station_id", "minute"])


def hourly(minutes, min_minutes=55):
    """Hourly observations stamped at the END of the hour, as in SYNOP.

    State variables: the minute at the full hour. Wind: 10-minute vector mean
    before the hour. Gust and rain: maximum and sum over the hour, given only
    if at least `min_minutes` minutes were reported.
    """
    m = minutes.copy()
    m["timestamp"] = m["minute"].dt.ceil("h")
    keys = ["station_id", "timestamp"]
    at_hour = m[m["minute"] == m["timestamp"]].set_index(keys)
    out = at_hour[["t", "tlak", "vlh_rel", "dohl"]].rename(
        columns={"t": "temperature", "tlak": "pressure", "vlh_rel": "humidity", "dohl": "visibility"})

    last = m[m["timestamp"] - m["minute"] < pd.Timedelta(minutes=10)]
    angle = np.radians(last["vie_vp_smer"].astype(float))
    speed = last["vie_vp_rych"].astype(float)
    parts = last[keys].assign(u=-speed * np.sin(angle), v=-speed * np.cos(angle),
                              speed=last["vie_pr_rych"].astype(float))
    wind = parts.groupby(keys)[["u", "v", "speed"]].agg(["mean", "count"])
    enough = wind["speed", "count"] >= 8
    out["wind_speed"] = wind["speed", "mean"].where(enough)
    direction = np.degrees(np.arctan2(-wind["u", "mean"], -wind["v", "mean"])) % 360
    out["wind_direction"] = direction.where(enough)

    hour = m.groupby(keys).agg(gust=("vie_max_rych", "max"), gusts=("vie_max_rych", "count"),
                               rain=("zra_uhrn", "sum"), rains=("zra_uhrn", "count"))
    out["wind_gust"] = hour["gust"].where(hour["gusts"] >= min_minutes)
    out["precipitation_1h"] = hour["rain"].where(hour["rains"] >= min_minutes)
    return out.astype(float).reset_index()
