"""Build data/ref/swim.json (swim spots) from researched spot lists.

  python3 tools/swim_map.py IN_DIR [--cache DIR]

IN_DIR holds one JSON array per state (fields: name, state, type, water, lake_name, county, near_town, lat, lon,
managed_by, access, season, swim_rules, official_url, verified_text, coord_source, optional geocode). Each spot gets:
  - coordinates: kept if given; else OpenStreetMap Nominatim (one request per second, honest User-Agent, cached);
  - lake_id: a lake swim area is linked to our lake page by name (same state), else to a live lake within 5 km;
  - gauge: the nearest active USGS stream or spring gauge within 30 km whose name shares the water body's main word
    (discharge 00060 or water temperature 00010 reported in the last 3 days). No match -> no gauge (page says so).
Spots without trustworthy coordinates are left out (listed at the end).
"""
import argparse
import datetime as dt
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build import Site  # noqa: E402  (url_slug only)

UA = "LakeLevelFinder/1.0 (+https://lakelevelfinder.com/about/)"
STATE_NAMES = {"TX": "Texas", "CA": "California", "AZ": "Arizona", "AR": "Arkansas", "MO": "Missouri", "OK": "Oklahoma",
               "TN": "Tennessee", "GA": "Georgia", "NC": "North Carolina", "FL": "Florida"}
STOP = {"river", "creek", "spring", "springs", "lake", "the", "fork", "north", "south", "east", "west", "middle", "and",
        "run", "blue", "falls", "pool", "branch", "big", "little", "upper", "lower", "state", "park", "of", "at", "reservoir"}


