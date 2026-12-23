"""SHMÚ radar composites (ODIM HDF5, CC BY 4.0, every 5 minutes, ~30 days online)."""
from datetime import datetime, timezone
from pathlib import Path

import h5py
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from pyproj import Transformer

from .remote import NotAvailable, request
from .shmu import ROOT, _write, listing

COMPOSITE = f"{ROOT}/weather/radar/composite/skcomp"
PRODUCTS = {"zmax": "column maximum reflectivity, dBZ", "cappi2km": "reflectivity at 2 km, dBZ",
            "etop": "echo top height", "pac01": "1-hour precipitation, mm"}


def fetch_day(session, product, day, root, workers=4):
    """Archive one product for one UTC day. Returns (new, failed)."""
    if product not in PRODUCTS:
        raise ValueError(f"unknown radar product {product}")
    folder = Path(root) / "raw" / "radar" / product / f"{day:%Y%m%d}"
    url = f"{COMPOSITE}/{product}/{day:%Y%m%d}"
    wanted = [n for n in listing(session, url) if n.endswith(".hdf") and not (folder / n).exists()]

    def get(name):
        try:
            body = request(session, "GET", f"{url}/{name}").content
            if body[:8] != b"\x89HDF\r\n\x1a\n":
                return False
            _write(folder / name, body)
            return True
        except (OSError, NotAvailable):  # requests' exceptions derive from OSError
            return False

    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(get, wanted))
    return sum(done), len(done) - sum(done)


def read(path, bbox):
    """Crop a composite to the region.

    Returns dict with 2-D `values`, `latitude`, `longitude`, the UTC `time`, and
    `quantity`. NaN = no radar coverage; -inf (dBZ) or 0 (mm) = scanned, no echo.
    """
    with h5py.File(path) as file:
        what, where = file["dataset1/what"].attrs, file["where"].attrs
        text = lambda v: v.decode() if isinstance(v, bytes) else str(v)
        to_xy = Transformer.from_crs("EPSG:4326", text(where["projdef"]), always_xy=True)
        left, top = to_xy.transform(where["UL_lon"], where["UL_lat"])
        right, bottom = to_xy.transform(where["LR_lon"], where["LR_lat"])
        ny, nx = int(where["ysize"]), int(where["xsize"])
        dx, dy = (right - left) / nx, (top - bottom) / ny  # corners are outer pixel edges
        x = left + dx * (np.arange(nx) + 0.5)
        y = top - dy * (np.arange(ny) + 0.5)
        x0, y0 = to_xy.transform(bbox["west"], bbox["south"])
        x1, y1 = to_xy.transform(bbox["east"], bbox["north"])
        rows = np.where((y >= y0) & (y <= y1))[0]
        cols = np.where((x >= x0) & (x <= x1))[0]
        window = (slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1))
        raw = file["dataset1/data1/data"][window].astype(float)
        quantity = text(what["quantity"])
        values = raw * float(what["gain"]) + float(what["offset"])
        values[raw == float(what["undetect"])] = 0.0 if quantity == "ACRR" else -np.inf
        values[raw == float(what["nodata"])] = np.nan
        time = datetime.strptime(text(file["what"].attrs["date"]) + text(file["what"].attrs["time"]),
                                 "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    xx, yy = np.meshgrid(x[cols], y[rows])
    lon, lat = to_xy.transform(xx, yy, direction="INVERSE")
    return {"values": values, "latitude": lat, "longitude": lon, "time": time, "quantity": quantity}
