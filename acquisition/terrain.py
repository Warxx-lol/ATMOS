"""Regional terrain from the Copernicus 90 m DEM (via the Open-Meteo bucket)."""
from pathlib import Path

import numpy as np
import requests

from .open_meteo import BUCKET, _open

PIXELS = 1200  # per degree


def load_dem(bbox, root):
    """Return (south, west, array) with rows running south to north."""
    cache = Path(root) / "static" / "copernicus_dem90_region.npz"
    south, north = int(np.floor(bbox["south"])), int(np.ceil(bbox["north"]))
    west, east = int(np.floor(bbox["west"])), int(np.ceil(bbox["east"]))
    if not cache.exists():
        bands = []
        columns = slice((west + 180) * PIXELS, (east + 180) * PIXELS)
        with requests.Session() as session:
            for degree in range(south, north):
                url = f"{BUCKET}/data/copernicus_dem90/static/lat_{degree}.om"
                reader, _ = _open(session, url, block=2**20)
                bands.append(reader.read_array((slice(0, PIXELS), columns)))
        cache.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache, south=south, west=west, dem=np.concatenate(bands))
    with np.load(cache) as stored:
        return int(stored["south"]), int(stored["west"]), stored["dem"]


def mean_elevation(lat, lon, dem, half_width_m=1250):
    """Mean terrain height in a box around each point (NaN outside the DEM)."""
    south, west, heights = dem
    out = np.full(np.shape(lat), np.nan)
    rows = half_width_m / 111_200 * PIXELS
    for i in np.ndindex(out.shape):
        y, x = (lat[i] - south) * PIXELS, (lon[i] - west) * PIXELS
        cols = rows / np.cos(np.radians(lat[i]))
        if 0 <= y < heights.shape[0] and 0 <= x < heights.shape[1]:
            box = heights[max(0, int(y - rows)):int(y + rows) + 1,
                          max(0, int(x - cols)):int(x + cols) + 1]
            out[i] = np.nanmean(box)
    return out
