"""Checks applied to raw data. They report or flag; they never alter values."""
import numpy as np
import pandas as pd

# Generous physical limits for the region, valley floor to 2 634 m summits.
LIMITS = {
    "temperature": (-45, 45), "dew_point": (-60, 32), "relative_humidity": (0, 105),
    "humidity": (0, 105), "pressure_msl": (940, 1070), "pressure": (650, 1060),
    "cloud_cover": (0, 100.5), "precipitation": (-0.01, 150), "snowfall_water_equivalent": (-0.01, 100),
    "wind_direction": (0, 360), "wind_speed": (0, 75), "wind_gust": (0, 95),
    "wind_u": (-110, 110), "wind_v": (-110, 110), "cape": (-0.5, 8000),
    "convective_inhibition": (-3000, 3000), "visibility": (0, 200_000),
    "shortwave_radiation": (-1, 1300), "direct_radiation": (-1, 1300), "diffuse_radiation": (-1, 1300)}


def limits(name):
    return next((bounds for prefix, bounds in LIMITS.items() if name.startswith(prefix)), None)


def check_run(data):
    """Return a list of problems found in one harmonised model run."""
    problems = []
    times = pd.DatetimeIndex(data["valid_time"].values)
    init = pd.Timestamp(data.attrs["initialization_time"]).tz_localize(None)
    if times[0] != init:
        problems.append(f"first valid time {times[0]} is not the initialisation {init}")
    if not (np.diff(times) == np.timedelta64(1, "h")).all():
        problems.append("time axis is not hourly")
    for name in data.data_vars:
        values = data[name].values
        # Accumulations, gusts and radiation have no value at the analysis time.
        missing = np.isnan(values[:, 1:]).mean()
        # CIN is undefined where there is no instability to inhibit.
        if missing and name != "convective_inhibition":
            problems.append(f"{name}: {missing:.1%} missing")
        bounds = limits(name)
        if bounds is None:
            raise KeyError(f"no plausibility limits defined for {name}")
        low, high = bounds
        with np.errstate(invalid="ignore"):
            outside = ((values < low) | (values > high)).sum()
        if outside:
            problems.append(f"{name}: {outside} values outside [{low}, {high}]")
    return problems


def flag_observations(frame, max_hourly_jump=12.0):
    """Add `qc_flags`: names of columns that look wrong on each row."""
    frame = frame.sort_values(["station_id", "timestamp"]).reset_index(drop=True)
    flags = [[] for _ in range(len(frame))]
    for name in frame.columns:
        bounds = limits(name)
        if bounds:
            for i in np.where((frame[name] < bounds[0]) | (frame[name] > bounds[1]))[0]:
                flags[i].append(f"{name}:range")
    group = frame.groupby("station_id")
    hours = group["timestamp"].diff().dt.total_seconds() / 3600
    jump = group["temperature"].diff().abs()
    for i in np.where((hours <= 1) & (jump > max_hourly_jump))[0]:
        flags[i].append("temperature:jump")
    return frame.assign(qc_flags=flags)
