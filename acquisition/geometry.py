"""Map array indices of each source model to geographic coordinates.

The files contain no per-cell coordinates (except native ICON), so every
mapping here is checked against real terrain: `python main.py check-geometry`.
"""
from dataclasses import dataclass

import numpy as np
from pyproj import Transformer


@dataclass
class Subset:
    """Cells of a model grid that fall inside the acquisition window."""
    slices: list         # index tuples to read, spatial dimensions only
    selectors: list      # boolean mask of wanted cells inside each slice
    lat: np.ndarray
    lon: np.ndarray


def _inside(lat, lon, b):
    return (lon >= b["west"]) & (lon <= b["east"]) & (lat >= b["south"]) & (lat <= b["north"])


def _subset_2d(lat, lon, bbox):
    mask = _inside(lat, lon, bbox)
    if not mask.any():
        raise ValueError("model grid does not intersect the region")
    rows, cols = np.where(mask.any(1))[0], np.where(mask.any(0))[0]
    window = (slice(int(rows[0]), int(rows[-1]) + 1), slice(int(cols[0]), int(cols[-1]) + 1))
    inner = mask[window]
    return Subset([window], [inner], lat[window][inner], lon[window][inner])


def _subset_1d(lat, lon, bbox, max_gap=200):
    index = np.where(_inside(lat, lon, bbox))[0]
    if not len(index):
        raise ValueError("model grid does not intersect the region")
    slices, selectors, order = [], [], []
    for group in np.split(index, np.where(np.diff(index) > max_gap)[0] + 1):
        start, stop = int(group[0]), int(group[-1]) + 1
        keep = np.zeros((1, stop - start), bool)
        keep[0, group - start] = True
        slices.append((slice(0, 1), slice(start, stop)))
        selectors.append(keep)
        order.append(group)
    order = np.concatenate(order)
    return Subset(slices, selectors, lat[order], lon[order])


def lcc(bbox, shape):
    """CHMI ALADIN Lambert grid; corners as published in the dataset's crs_wkt."""
    crs = "+proj=lcc +lat_1=46.244 +lat_2=46.244 +lat_0=46.244 +lon_0=17 +R=6371229 +units=m"
    to_xy = Transformer.from_crs("+proj=longlat +R=6371229", crs, always_xy=True)
    x0, y0 = to_xy.transform(1.3339996, 38.598984)
    x1, y1 = to_xy.transform(34.322952, 56.153156)
    x, y = np.meshgrid(np.linspace(x0, x1, shape[1]), np.linspace(y0, y1, shape[0]))
    lon, lat = to_xy.transform(x, y, direction="INVERSE")
    return _subset_2d(lat, lon, bbox)


def gfs013(bbox, shape):
    lat, lon = np.meshgrid(np.linspace(-89.912125, 89.912125, shape[0]),
                           -180 + 360 / shape[1] * np.arange(shape[1]), indexing="ij")
    return _subset_2d(lat, lon, bbox)


def gaussian_latitudes(n):
    """Roots of the Legendre polynomial of degree n, north to south (Newton)."""
    x = np.cos(np.pi * (np.arange(1, n + 1) - 0.25) / (n + 0.5))
    for _ in range(5):
        previous, current = np.ones(n), x.copy()
        for k in range(2, n + 1):
            previous, current = current, ((2 * k - 1) * x * current - (k - 1) * previous) / k
        x = x - current * (x * x - 1) / (n * (x * current - previous))
    return np.degrees(np.arcsin(x))


def o1280(bbox, shape):
    """ECMWF octahedral reduced Gaussian grid: 20 points at the pole row, +4 per row."""
    half = 20 + 4 * np.arange(1280)
    counts = np.concatenate([half, half[::-1]])
    if counts.sum() != shape[-1]:
        raise ValueError(f"not an O1280 grid: {shape}")
    lat = np.repeat(gaussian_latitudes(2560), counts)
    lon = np.concatenate([np.arange(c) * 360 / c for c in counts])
    return _subset_1d(lat, np.where(lon >= 180, lon - 360, lon), bbox)


def unstructured(bbox, shape, lat, lon):
    if len(lat) != shape[-1]:
        raise ValueError(f"coordinate count {len(lat)} does not match grid {shape}")
    return _subset_1d(lat, lon, bbox)
