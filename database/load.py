"""Load archived files into PostgreSQL. Re-running is safe: existing rows are kept."""
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

OBSERVED = ["temperature", "dew_point", "humidity", "pressure", "pressure_msl", "wind_speed",
            "wind_direction", "wind_gust", "visibility", "precipitation_1h", "precipitation_6h",
            "precipitation_12h", "precipitation_24h"]


def connect(url):
    return psycopg.connect(url)


def init(connection, stations):
    connection.execute((Path(__file__).parent / "schema.sql").read_text())
    with connection.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO stations (station_id, name, latitude, longitude, elevation)
               VALUES (%(id)s, %(name)s, %(lat)s, %(lon)s, %(elevation)s)
               ON CONFLICT (station_id) DO UPDATE SET name = excluded.name,
                 latitude = excluded.latitude, longitude = excluded.longitude,
                 elevation = excluded.elevation""", stations)
    connection.commit()


def _copy(connection, table, columns, rows, conflict):
    names = ", ".join(f'"{c}"' for c in columns)
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE TEMP TABLE staging ON COMMIT DROP AS SELECT {names} FROM {table} LIMIT 0")
        with cursor.copy(f"COPY staging ({names}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cursor.execute(f"INSERT INTO {table} ({names}) SELECT {names} FROM staging "
                       f"ON CONFLICT ({conflict}) DO NOTHING")
        return cursor.rowcount


def _null(value):
    return None if pd.isna(value) else float(value)


def load_observations(connection, frame, source):
    columns = ["station_id", "timestamp", "source", "qc_flags", *OBSERVED]
    frame = frame.reindex(columns=[c for c in columns if c != "source"])
    rows = ([r["station_id"], r["timestamp"].to_pydatetime(), source, r["qc_flags"],
             *(_null(r[c]) for c in OBSERVED)] for r in frame.to_dict("records"))
    with connection.transaction():
        return _copy(connection, "observations", columns, rows, 'station_id, "timestamp", source')


def nearest_cells(data, stations):
    """Index and distance (km) of the closest model cell to every station."""
    lat, lon = np.radians(data["latitude"].values), np.radians(data["longitude"].values)
    found = []
    for s in stations:
        phi, lam = np.radians([s["lat"], s["lon"]])
        a = np.sin((lat - phi) / 2) ** 2 + np.cos(lat) * np.cos(phi) * np.sin((lon - lam) / 2) ** 2
        distance = 2 * 6371.2 * np.arcsin(np.sqrt(a))
        found.append((int(distance.argmin()), float(distance.min())))
    return found


def load_run(connection, data, path, stations, problems):
    """Register a run and its station-level values. Returns the rows inserted."""
    attrs = data.attrs
    with connection.transaction():
        row = connection.execute(
            """INSERT INTO model_runs (model_name, initialization_time, source_created_at,
                                       retrieved_at, source_url, file_path, problems)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (model_name, initialization_time) DO NOTHING RETURNING run_id""",
            (attrs["model"], attrs["initialization_time"], attrs["source_created_at"],
             attrs["retrieved_at"], attrs["source_url"], str(path), problems)).fetchone()
        if row is None:
            return 0
        times = [t.to_pydatetime() for t in pd.DatetimeIndex(data["valid_time"].values).tz_localize("UTC")]
        init_time = pd.Timestamp(attrs["initialization_time"]).to_pydatetime()

        def rows():
            for station, (cell, distance) in zip(stations, nearest_cells(data, stations)):
                if distance > 2 * attrs["native_resolution_km"]:
                    continue
                place = data.isel(cell=cell)
                where = [float(place[c]) for c in ("latitude", "longitude", "model_elevation")]
                for name in data.data_vars:
                    unit = data[name].attrs["units"]
                    for time, value in zip(times, place[name].values):
                        if np.isfinite(value):
                            yield [row[0], station["id"], attrs["model"], init_time, time, *where,
                                   name, float(value), unit]

        return _copy(connection, "model_forecasts",
                     ["run_id", "station_id", "model_name", "initialization_time", "valid_time",
                      "latitude", "longitude", "model_elevation", "variable", "value", "unit"],
                     rows(), "run_id, station_id, variable, valid_time")
