import numpy as np
import pandas as pd
import xarray as xr

from database.load import nearest_cells
from processing.harmonise import harmonise
from processing.validation import check_run, flag_observations


def make_run(values, start="2026-01-01T00"):
    times = pd.date_range(start, periods=values.shape[1], freq="h")
    return xr.Dataset({"temperature_2m": (("cell", "valid_time"), values)},
                      coords={"valid_time": times},
                      attrs={"initialization_time": "2026-01-01T00:00:00+00:00"})


def test_clean_run_passes_and_faults_are_reported():
    assert check_run(make_run(np.full((2, 5), 3.0))) == []
    broken = np.full((2, 5), 3.0)
    broken[0, 2], broken[1, 3] = np.nan, 250  # 250: Kelvin slipping through
    assert len(check_run(make_run(broken))) == 2
    assert "initialisation" in check_run(make_run(np.full((2, 5), 3.0), "2026-01-01T01"))[0]


def test_observation_flags_do_not_change_values():
    frame = pd.DataFrame({"station_id": "11968", "temperature": [10.0, 30.0, 31.0, 60.0],
                          "timestamp": pd.to_datetime(["2024-01-01T00", "2024-01-01T01", "2024-01-01T02",
                                                       "2024-01-01T09"], utc=True)})
    out = flag_observations(frame)
    assert list(out.qc_flags) == [[], ["temperature:jump"], [], ["temperature:range"]]
    assert list(out.temperature) == list(frame.temperature)


def test_nearest_cell():
    data = xr.Dataset(coords={"latitude": ("cell", [48.0, 48.66]), "longitude": ("cell", [21.0, 21.2])})
    (index, distance), = nearest_cells(data, [{"lat": 48.667, "lon": 21.217}])
    assert index == 1 and distance < 2


def test_harmonise_converts_pressure_wind_and_humidity():
    cell = lambda value, unit: ("cell", np.array([value]), {"units": unit})
    data = xr.Dataset({"temperature_2m": cell(10.0, "degC"), "dew_point_2m": cell(10.0, "degC"),
                       "pressure_msl": cell(101300.0, "Pa"), "shortwave_radiation": cell(0.0, "W m-2"),
                       "wind_u_component_10m": cell(5.0, "m s-1"), "wind_v_component_10m": cell(0.0, "m s-1")})
    out = harmonise(data)
    assert float(out.pressure_msl[0]) == 1013.0 and out.pressure_msl.units == "hPa"
    assert float(out.wind_direction[0]) == 270  # moving east = blowing from the west
    assert abs(float(out.relative_humidity[0]) - 100) < 1e-9


def test_wind_components_round_trip():
    cell = lambda value, unit: ("cell", np.array([value]), {"units": unit})
    data = xr.Dataset({"temperature_2m": cell(10.0, "degC"), "relative_humidity_2m": cell(50.0, "%"),
                       "shortwave_radiation": cell(0.0, "W m-2"),
                       "wind_speed_10m": cell(4.0, "m s-1"), "wind_direction_10m": cell(180.0, "degree")})
    out = harmonise(data)
    assert abs(float(out.wind_v[0]) - 4) < 1e-9 and abs(float(out.wind_u[0])) < 1e-9
    assert abs(float(out.dew_point[0]) - 0.06) < 0.1