def get(url, timeout=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
        return r.read()


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split()


def key_words(water):
    return [w for w in norm(re.sub(r"\(.*?\)", "", water or "")) if w not in STOP and len(w) > 2]


def geocode(q, cache):
    if q in cache:
        return cache[q]
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({"q": q, "format": "json", "limit": 1, "countrycodes": "us"})
    time.sleep(1.1)
    try:
        r = json.loads(get(url, 30))
        cache[q] = [round(float(r[0]["lat"]), 4), round(float(r[0]["lon"]), 4), r[0].get("display_name")] if r else None
    except Exception as e:  # noqa: BLE001
        print(f"  geocode failed for {q!r}: {e}", file=sys.stderr)
        cache[q] = None
    return cache[q]


def state_gauges(st, cache_dir):
    p = cache_dir / f"ws-{st}.json"
    if not p.exists():
        url = (f"https://waterservices.usgs.gov/nwis/iv/?format=json&stateCd={st.lower()}&parameterCd=00060,00010"
               "&siteStatus=active&siteType=ST,SP")
        print(f"  fetching USGS active gauges for {st}…")
        for attempt in range(3):
            try:
                p.write_bytes(get(url, 600))
                break
            except (TimeoutError, OSError) as e:
                print(f"  {st}: {e}; retrying", file=sys.stderr)
                time.sleep(10)
        else:
            raise SystemExit(f"USGS gauge list for {st} failed 3 times")
    d = json.loads(p.read_text())
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)).isoformat()[:16]
    out = {}
    for ts in d["value"]["timeSeries"]:
        si = ts["sourceInfo"]
        code = si["siteCode"][0]["value"]
        g = si["geoLocation"]["geogLocation"]
        par = ts["variable"]["variableCode"][0]["value"]
        v = ts["values"][0]["value"]
        s = out.setdefault(code, {"name": si["siteName"], "lat": g["latitude"], "lon": g["longitude"], "params": set()})
        if v and v[-1]["dateTime"][:16] >= since and float(v[-1]["value"]) > -9999:
            s["params"].add(par)
    return {k: v for k, v in out.items() if v["params"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("in_dir")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    src = Path(a.in_dir)
    cache_dir = Path(a.cache) if a.cache else src / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    gcache_p = cache_dir / "geocode.json"
    gcache = json.loads(gcache_p.read_text()) if gcache_p.exists() else {}
    lakes = json.loads((ROOT / "data" / "ref" / "lakes.json").read_text())
    live = [lk for lk in lakes if lk.get("page") in ("live", "profile")]
    spots, dropped, ids = [], [], set()
    gauges = {}
    for f in sorted(src.glob("*.json")):
        for r in json.loads(f.read_text()):
            if "name" not in r:
                continue
            st = r["state"]
            lat, lon = r.get("lat"), r.get("lon")
            csrc = r.get("coord_source")
            precision = "spot"
            if r.get("force_town"):          # a name lookup found the wrong place: use the town, marked approximate
                lat = lon = None
            if lat is None or lon is None and not r.get("force_town"):
                sn = STATE_NAMES.get(st, st)
                base = re.sub(r"\s*\(.*?\)", "", r["name"]).strip()
                park = re.sub(r"\b(swim beach|swim area|swimming area|swim lagoon|day-use beach|beach|shoreline|swimming holes?)\b", "", base, flags=re.I).strip(" -")
                tries = [r.get("geocode"), f"{r['name']}, {sn}", f"{base}, {sn}", f"{park}, {sn}"]
                m = re.search(r"\(([^)]+)\)", r["name"])
                if m:
                    tries.append(f"{m.group(1)}, {sn}")
                g = None
                for q in ([] if r.get("force_town") else [t for t in tries if t]):
                    g = geocode(q, gcache)
                    if g:
                        break
                if not g and r.get("near_town"):
                    g = geocode(f"{r['near_town'].split('/')[0].strip()}, {sn}", gcache)
                    precision = "town"
                if not g:
                    dropped.append((r["name"], st, "no coordinates"))
                    continue
                lat, lon, csrc = g[0], g[1], "OpenStreetMap Nominatim: " + (g[2] or "")[:80]
            sid = Site.url_slug(r["name"])[:60].strip("-")
            if sid in ids:
                sid = f"{sid}-{Site.url_slug(r.get('near_town') or st)}"
            ids.add(sid)
            # lake link
            lake_id = None
            ln = norm(r.get("lake_name") or "")
            if ln:
                for lk in live:
                    if st in (lk.get("states") or [lk["state"]]) and (
                            norm(lk["name"]) == ln or any(norm(x) == ln for x in lk.get("aliases") or [])
                            or " ".join(ln) in " ".join(norm(lk["name"]))):
                        lake_id = lk["id"]
                        break
            if not lake_id and "lake" in (r.get("type") or ""):
                near = sorted((km((lat, lon), (lk["lat"], lk["lon"])), lk["id"]) for lk in live if lk.get("lat") is not None)
                if near and near[0][0] <= 5:
                    lake_id = near[0][1]
            # gauge
            if st not in gauges:
                gauges[st] = state_gauges(st, cache_dir)
            # Rules: a lake swim area gets no river gauge (its lake page has the level; river gauges sit above or below
            # the dam). A "fork" gauge needs "fork" in the water name. Within 20 km. Names made only of generic words
            # ("Blue Spring") need the whole phrase in the gauge name, within 3 km.
            water = re.sub(r"\(.*?\)", "", r.get("water") or "")
            words = key_words(water) or key_words(r["name"])
            phrase = " ".join(norm(water))
            best = None
            lake_spot = "lake" in (r.get("type") or "")
            for code, gs in (gauges[st].items() if precision == "spot" and not lake_spot else []):
                dkm = km((lat, lon), (gs["lat"], gs["lon"]))
                gname = " ".join(norm(gs["name"]))
                if dkm > 20 or ("fork" in gname.split() and "fork" not in phrase.split()):
                    continue
                gw = set(gname.split())
                ok = any(w in gw for w in words) if words else (phrase and phrase in gname and dkm <= 3)
                if ok and (best is None or dkm < best[0]):
                    best = (dkm, code, gs)
            gauge = None
            if best:
                gauge = {"site": "USGS-" + best[1], "state": st, "name": best[2]["name"], "dist_km": round(best[0], 1),
                         "params": sorted(best[2]["params"])}
            spots.append({
                "id": sid, "name": r["name"], "state": st, "type": r.get("type"), "water": r.get("water"),
                "lake_id": lake_id, "county": r.get("county"), "near_town": r.get("near_town"), "lat": lat, "lon": lon,
                "managed_by": r.get("managed_by"), "access": r.get("access"), "season": r.get("season"),
                "rules": r.get("swim_rules"), "official_url": r.get("official_url"),
                "verified": bool(r.get("verified_text")), "coord_source": csrc, "coord_precision": precision, "gauge": gauge})
    gcache_p.write_text(json.dumps(gcache, indent=1))
    out = ROOT / "data" / "ref" / "swim.json"
    out.write_text(json.dumps(spots, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(spots)} spots -> {out.relative_to(ROOT)}; with gauge {sum(1 for s in spots if s['gauge'])}, "
          f"with lake {sum(1 for s in spots if s['lake_id'])}")
    for d in dropped:
        print("  dropped:", *d)


if __name__ == "__main__":
    sys.exit(main())
