"""Daily flow statistics (25th/50th/75th percentile discharge for each calendar day) for the river gauges the site shows
(dam tailwaters in data/ref/dams.json, swim spots in data/ref/swim.json) -> data/ref/flow_stats.json.

  python3 tools/flow_stats.py            fetch every gauge that is missing
  python3 tools/flow_stats.py --all      refetch all

Source: USGS Water Services statistics (waterservices.usgs.gov/nwis/stat, statReportType=daily), computed by USGS from
each gauge's approved record. The numbers change little from year to year, so this runs by hand, not hourly.
Stored per site as three 366-long lists (index 0 = Jan 1, 59 = Feb 29) of integers (cfs); missing days are null.
"""
import argparse
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / "data" / "ref"
OUT = REF / "flow_stats.json"
URL = ("https://waterservices.usgs.gov/nwis/stat/?format=rdb&sites={sites}&statReportType=daily"
       "&statTypeCd=p25,p50,p75&parameterCd=00060")
UA = "LakeLevelFinder/1.0 (+https://lakelevelfinder.com/about/)"


def doy(month, day):
    return (dt.date(2024, month, day) - dt.date(2024, 1, 1)).days      # leap year: Feb 29 has a slot


def parse_rdb(text):
    out = {}
    head = None
    for ln in text.splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        f = ln.split("\t")
        if head is None:
            head = f
            continue
        if f[0] == "5s" or len(f) != len(head):
            continue
        r = dict(zip(head, f))
        site = "USGS-" + r["site_no"]
        rec = out.setdefault(site, {"p25": [None] * 366, "p50": [None] * 366, "p75": [None] * 366, "years": None})
        i = doy(int(r["month_nu"]), int(r["day_nu"]))
        for k in ("p25", "p50", "p75"):
            v = r.get(k + "_va", "").strip()
            rec[k][i] = round(float(v)) if v else None
        rec["years"] = f'{r.get("begin_yr")}–{r.get("end_yr")}'
    return out


def wanted_sites():
    sites = set()
    for name in ("dams.json", "swim.json"):
        p = REF / name
        if p.exists():
            for d in json.loads(p.read_text()):
                g = d.get("gauge") or {}
                if g.get("site"):
                    sites.add(g["site"])
    return sorted(sites)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    cur = json.loads(OUT.read_text()) if OUT.exists() else {}
    todo = [s for s in wanted_sites() if a.all or s not in cur]
    print(f"{len(todo)} gauges to fetch")
    for i in range(0, len(todo), 10):
        batch = todo[i:i + 10]
        url = URL.format(sites=",".join(s.replace("USGS-", "") for s in batch))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
                got = parse_rdb(r.read().decode("utf-8", "replace"))
        except Exception as e:      # one failed batch is reported and skipped; rerun later
            print(f"  batch {batch}: {e}", file=sys.stderr)
            continue
        cur.update(got)
        print(f"  {len(got)}/{len(batch)} with statistics")
        time.sleep(2)
    OUT.write_text(json.dumps(cur, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(cur)} gauges in {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
