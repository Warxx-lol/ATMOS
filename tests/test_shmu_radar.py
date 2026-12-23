import gzip
import json

import h5py
import numpy as np
import pandas as pd

from acquisition import radar, shmu


def minute(time, **values):
    base = {"ind_kli": 11968, "minuta": time, "t": 5.0, "tlak": 990.0, "vlh_rel": 80.0, "dohl": None,
            "vie_vp_smer": 350.0, "vie_vp_rych": 2.0, "vie_pr_rych": 2.0, "vie_max_rych": 3.0, "zra_uhrn": 0.1}
    return {**base, **values}


def write(path, rows):
    with gzip.open(path, "wt") as file:
        json.dump({"data": rows}, file)


def test_hourly_aggregation(tmp_path):
    times = pd.date_range("2026-12-22T10:01", "2026-12-22T11:30", freq="min")
    rows = [minute(t.isoformat(), vie_vp_smer=350.0 if t.minute % 2 else 10.0) for t in times]
    rows[20]["vie_max_rych"] = 17.5
    write(tmp_path / "a.json.gz", rows)
    write(tmp_path / "b.json.gz", [minute("2026-12-22T11:00:00", t=7.0),  # later file corrects 11:00
                                   {**minute("2026-12-22T11:00:00"), "ind_kli": 11800}])
    out = shmu.hourly(shmu.read_minutes([tmp_path / "a.json.gz", tmp_path / "b.json.gz"], ["11968"]))
    assert len(out) == 1  # 12:00 has no reading at the full hour yet
    row = out.iloc[0]
    assert row.timestamp == pd.Timestamp("2026-12-22T11:00", tz="UTC")
    assert row.temperature == 7.0
    assert abs(row.precipitation_1h - 6.0) < 1e-9
    assert row.wind_gust == 17.5
    assert min(row.wind_direction, 360 - row.wind_direction) < 3  # mean of 350 and 10 is north, not 180


def test_incomplete_hour_has_no_rain_total(tmp_path):
    times = pd.date_range("2026-12-22T10:31", "2026-12-22T11:00", freq="min")
    write(tmp_path / "a.json.gz", [minute(t.isoformat()) for t in times])
    row = shmu.hourly(shmu.read_minutes([tmp_path / "a.json.gz"], ["11968"])).iloc[0]
    assert np.isnan(row.precipitation_1h) and np.isnan(row.wind_gust) and row.temperature == 5.0


def test_radar_decoding_and_position(tmp_path):
    """A single echo must come back at its own coordinates, with codes separated."""
    from pyproj import Transformer
    proj = "+proj=merc +lon_0=18.7 +lat_ts=48.43 +ellps=sphere"
    to_xy = Transformer.from_crs("EPSG:4326", proj, always_xy=True)
    (x0, y0), (x1, y1) = to_xy.transform(20, 48), to_xy.transform(22, 50)
    data = np.zeros((200, 100), "u1")
    ex, ey = to_xy.transform(21.2, 48.7)
    data[int((y1 - ey) / (y1 - y0) * 200), int((ex - x0) / (x1 - x0) * 100)] = 100
    data[100, 50] = 255
    path = tmp_path / "r.hdf"
    with h5py.File(path, "w") as f:
        f["dataset1/data1/data"] = data
        f.create_group("dataset1/what").attrs.update(
            dict(gain=0.5, offset=-32.0, nodata=255.0, undetect=0.0, quantity=b"DBZH"))
        f.create_group("what").attrs.update(dict(date=b"20261222", time=b"081500"))
        f.create_group("where").attrs.update(dict(
            projdef=proj.encode(), xsize=100, ysize=200, UL_lon=20.0, UL_lat=50.0, LR_lon=22.0, LR_lat=48.0))
    out = radar.read(path, {"west": 20.5, "east": 21.9, "south": 48.2, "north": 49.6})
    echo = np.isfinite(out["values"])
    assert echo.sum() == 1 and out["values"][echo][0] == 18.0
    assert abs(out["latitude"][echo][0] - 48.7) < 0.011 and abs(out["longitude"][echo][0] - 21.2) < 0.011
    assert np.isnan(out["values"]).sum() == 1
    assert out["time"].isoformat() == "2026-12-22T08:15:00+00:00"
