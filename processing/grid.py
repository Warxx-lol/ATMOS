"""The ATMOS computational grid: equal-area-ish UTM cells, region mask, terrain."""
import json
from pathlib import Path

import numpy as np
import shapely
import xarray as xr
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform, unary_union

from acquisition.terrain import load_dem, mean_elevation


def build(config, root):
    spec, region = config["grid"], config["region"]
    features = json.loads(Path(region["boundary"]).read_text())["features"]
    to_xy = Transformer.from_crs("EPSG:4326", spec["crs"], always_xy=True)
    outline = transform(to_xy.transform, unary_union([shape(f["geometry"]) for f in features]))
    step, margin = spec["spacing_m"], spec["margin_m"]
    west, south, east, north = outline.bounds
    # Snap to multiples of the spacing so the grid is stable if the outline is refined.
    axis = lambda low, high: np.arange(np.floor((low - margin) / step),
                                       np.ceil((high + margin) / step) + 1) * step
    x, y = axis(west, east), axis(south, north)
    xx, yy = np.meshgrid(x, y)
    lon, lat = to_xy.transform(xx, yy, direction="INVERSE")
    elevation = mean_elevation(lat, lon, load_dem(region["bbox"], root), step / 2)
    return xr.Dataset(
        {"region_mask": (("y", "x"), shapely.contains_xy(outline, xx, yy).astype("i1"),
                         {"description": "1 = cell centre inside Košice or Prešov region"}),
         "elevation": (("y", "x"), elevation.astype("float32"),
                       {"units": "m", "source": "Copernicus DEM 90 m, cell mean"})},
        coords={"x": ("x", x, {"units": "m"}), "y": ("y", y, {"units": "m"}),
                "latitude": (("y", "x"), lat), "longitude": (("y", "x"), lon)},
        attrs={"crs": spec["crs"], "spacing_m": step, "region": region["name"],
               "note": "Output grid spacing is not the effective resolution of the source models."})
