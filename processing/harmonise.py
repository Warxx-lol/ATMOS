"""Convert one archived run to common ATMOS names and units.

Raw files keep each source's own variables. Everything downstream (database,
features, training) goes through here, so a unit is converted exactly once.
"""
import numpy as np

from acquisition.observations import relative_humidity

UNITS = {"temperature": "degC", "dew_point": "degC", "relative_humidity": "%", "pressure_msl": "hPa",
         "cloud_cover": "%", "precipitation": "mm", "snowfall_water_equivalent": "mm",
         "wind_u": "m s-1", "wind_v": "m s-1", "wind_speed": "m s-1", "wind_direction": "degree",
         "wind_gust": "m s-1", "cape": "J kg-1", "convective_inhibition": "J kg-1", "visibility": "m",
         "shortwave_radiation": "W m-2", "wind_u_850": "m s-1", "wind_v_850": "m s-1",
         "wind_u_500": "m s-1", "wind_v_500": "m s-1"}

RENAME = {"temperature_2m": "temperature", "dew_point_2m": "dew_point", "relative_humidity_2m": "relative_humidity",
          "wind_u_component_10m": "wind_u", "wind_v_component_10m": "wind_v", "wind_speed_10m": "wind_speed",
          "wind_direction_10m": "wind_direction", "wind_gusts_10m": "wind_gust",
          "wind_u_component_850hPa": "wind_u_850", "wind_v_component_850hPa": "wind_v_850",
          "wind_u_component_500hPa": "wind_u_500", "wind_v_component_500hPa": "wind_v_500"}


def dew_point(temperature, humidity):
    """Inverse Magnus, consistent with observations.relative_humidity."""
    gamma = np.log(np.clip(humidity, 0.1, None) / 100) + 17.62 * temperature / (243.12 + temperature)
    return 243.12 * gamma / (17.62 - gamma)


def harmonise(data):
    out = data.rename({k: v for k, v in RENAME.items() if k in data})
    if "pressure_msl" in out and out["pressure_msl"].attrs["units"] == "Pa":
        out["pressure_msl"] = out["pressure_msl"] / 100
    if "wind_u" in out:  # otherwise the source gives speed and direction
        out["wind_speed"] = np.hypot(out["wind_u"], out["wind_v"])
        out["wind_direction"] = np.degrees(np.arctan2(-out["wind_u"], -out["wind_v"])) % 360
    else:
        angle = np.radians(out["wind_direction"])
        out["wind_u"], out["wind_v"] = -out["wind_speed"] * np.sin(angle), -out["wind_speed"] * np.cos(angle)
    if "relative_humidity" not in out and "dew_point" in out:
        out["relative_humidity"] = relative_humidity(out["temperature"], out["dew_point"])
    if "dew_point" not in out and "relative_humidity" in out:
        out["dew_point"] = dew_point(out["temperature"], out["relative_humidity"])
    if "shortwave_radiation" not in out and "direct_radiation" in out:
        out["shortwave_radiation"] = out["direct_radiation"] + out["diffuse_radiation"]
    out = out[[name for name in UNITS if name in out]]
    for name in out.data_vars:
        out[name].attrs = {"units": UNITS[name]}
    out.attrs = dict(data.attrs)
    return out
