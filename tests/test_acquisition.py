import numpy as np
import pandas as pd
import pytest
import requests

from acquisition import geometry, observations, open_meteo, remote

BBOX = {"west": 19.7, "east": 22.7, "south": 48.2, "north": 49.6}


def test_missing_analysis_step_is_padded_at_the_front():
    stored = np.array([[1.0, 2.0, 3.0, 4.0]])  # valid at +1..+4 h
    out = open_meteo.align_steps(stored[:, :3], stored=4, expected=5, wanted=3)
    np.testing.assert_array_equal(out, [[np.nan, 1.0, 2.0]])


def test_other_step_mismatch_is_an_error():
    with pytest.raises(ValueError):
        open_meteo.align_steps(np.zeros((1, 3)), stored=3, expected=5, wanted=3)


def test_every_configured_variable_has_a_unit():
    assert open_meteo.unit_of("wind_direction_10m") == "degree"
    assert open_meteo.unit_of("wind_u_component_850hPa") == "m s-1"


def test_gaussian_latitudes_match_numpy():
    expected = np.degrees(np.arcsin(np.polynomial.legendre.leggauss(64)[0]))[::-1]
    np.testing.assert_allclose(geometry.gaussian_latitudes(64), expected, atol=1e-10)


@pytest.mark.parametrize("name,shape,count", [
    ("lcc", (837, 1053), 6332), ("gfs013", (1536, 3072), 300), ("o1280", (1, 6599680), 394)])
def test_subset_covers_region(name, shape, count):
    cells = getattr(geometry, name)(BBOX, shape)
    assert len(cells.lat) == sum(k.sum() for k in cells.selectors) == count
    assert cells.lat.min() < 48.35 and cells.lat.max() > 49.45
    assert cells.lon.min() < 19.9 and cells.lon.max() > 22.55


def test_grid_outside_region_is_rejected():
    with pytest.raises(ValueError):
        geometry.unstructured(BBOX, (1, 2), np.array([10.0, 11.0]), np.array([0.0, 1.0]))


class FakeSession:
    """Serves byte ranges from memory, optionally failing first."""

    def __init__(self, body, failures=0):
        self.body, self.failures, self.gets = body, failures, 0

    def request(self, method, url, timeout=None, headers=None, **_):
        response = requests.Response()
        response.url, response.status_code = url, 200
        if self.failures:
            self.failures -= 1
            response.status_code = 503
        elif method == "HEAD":
            response.headers.update({"Content-Length": str(len(self.body)), "ETag": '"v1"'})
        else:
            self.gets += 1
            start, stop = headers["Range"][6:].split("-")
            response._content = self.body[int(start):int(stop) + 1]
        return response


def test_range_file_returns_exact_bytes_and_caches():
    body = bytes(range(256)) * 4
    session = FakeSession(body)
    file = remote.RangeFile(session, "http://x", block=100)
    assert file.cat_file(start=95, end=310) == body[95:310]
    assert file.cat_file(start=100, end=200) == body[100:200]
    assert session.gets == 1
    assert file.cat_file(start=1000, end=1024) == body[1000:]


def test_transient_errors_are_retried(monkeypatch):
    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    assert remote.RangeFile(FakeSession(b"abc", failures=2), "http://x").size() == 3
    with pytest.raises(requests.HTTPError):
        remote.RangeFile(FakeSession(b"abc", failures=9), "http://x")


def test_isd_parsing(tmp_path):
    path = tmp_path / "s.csv"
    row = {"STATION": "11968099999", "DATE": "2024-07-01T12:00:00", "REPORT_TYPE": "FM-12",
           "WND": "010,1,N,0020,1", "VIS": "040000,1,9,9", "TMP": "+0111,1", "DEW": "+0068,1",
           "SLP": "10196,1", "MA1": "99999,9,09918,1", "AA1": "12,0050,9,1", "AA2": "01,0004,9,1"}
    pd.DataFrame([
        row,
        {**row, "DATE": "2024-07-01T13:00:00", "TMP": "+9999,9", "SLP": "10196,3", "AA1": None, "AA2": None},
        {**row, "DATE": "2024-07-01T13:30:00", "REPORT_TYPE": "FM-15"}]).to_csv(path, index=False)
    out = observations.parse(path)
    assert len(out) == 2  # METAR excluded
    first, second = out.iloc[0], out.iloc[1]
    assert (first.temperature, first.pressure, first.wind_speed, first.wind_direction) == (11.1, 991.8, 2.0, 10)
    assert (first.precipitation_1h, first.precipitation_12h) == (0.4, 5.0)
    assert first.humidity == pytest.approx(74.7, abs=0.3)
    assert np.isnan(second.temperature) and np.isnan(second.pressure_msl)
    assert np.isnan(second.precipitation_1h)  # not reported is not zero
