"""Great Lakes water temperature -> data/greatlakes/current.json (+ towns-history.csv).

  python3 pipeline/greatlakes.py            fetch what is due, merge with the last good data, write
  python3 pipeline/greatlakes.py --force    refetch the satellite files even if they are not due
  python3 pipeline/greatlakes.py --dry-run  fetch and print a summary, write nothing

Sources (public, NOAA; one polite request each, honest User-Agent):
  glsea  NOAA GLERL Great Lakes Surface Environmental Analysis. Daily lake-average surface temperature, one CSV per
         lake (rows = day of year 1-366, columns = years 1995-now, deg F):
         apps.glerl.noaa.gov/coastwatch/webdata/statistic/csv/all_year_glsea_avg_{code}_F.csv
  grid   The same analysis as a 1024x1024 ASCII grid (1.8 km cells, spherical Web Mercator, deg C, 255 = land):
         apps.glerl.noaa.gov/coastwatch/webdata/glsea/cur/glsea_cur.asc. A town's value is the nearest water cell
         to its shore point, within GRID_MAX_KM. Published once a day (Last-Modified = publication time).
  coops  NOAA CO-OPS water temperature at the shore stations mapped in data/ref/greatlakes.json (6-minute data).
  nws    api.weather.gov active alerts at each town's point, kept only for beach and shoreline events.

Rules: a failed source never removes the last good data (each value keeps its own date); the satellite files are
fetched at most every SAT_EVERY_H hours; the build decides what is too old to show.
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import statistics
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.common import DATA, REF, UTC, iso, load_json, save_json, utcnow  # noqa: E402
from pipeline.fetcher import FetchError, fetch  # noqa: E402

OUT = DATA / "greatlakes" / "current.json"
LAKES_OUT = DATA / "greatlakes" / "lakes.json"     # lake averages + normals: rewritten only when the satellite files are fetched
HIST = DATA / "greatlakes" / "towns-history.csv"
CSV_URL = "https://apps.glerl.noaa.gov/coastwatch/webdata/statistic/csv/all_year_glsea_avg_{code}_F.csv"
GRID_URL = "https://apps.glerl.noaa.gov/coastwatch/webdata/glsea/cur/glsea_cur.asc"
COOPS_URL = ("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?station={id}&product=water_temperature"
             "&date=latest&units=english&time_zone=gmt&format=json&application=lakelevelfinder")
NWS_URL = "https://api.weather.gov/alerts/active?point={lat:.4f},{lon:.4f}"
SAT_EVERY_H = 6
GRID_MAX_KM = 20.0
SERIES_DAYS = 400
R_MERC = 6378137.0
SHORE_EVENTS = ("Beach Hazards Statement", "Rip Current Statement", "High Surf Warning", "High Surf Advisory",
                "Lakeshore Flood Warning", "Lakeshore Flood Advisory", "Lakeshore Flood Watch", "Lakeshore Flood Statement")


# ---------------------------------------------------------------- GLSEA lake averages
def parse_glsea_csv(text, today):
    """{date: degF} from a GLSEA all-years CSV (row 1 = Jan 1 of each column's year)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows) < 300:
        raise ValueError("GLSEA CSV too short")
    years = []
    for h in rows[0][1:]:
        try:
            years.append(int(float(h)))
        except ValueError:
            years.append(None)
    out = {}
    for row in rows[1:]:
        try:
            doy = int(float(row[0]))
        except (ValueError, IndexError):
            continue
        for j, y in enumerate(years, start=1):
            if y is None or j >= len(row) or not row[j].strip():
                continue
            try:
                v = float(row[j])
            except ValueError:
                continue
            if not -2 <= v <= 95:             # deg F; anything else is a parse problem or a fill value
                continue
            d = dt.date(y, 1, 1) + dt.timedelta(days=doy - 1)
            if d.year != y or d > today:
                continue
            out[d] = round(v, 2)
    if not out:
        raise ValueError("GLSEA CSV has no values")
    return out


def pct(vals, p):
    s = sorted(vals)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def lake_summary(series, today):
    """Latest value, last SERIES_DAYS days, normals by calendar day and by month from the complete past years."""
    dates = sorted(series)
    last = dates[-1]
    past = {d: v for d, v in series.items() if d.year < today.year}
    y0, y1 = min(d.year for d in past), max(d.year for d in past)
    by_md = {}
    for d, v in past.items():
        if (d.month, d.day) == (2, 29):
            continue
        by_md.setdefault(f"{d.month:02d}-{d.day:02d}", []).append((v, d.year))
    normal = {}
    for k, xs in sorted(by_md.items()):
        vals = [v for v, _ in xs]
        lo = min(xs)
        hi = max(xs)
        normal[k] = [round(pct(vals, .1), 1), round(statistics.median(vals), 1), round(pct(vals, .9), 1),
                     round(lo[0], 1), lo[1], round(hi[0], 1), hi[1], len(vals)]
    monthly = {}
    for m in range(1, 13):
        per_year = {}
        for d, v in past.items():
            if d.month == m:
                per_year.setdefault(d.year, []).append(v)
        means = {y: sum(v) / len(v) for y, v in per_year.items() if len(v) >= 25}
        if not means:
            continue
        warm = max(means.items(), key=lambda x: x[1])
        cold = min(means.items(), key=lambda x: x[1])
        rec = {"avg": round(sum(means.values()) / len(means), 1), "warmest": [round(warm[1], 1), warm[0]],
               "coldest": [round(cold[1], 1), cold[0]]}
        for label, yy in (("last_year", today.year - 1), ("this_year", today.year)):
            xs = [v for d, v in series.items() if d.year == yy and d.month == m]
            if len(xs) >= (25 if label == "last_year" else 1):
                rec[label] = round(sum(xs) / len(xs), 1)
        monthly[str(m)] = rec
    keep = last - dt.timedelta(days=SERIES_DAYS)
    return {"date": last.isoformat(), "f": series[last],
            "series": {d.isoformat(): series[d] for d in dates if d >= keep},
            "normal": normal, "normal_years": [y0, y1], "monthly": monthly}


# ---------------------------------------------------------------- GLSEA grid (towns)
def parse_grid(text):
    lines = text.splitlines()
    hdr = {}
    for ln in lines[:6]:
        k, v = ln.split()
        hdr[k.lower()] = float(v)
    nc, nr = int(hdr["ncols"]), int(hdr["nrows"])
    rows = [list(map(float, ln.split())) for ln in lines[6:6 + nr]]
    if len(rows) != nr or any(len(r) != nc for r in rows):
        raise ValueError("grid shape does not match its header")
    return hdr, rows


def cell_ll(hdr, row, col):
    nr = int(hdr["nrows"])
    x = hdr["xllcorner"] + (col + .5) * hdr["cellsize"]
    y = hdr["yllcorner"] + (nr - 1 - row + .5) * hdr["cellsize"]
    return math.degrees(2 * math.atan(math.exp(y / R_MERC)) - math.pi / 2), math.degrees(x / R_MERC)


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def town_value(hdr, rows, lat, lon, max_km=GRID_MAX_KM):
    """(deg C, km from the shore point) of the nearest water cell, or None."""
    nr, nc, cs = int(hdr["nrows"]), int(hdr["ncols"]), hdr["cellsize"]
    x = R_MERC * math.radians(lon)
    y = R_MERC * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    c0 = int((x - hdr["xllcorner"]) // cs)
    r0 = nr - 1 - int((y - hdr["yllcorner"]) // cs)
    k = int(max_km * 1000 / (cs * math.cos(math.radians(lat)))) + 2
    best = None
    for r in range(max(0, r0 - k), min(nr, r0 + k + 1)):
        for c in range(max(0, c0 - k), min(nc, c0 + k + 1)):
            v = rows[r][c]
            if not -2 < v < 40:        # 255 land, -9999 no data
                continue
            d = km((lat, lon), cell_ll(hdr, r, c))
            if d <= max_km and (best is None or d < best[1]):
                best = (v, d)
    return best


# ---------------------------------------------------------------- CO-OPS and NWS
def parse_coops(obj):
    data = (obj or {}).get("data") or []
    if not data:
        raise ValueError((obj or {}).get("error", {}).get("message", "no data"))
    x = data[-1]
    t = dt.datetime.strptime(x["t"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    v = float(x["v"])
    if not 28 <= v <= 95:
        raise ValueError(f"water temperature out of range: {v}")
    return {"f": round(v, 1), "at": iso(t), "name": (obj.get("metadata") or {}).get("name")}


def parse_alerts(obj):
    out = []
    for f in (obj or {}).get("features") or []:
        p = f.get("properties") or {}
        if p.get("event") not in SHORE_EVENTS or p.get("status") != "Actual":
            continue
        out.append({"event": p["event"], "headline": (p.get("headline") or "")[:300], "sender": p.get("senderName"),
                    "ends": p.get("ends") or p.get("expires"), "url": p.get("@id") or f.get("id")})
    return out


# ---------------------------------------------------------------- run
def due(prev_at, now, hours):
    if not prev_at:
        return True
    t = dt.datetime.fromisoformat(prev_at.replace("Z", "+00:00"))
    return (now - t).total_seconds() >= hours * 3600


def run(force=False, dry=False, get=fetch):
    now = utcnow()
    today = now.date()
    ref = load_json(REF / "greatlakes.json", {}) or {}
    old = load_json(OUT, {}) or {}
    lakes_out = dict(load_json(LAKES_OUT, {}) or {})
    out = {"generated_at": iso(now), "grid": dict(old.get("grid") or {}),
           "towns": {k: dict(v) for k, v in (old.get("towns") or {}).items()}, "errors": []}
    log = []
    sat_due = force or due((old.get("grid") or {}).get("checked_at"), now, SAT_EVERY_H)
    if sat_due:
        for lk in ref.get("lakes", []):
            try:
                body, _ = get(CSV_URL.format(code=lk["code"]), expect="csv", retries=1)
                s = lake_summary(parse_glsea_csv(body.decode("utf-8", "replace"), today), today)
                s["fetched_at"] = iso(now)
                lakes_out[lk["slug"]] = s
                log.append(f"{lk['slug']}: {s['f']} F on {s['date']}")
            except (FetchError, ValueError, KeyError) as e:
                out["errors"].append(f"glsea {lk['slug']}: {e}")
        try:
            hdrs = {}
            if (old.get("grid") or {}).get("last_modified") and not force:
                hdrs["If-Modified-Since"] = old["grid"]["last_modified"]
            try:
                body, h = get(GRID_URL, expect=None, retries=0 if hdrs else 1, timeout=90, headers=hdrs)
            except FetchError as e:
                if e.status == 304:
                    body, h = None, {}
                else:
                    raise
            out["grid"]["checked_at"] = iso(now)
            if body is not None:
                hdr, rows = parse_grid(body.decode("ascii", "replace"))
                lm = h.get("last-modified")
                pub = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=UTC) if lm else now
                out["grid"].update({"last_modified": lm, "published": iso(pub)})
                n = 0
                for t in ref.get("towns", []):
                    tv = town_value(hdr, rows, t["lat"], t["lon"])
                    rec = out["towns"].setdefault(t["slug"], {})
                    if tv is None:
                        rec.pop("grid", None)
                        out["errors"].append(f"grid {t['slug']}: no water cell within {GRID_MAX_KM:.0f} km")
                        continue
                    c, d = tv
                    rec["grid"] = {"c": round(c, 2), "f": round(c * 9 / 5 + 32, 1), "km": round(d, 1), "published": iso(pub)}
                    n += 1
                log.append(f"grid: {n} towns, published {iso(pub)}")
            else:
                log.append("grid: not modified")
        except (FetchError, ValueError, KeyError) as e:
            out["errors"].append(f"grid: {e}")
    else:
        log.append("satellite files not due")
    for t in ref.get("towns", []):
        rec = out["towns"].setdefault(t["slug"], {})
        if t.get("coops"):
            try:
                body, _ = get(COOPS_URL.format(id=t["coops"]), expect="json", retries=0, timeout=20)
                c = parse_coops(json.loads(body))
                c["station"] = t["coops"]
                rec["coops"] = c
            except (FetchError, ValueError, KeyError) as e:
                out["errors"].append(f"coops {t['coops']} ({t['slug']}): {e}")
        try:
            body, _ = get(NWS_URL.format(lat=t["lat"], lon=t["lon"]), expect="json", retries=0, timeout=20,
                          headers={"Accept": "application/geo+json"})
            rec["alerts"] = parse_alerts(json.loads(body))
            rec["alerts_at"] = iso(now)
        except (FetchError, ValueError, KeyError) as e:
            out["errors"].append(f"nws {t['slug']}: {e}")
    log.append(f"coops/nws: {sum(1 for r in out['towns'].values() if r.get('alerts_at') == iso(now))} towns checked, "
               f"{sum(len(r.get('alerts') or []) for r in out['towns'].values() if r.get('alerts_at') == iso(now))} shoreline alerts")
    for line in log + [f"error: {e}" for e in out["errors"]]:
        print(line)
    if dry:
        return out
    save_json(OUT, out)
    if sat_due and lakes_out:
        save_json(LAKES_OUT, lakes_out, indent=None)
    # one row per town per satellite publication day (the start of a town history)
    HIST.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if HIST.exists():
        with HIST.open() as fh:
            seen = {(r[0], r[1]) for r in csv.reader(fh) if len(r) >= 3}
    new = []
    for slug, rec in out["towns"].items():
        g = rec.get("grid")
        if g:
            day = g["published"][:10]
            if (day, slug) not in seen:
                new.append([day, slug, g["f"]])
    if new:
        add_header = not HIST.exists()
        with HIST.open("a", newline="") as fh:
            w = csv.writer(fh)
            if add_header:
                w.writerow(["date", "town", "f"])
            w.writerows(sorted(new))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    run(force=a.force, dry=a.dry_run)


if __name__ == "__main__":
    main()
