"""Great Lakes water temperature parsers (no network)."""
import datetime as dt
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import greatlakes as gl  # noqa: E402


def glsea_csv(years, value_of):
    lines = ["," + ",".join(str(y) for y in years)]
    for doy in range(1, 367):
        cells = []
        for y in years:
            d = dt.date(y, 1, 1) + dt.timedelta(days=doy - 1)
            cells.append("" if d.year != y else f"{value_of(d):.3f}")
        lines.append(f"{doy}," + ",".join(cells))
    return "\n".join(lines) + "\n"


class TestGlsea(unittest.TestCase):
    def test_csv_and_summary(self):
        today = dt.date(2026, 12, 14)
        seasonal = lambda d: 40 + 30 * math.sin(math.pi * (d.timetuple().tm_yday - 100) / 365)
        txt = glsea_csv([2023, 2024, 2025, 2026], lambda d: seasonal(d) + (3 if d.year == 2026 else 0))
        ser = gl.parse_glsea_csv(txt, today)
        self.assertNotIn(dt.date(2026, 12, 15), ser)              # nothing after today
        self.assertIn(dt.date(2024, 2, 29), ser)                  # leap day kept as data
        self.assertEqual(max(ser), dt.date(2026, 12, 14))
        s = gl.lake_summary(ser, today)
        self.assertEqual(s["date"], "2026-12-14")
        self.assertEqual(s["normal_years"], [2023, 2025])
        n = s["normal"]["12-14"]
        self.assertEqual(n[7], 3)                                 # three past years
        self.assertGreater(s["f"], n[5])                          # 2026 is 3 F above every past year
        self.assertNotIn("02-29", s["normal"])
        self.assertEqual(len(s["monthly"]), 12)
        self.assertIn("this_year", s["monthly"]["12"])

    def test_bad_values_dropped(self):
        txt = glsea_csv([2025], lambda d: 999.0 if d.month == 1 else 50.0)
        ser = gl.parse_glsea_csv(txt, dt.date(2026, 1, 1))
        self.assertFalse(any(d.month == 1 for d in ser))


class TestGrid(unittest.TestCase):
    def grid(self):
        # 20x20 cells of 1800 m around Chicago; land (255) west of column 10, water (8.0 C) east of it
        R = gl.R_MERC
        x = R * math.radians(-87.70)
        y = R * math.log(math.tan(math.pi / 4 + math.radians(41.80) / 2))
        hdr = f"ncols 20\nnrows 20\nxllcorner {x}\nyllcorner {y}\ncellsize 1800\nNODATA_value -9999.0\n"
        rows = "\n".join(" ".join("255.000" if c < 10 else "8.000" for c in range(20)) for _ in range(20))
        return hdr + rows + "\n"

    def test_nearest_water_cell(self):
        hdr, rows = gl.parse_grid(self.grid())
        lat, lon = gl.cell_ll(hdr, 10, 5)                         # a land cell
        v = gl.town_value(hdr, rows, lat, lon)
        self.assertIsNotNone(v)
        self.assertEqual(v[0], 8.0)
        self.assertLess(v[1], 10)
        self.assertIsNone(gl.town_value(hdr, rows, lat, lon, max_km=1.0))

    def test_shape_checked(self):
        bad = self.grid().rsplit("\n", 2)[0] + "\n"
        with self.assertRaises(ValueError):
            gl.parse_grid(bad)


class TestCoopsNws(unittest.TestCase):
    def test_coops(self):
        r = gl.parse_coops({"metadata": {"id": "9063063", "name": "Cleveland"},
                            "data": [{"t": "2026-12-15 14:24", "v": "46.9", "f": "0,0,0"}]})
        self.assertEqual(r["f"], 46.9)
        self.assertEqual(r["at"], "2026-12-15T14:24:00Z")
        with self.assertRaises(ValueError):
            gl.parse_coops({"error": {"message": "No data was found."}})
        with self.assertRaises(ValueError):
            gl.parse_coops({"data": [{"t": "2026-12-15 14:24", "v": "-99"}]})

    def test_alerts_filtered(self):
        feats = [{"properties": {"event": "Beach Hazards Statement", "status": "Actual", "headline": "h", "ends": None}},
                 {"properties": {"event": "Winter Storm Warning", "status": "Actual"}},
                 {"properties": {"event": "Rip Current Statement", "status": "Test"}}]
        out = gl.parse_alerts({"features": feats})
        self.assertEqual([a["event"] for a in out], ["Beach Hazards Statement"])


if __name__ == "__main__":
    unittest.main()
