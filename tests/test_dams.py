"""Dam schedule parsers on saved real pages (2026-12-04) and the merge rules. No network."""
import datetime as dt
import unittest

from helpers import FIX  # (importing helpers sets the env first)

from pipeline import dams as D
from pipeline.sources import SourceError
import dampages as P

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
DF = FIX / "dams"


def read(name):
    return (DF / name).read_bytes()


class Parsers(unittest.TestCase):
    def test_swpa(self):
        p = D.parse_swpa(read("swpa-fri-2026-12-04.htm"))
        self.assertEqual(p["date"], "2026-12-04")
        self.assertEqual(len(p["plants"]), 18)
        # totals printed on the page (TOT row)
        tot = {"BBD": 100, "KEY": 385, "BSD": 1001, "TRD": 480, "GFD": 88, "CAN": 50}
        for k, v in tot.items():
            self.assertEqual(sum(p["plants"][k]["mw"]), v, k)
        self.assertEqual(p["plants"]["TRD"]["full_cfs"], 15100)
        self.assertEqual(p["plants"]["OZK"]["capacity_mw"], 115)   # table says OZD, grid says OZK

    def test_lrn(self):
        p = D.parse_lrn(read("lrn-preschedule-2026-12-04.html"))
        self.assertEqual(sorted(p["days"]), ["2026-12-04", "2026-12-05"])
        self.assertEqual(sum(p["days"]["2026-12-04"]["Wolf Creek"]), 1080)
        self.assertEqual(sum(p["days"]["2026-12-05"]["Barkley"]), 840)
        self.assertEqual(p["note_units"]["Center Hill"], [45, 55])

    def test_sam(self):
        p = D.parse_sam(read("sam-buford-2026-12-04.html"))
        self.assertEqual(p["date"], "2026-12-04")
        self.assertEqual(p["tz"], "America/New_York")
        self.assertEqual(p["mw"][:3], [6.0, 42.0, 50.0])
        c = D.parse_sam(read("sam-plant3.html"))      # Carters: pumped storage, negative = pumping
        self.assertEqual(c["mw"][0], -141.0)
        w = D.parse_sam(read("sam-plant8.html"))      # Jim Woodruff: nothing posted
        self.assertIsNone(w["mw"])
        self.assertEqual(w["dates"], [])

    def test_bad_pages_rejected(self):
        with self.assertRaises(SourceError):
            D.parse_swpa(b"<html><body>Maintenance</body></html>")
        with self.assertRaises(SourceError):
            D.parse_lrn(b"<html><table><tr><th>x</th></tr></table></html>")
        bad = read("swpa-fri-2026-12-04.htm").replace(b" 24     0     0     0", b" 24  9999     0     0", 1)
        with self.assertRaises(SourceError):
            D.parse_swpa(bad)


class Merge(unittest.TestCase):
    dams = [{"id": "a", "tz": "America/Chicago"}, {"id": "b", "tz": "America/Chicago"}]

    def test_keeps_old_and_drops_older_than_yesterday(self):
        z = [0] * 24
        prev = {"a": {"days": {"2026-12-01": z, "2026-12-03": z, "2026-12-04": z}, "fetched_at": "x"},
                "b": {"days": {"2026-12-04": z}, "fetched_at": "old"}}
        fresh = {"a": {"days": {"2026-12-05": [1] * 24}, "tz": "America/Chicago"}}
        out = D.merge(prev, fresh, NOW, self.dams)
        self.assertEqual(sorted(out["a"]["days"]), ["2026-12-03", "2026-12-04", "2026-12-05"])
        self.assertEqual(out["b"]["fetched_at"], "old")       # a failed source keeps its last good data


class Words(unittest.TestCase):
    def test_base_and_runs(self):
        mw = [7] * 24
        mw[10:13] = [55, 55, 55]
        s = P.day_summary(mw)
        self.assertEqual((s["base"], s["above"], s["runs"]), (7, 3, [(10, 13)]))
        self.assertIn("at least 7 MW", P.summary_sentence("X Dam", mw, "Friday"))
        z = [0] * 24
        self.assertIn("No hydropower generation", P.summary_sentence("X Dam", z, "Friday"))
        self.assertEqual(P.hour_label(0), "12–1 am")
        self.assertEqual(P.hour_label(11), "11 am–12 pm")
        self.assertEqual(P.hour_label(23), "11 pm–12 am")



class SwimWords(unittest.TestCase):
    def test_flow_bands(self):
        import swimpages as S
        fw = S.SwimPages.flow_words
        typ = (100, 150, 200)
        self.assertEqual(fw(50, typ)[0], "low")
        self.assertEqual(fw(150, typ)[0], "usual")
        self.assertEqual(fw(300, typ)[0], "high")
        self.assertEqual(fw(900, typ)[0], "very-high")
        self.assertEqual(fw(150, None), (None, ""))


if __name__ == "__main__":
    unittest.main()
