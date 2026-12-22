"""Station observations from NOAA Global Hourly (ISD).

History only: the public bucket stops in August 2025. The original CSV is kept
unchanged; parsing happens on read.
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .remote import request

BUCKET = "https://noaa-global-hourly-pds.s3.amazonaws.com"
REJECTED_QC = {"2", "3", "6", "7"}  # ISD: suspect or erroneous


def fetch_year(session, station_id, year, root):
    target = Path(root) / "raw" / "observations" / "isd" / str(year) / f"{station_id}099999.csv"
    if not target.exists():
        body = request(session, "GET", f"{BUCKET}/{year}/{station_id}099999.csv").content
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".partial")
        partial.write_bytes(body)
        os.replace(partial, target)
    return target


def _field(column, value_at, qc_at, scale, missing):
    parts = column.fillna("").str.split(",", expand=True).reindex(columns=range(max(value_at, qc_at) + 1))
    raw = pd.to_numeric(parts[value_at], errors="coerce")
    bad = (raw.abs() == missing) | parts[qc_at].isin(REJECTED_QC)
    return raw.mask(bad) / scale


def relative_humidity(temperature, dew_point):
    """Percent, Magnus formula over water (WMO coefficients)."""
    vapour = lambda t: np.exp(17.62 * t / (243.12 + t))
    return 100 * vapour(dew_point) / vapour(temperature)


def parse(path):
    """Tidy SYNOP reports, UTC. Quality-rejected and missing values become NaN.

    Absence of a precipitation group is left as NaN: it does not prove 0 mm.
    """
    raw = pd.read_csv(path, dtype=str)
    raw = raw[raw["REPORT_TYPE"].str.strip() == "FM-12"]
    empty = pd.Series(np.nan, index=raw.index, dtype=object)
    get = lambda name: raw[name] if name in raw else empty
    out = pd.DataFrame({
        "station_id": raw["STATION"].str[:5],
        "timestamp": pd.to_datetime(raw["DATE"], utc=True),
        "temperature": _field(get("TMP"), 0, 1, 10, 9999),
        "dew_point": _field(get("DEW"), 0, 1, 10, 9999),
        "pressure_msl": _field(get("SLP"), 0, 1, 10, 99999),
        "pressure": _field(get("MA1"), 2, 3, 10, 99999),
        "wind_speed": _field(get("WND"), 3, 4, 10, 9999),
        "wind_direction": _field(get("WND"), 0, 1, 1, 999),
        "wind_gust": _field(get("OC1"), 0, 1, 10, 9999),
        "visibility": _field(get("VIS"), 0, 1, 1, 999999),
    })
    # Up to four precipitation groups, each: period (h), depth, condition, quality.
    for hours in (1, 6, 12, 24):
        out[f"precipitation_{hours}h"] = np.nan
    for group in ("AA1", "AA2", "AA3", "AA4"):
        period = pd.to_numeric(get(group).fillna("").astype(str).str[:2], errors="coerce")
        depth = _field(get(group).astype(object), 1, 3, 10, 9999)
        for hours in (1, 6, 12, 24):
            column = f"precipitation_{hours}h"
            out[column] = out[column].where(out[column].notna(), depth.where(period == hours))
    out["humidity"] = relative_humidity(out["temperature"], out["dew_point"])
    return out.sort_values("timestamp").drop_duplicates(["station_id", "timestamp"], keep="last").reset_index(drop=True)
