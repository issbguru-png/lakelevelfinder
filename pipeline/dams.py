"""Dam generation (release) schedules and the river gauges (below each dam, at each swim spot) -> data/dams/current.json.

  python3 pipeline/dams.py               fetch every source, merge with the last good data, write data/dams/current.json
  python3 pipeline/dams.py --dry-run     fetch and print a summary, write nothing
  python3 pipeline/dams.py --only swpa   one source (swpa, lrn, sam, usgs)

Sources (all public pages; one polite request per page, honest User-Agent, no retries with other headers):
  swpa  Southwestern Power Administration "projected loading schedule", one text page per weekday
        (energy.gov/swpa/mon.htm ... sun.htm). 18 projects in OK, AR, MO, TX. MW per hour, "hour ending".
        The page also carries each plant's units, capacity (MW) and approximate full-power discharge (cfs).
  lrn   USACE Nashville District "Cumberland River Basin Project Generation Schedule" (preschedule.shtml):
        today and tomorrow, MW per hour ending 0100..2400, 8 projects. Reachable from US networks only.
  sam   USACE Mobile District "Hydropower Generation Schedules" (spatialdata.usace.army.mil/Hydropower): an
        ASP.NET form; one plant per postback; the latest posted day comes back first. 8 projects in GA, AL, FL.
  usgs  USGS Water Data OGC API latest-continuous: discharge (00060), gage height (00065) and water
        temperature (00010) at the gauge below each dam that has one mapped in data/ref/dams.json.

Rules:
  - A schedule day is stored under the calendar date the source prints. Days older than yesterday (local) are dropped.
  - A failed source never removes earlier data: the last good days stay, with their fetch time, and the error is kept.
  - Pages decide what "today" is at view time (site.js); a page never shows an older day as today's schedule.
"""
import argparse
import datetime as dt
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.common import DATA, REF, UTC, iso, load_json, save_json, utcnow  # noqa: E402
from pipeline.fetcher import USER_AGENT, FetchError, fetch as http_fetch  # noqa: E402
from pipeline.sources import SourceError, num  # noqa: E402
from pipeline.sources import usgs as usgs_src  # noqa: E402

OUT = DATA / "dams" / "current.json"
CENTRAL = "America/Chicago"
EASTERN = "America/New_York"
SWPA_DAY_URL = "https://www.energy.gov/swpa/{day}.htm"
SWPA_PUBLIC = "https://www.energy.gov/swpa/generation-schedules"
LRN_URL = "https://www.lrn-wc.usace.army.mil/preschedule.shtml"
SAM_URL = "https://spatialdata.usace.army.mil/Hydropower/"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MONTHS = {m: i for i, m in enumerate(("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST",
                                      "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"), 1)}
MAX_MW = 3000          # no single plant here is near this; a bigger number is a parse error


def text_of(body):
    return body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body


def hours24(vals, where):
    """24 hour-ending values (MW, None = blank). Anything else rejects the table."""
    if len(vals) != 24:
        raise SourceError(f"{where}: {len(vals)} hourly rows, expected 24")
    for v in vals:       # negative = pumping water back up (Carters is a pumped-storage plant)
        if v is not None and not (-MAX_MW <= v <= MAX_MW):
            raise SourceError(f"{where}: value {v} outside -{MAX_MW}..{MAX_MW} MW")
    return vals


# ---------------------------------------------------------------- SWPA
def parse_swpa(body):
    """SWPA day page -> {"date": "YYYY-MM-DD", "plants": {abbrev: {"mw": [24], "units", "capacity_mw", "full_cfs", "name"}}}"""
    t = html.unescape(text_of(body))
    m = re.search(r"<pre>(.*?)</pre>", t, re.S | re.I)
    if not m:
        raise SourceError("swpa: no <pre> block")
    pre = m.group(1)
    dm = re.search(r"PROJECTED LOADING SCHEDULE\s+[A-Z]+DAY\s+([A-Z]+)\s+(\d{1,2}),\s+(\d{4})", pre)
    if not dm or dm.group(1) not in MONTHS:
        raise SourceError("swpa: schedule date not found")
    day = dt.date(int(dm.group(3)), MONTHS[dm.group(1)], int(dm.group(2)))
    lines = pre.splitlines()
    head = next((ln.split() for ln in lines if ln.split()[:1] == ["HR"]), None)
    if not head or len(head) < 5:
        raise SourceError("swpa: header row 'HR ...' not found")
    cols = head[1:]
    rows = {}
    for ln in lines:
        p = ln.split()
        if len(p) == len(cols) + 1 and p[0].isdigit() and 1 <= int(p[0]) <= 24:
            rows[int(p[0])] = [num(x) for x in p[1:]]
    if sorted(rows) != list(range(1, 25)):
        raise SourceError(f"swpa: hours {sorted(rows)[:3]}..., expected 1..24")
    plants = {}
    for i, c in enumerate(cols):
        plants[c] = {"mw": hours24([rows[h][i] for h in range(1, 25)], f"swpa {c}")}
    # project table: No. Abbrev. Project State Units Capacity Discharge
    for ln in lines:
        pm = re.match(r"\s*(\d+)\s+([A-Z]{3})\s+(.+?)\s{2,}(\S.*?)\s{2,}(\d+)\s+([\d,]+)\s+([\d,]+)\s*$", ln)
        if not pm:
            continue
        no = int(pm.group(1))
        ab = pm.group(2)
        key = ab if ab in plants else (cols[no - 1] if 1 <= no <= len(cols) else None)  # the table says OZD, the grid OZK
        if key in plants:
            plants[key].update(name=pm.group(3).strip(), units=int(pm.group(5)),
                               capacity_mw=num(pm.group(6)), full_cfs=num(pm.group(7)))
    return {"date": day.isoformat(), "plants": plants}


def fetch_swpa(now, get=None):
    """Today's and tomorrow's weekday pages (Central time). A page whose printed date is not that day is last
    week's file and is ignored."""
    get = get or http_fetch
    local = now.astimezone(ZoneInfoCached.get(CENTRAL)).date()
    out, errors = {}, []
    for d in (local, local + dt.timedelta(days=1)):
        url = SWPA_DAY_URL.format(day=WEEKDAYS[d.weekday()])
        try:
            body, _ = get(url, expect="html")
            p = parse_swpa(body)
        except (FetchError, SourceError) as e:
            errors.append(f"{url}: {e}")
            continue
        if p["date"] != d.isoformat():
            continue          # not posted yet (still last week's page)
        for ab, rec in p["plants"].items():
            r = out.setdefault(ab, {"days": {}, "tz": CENTRAL, "url": url})
            r["days"][p["date"]] = rec["mw"]
            r["plant"] = {k: rec.get(k) for k in ("name", "units", "capacity_mw", "full_cfs") if rec.get(k) is not None}
    return out, errors


# ---------------------------------------------------------------- LRN (Nashville)
def parse_lrn(body):
    """preschedule.shtml -> {"note_units": {project: [lo, hi]}, "days": {date: {project: [24]}}}"""
    t = html.unescape(text_of(body))
    days = {}
    for tb in re.findall(r"<table\b.*?</table>", t, re.S | re.I):
        ths = [re.sub(r"<[^>]+>|\s+", " ", x).strip() for x in re.findall(r'<th scope="col">(.*?)</th>', tb, re.S)]
        if not ths:
            continue
        dm = re.fullmatch(r"(\d{2})([A-Z][a-z]{2})(\d{4})", ths[0])
        if not dm:
            continue
        mon = {m[:3].title(): i for m, i in MONTHS.items()}.get(dm.group(2))
        day = dt.date(int(dm.group(3)), mon, int(dm.group(1))).isoformat()
        names = ths[1:]
        rows = {}
        for hr, cells in re.findall(r'<tr><th scope="row">(\d{4})</th>(.*?)</tr>', tb, re.S):
            vals = [num(re.sub(r"<[^>]+>", "", c)) for c in re.findall(r"<td>(.*?)</td>", cells, re.S)]
            if len(vals) != len(names):
                raise SourceError(f"lrn: row {hr} has {len(vals)} cells for {len(names)} projects")
            rows[int(hr) // 100] = vals
        if sorted(rows) != list(range(1, 25)):
            raise SourceError(f"lrn: {day}: hours {sorted(rows)[:3]}..., expected 1..24")
        days[day] = {n: hours24([rows[h][i] for h in range(1, 25)], f"lrn {n}") for i, n in enumerate(names)}
    if not days:
        raise SourceError("lrn: no schedule table found")
    note = {}
    for name, lo, hi in re.findall(r"([A-Z][A-Za-z .]+?)\s+(?:Megawatts \(MW\)|MW) ranging from (\d+)\s*-\s*(\d+) indicate 1 unit", t):
        note[name.strip()] = [int(lo), int(hi)]
    return {"note_units": note, "days": days}


def fetch_lrn(now, get=None):
    get = get or http_fetch
    try:
        body, _ = get(LRN_URL, expect="html")
        p = parse_lrn(body)
    except (FetchError, SourceError) as e:
        return {}, [f"{LRN_URL}: {e}"]
    out = {}
    for day, projects in p["days"].items():
        for name, mw in projects.items():
            r = out.setdefault(name, {"days": {}, "tz": CENTRAL, "url": LRN_URL})
            r["days"][day] = mw
            if name in p["note_units"]:
                r["one_unit_mw"] = p["note_units"][name]
    return out, []


# ---------------------------------------------------------------- SAM (Mobile)
def _hidden(t):
    return {n: html.unescape(v) for n, v in re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', t)}


def _options(t, name):
    m = re.search(rf'<select name="{name}".*?</select>', t, re.S)
    if not m:
        return [], None
    opts = re.findall(r'<option( selected="selected")? value="([^"]*)">([^<]*)</option>', m.group(0))
    return [(v, lab.strip()) for _, v, lab in opts if v != "0"], next((v for s, v, _ in opts if s and v != "0"), None)


def parse_sam(body):
    """One postback response -> {"date": "YYYY-MM-DD" or None, "tz": ..., "mw": [24] or None, "dates": [...]}"""
    t = text_of(body)
    dates, sel = _options(t, "Date_Selector")
    out = {"dates": [v for v, _ in dates], "date": None, "tz": None, "mw": None}
    if sel:
        m, d, y = (int(x) for x in sel.split("/"))
        out["date"] = dt.date(y, m, d).isoformat()
    tb = re.search(r'<table class="thetable".*?</table>\s*</div>', t, re.S)
    if not tb:
        return out
    tzm = re.search(r"Time \((Eastern|Central)\)", tb.group(0))
    if not tzm:
        raise SourceError("sam: schedule table without 'Time (Eastern|Central)'")
    out["tz"] = EASTERN if tzm.group(1) == "Eastern" else CENTRAL
    rows = re.findall(r'<td class="field1">\s*([^<]+?)\s*</td><td class="field2">\s*([^<]*?)\s*</td>', tb.group(0))
    starts = []
    vals = []
    for span, v in rows:
        sm = re.match(r"(\d{1,2}):00 (am|pm)\s*-", span)
        if not sm:
            raise SourceError(f"sam: bad time cell {span!r}")
        h = int(sm.group(1)) % 12 + (12 if sm.group(2) == "pm" else 0)
        starts.append(h)
        vals.append(num(v))
    if starts != list(range(24)):
        raise SourceError(f"sam: hours {starts[:4]}..., expected 0..23")
    out["mw"] = hours24(vals, "sam")
    return out


def sam_post(fields, timeout=40):
    req = urllib.request.Request(SAM_URL, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FetchError(f"sam POST: {e}") from None


def fetch_sam(now, plants, get=None, post=None):
    """plants: {plant_value: dam_key}. Per plant: postback for the plant (the latest posted day comes back), then the
    day before it as well when that latest day is after today (tomorrow is posted around 4 pm CT)."""
    get, post = get or http_fetch, post or sam_post
    out, errors = {}, []
    try:
        form, _ = get(SAM_URL, expect="html")
        form = text_of(form)
    except FetchError as e:
        return {}, [f"{SAM_URL}: {e}"]
    for value, key in plants.items():
        try:
            f = dict(_hidden(form), __EVENTTARGET="Plant_Selector", __EVENTARGUMENT="", Plant_Selector=value)
            t1 = text_of(post(f))
            p1 = parse_sam(t1)
            got = [p1]
            today = now.astimezone(ZoneInfoCached.get(p1.get("tz") or EASTERN)).date().isoformat()
            if p1["date"] and p1["date"] > today:
                want = next((d for d in p1["dates"] if _us_date(d) == today), None)
                if want:
                    f2 = dict(_hidden(t1), __EVENTTARGET="Date_Selector", __EVENTARGUMENT="", Plant_Selector=value,
                              Date_Selector=want)
                    got.append(parse_sam(post(f2)))
            for p in got:
                if p["date"] and p["mw"]:
                    r = out.setdefault(key, {"days": {}, "tz": p["tz"], "url": SAM_URL})
                    r["days"][p["date"]] = p["mw"]
        except (FetchError, SourceError, ValueError) as e:
            errors.append(f"sam plant {value} ({key}): {e}")
    return out, errors


def _us_date(s):
    m, d, y = (int(x) for x in s.split("/"))
    return dt.date(y, m, d).isoformat()


# ---------------------------------------------------------------- USGS gauges
GAUGE_PARAMS = ("00060", "00065", "00010")


def parse_gauges(rows, wanted):
    """latest-continuous rows -> {site: {param: {"value", "unit", "at"}}} for wanted sites (newest value per param)."""
    out = {}
    for r in rows:
        s = r["monitoring_location_id"]
        if s not in wanted or str(r.get("parameter_code")) not in GAUGE_PARAMS:
            continue
        v = num(r.get("value"))
        if v is None:
            continue
        p = str(r["parameter_code"])
        cur = out.setdefault(s, {}).get(p)
        t = r["time"]
        if cur is None or t > cur["at"]:
            out[s][p] = {"value": v, "unit": r.get("unit_of_measure"), "at": iso(dt.datetime.fromisoformat(t.replace("Z", "+00:00"))),
                         "approval": r.get("approval_status")}
    return out


def fetch_gauges(by_state, get=None):
    """by_state: {state_code: set(site ids)} -> ({site: {param: reading}}, errors). One paged request per state."""
    out, errors = {}, []
    for st, sites in sorted(by_state.items()):
        name = usgs_src.STATE_NAMES.get(st)
        if not name:
            errors.append(f"usgs: unknown state {st}")
            continue
        try:
            rows = usgs_src.get_all(usgs_src.latest_url(name, set(GAUGE_PARAMS)), get)
            out.update(parse_gauges(rows, sites))
        except (FetchError, SourceError) as e:
            errors.append(f"usgs {st}: {e}")
    return out, errors


# ---------------------------------------------------------------- merge and write
class ZoneInfoCached:
    _z = {}

    @classmethod
    def get(cls, name):
        from zoneinfo import ZoneInfo
        if name not in cls._z:
            cls._z[name] = ZoneInfo(name)
        return cls._z[name]


def merge(prev, fresh, now, dams):
    """prev/fresh: {dam_id: {...}}. Fresh days overwrite the same dates; days before yesterday (dam's local time)
    are dropped; a dam with no fresh data keeps its previous record."""
    out = {}
    for d in dams:
        did = d["id"]
        old, new = (prev or {}).get(did) or {}, fresh.get(did)
        rec = dict(old)
        if new:
            days = dict(old.get("days") or {})
            days.update(new["days"])
            rec.update({k: v for k, v in new.items() if k != "days"})
            rec["days"] = days
            rec["fetched_at"] = iso(now)
        if rec.get("days"):
            tz = ZoneInfoCached.get(rec.get("tz") or d.get("tz") or CENTRAL)
            keep_from = (now.astimezone(tz).date() - dt.timedelta(days=1)).isoformat()
            rec["days"] = {k: v for k, v in sorted(rec["days"].items()) if k >= keep_from}
        if rec:
            out[did] = rec
    return out


def load_dams():
    return load_json(REF / "dams.json", []) or []


def run(now, only=None, get=None, post=None, dry=False):
    dams = load_dams()
    prev = load_json(OUT, {}) or {}
    fresh, errors = {}, {}
    by_code = {}
    for d in dams:
        s = d.get("schedule") or {}
        if s.get("source"):
            by_code.setdefault(s["source"], {})[str(s["code"])] = d["id"]
    jobs = {"swpa": lambda: fetch_swpa(now, get), "lrn": lambda: fetch_lrn(now, get),
            "sam": lambda: fetch_sam(now, {c: c for c in by_code.get("sam", {})}, get, post)}
    for src, job in jobs.items():
        if only and only != src:
            continue
        got, errs = job()
        if errs:
            errors[src] = errs
        for code, rec in got.items():
            did = by_code.get(src, {}).get(str(code))
            if did:
                fresh[did] = dict(rec, source=src)
    sched = merge(prev.get("schedules"), fresh, now, dams)
    for src in jobs:
        if only and only != src:
            continue
        n = sum(1 for d in dams if (d.get("schedule") or {}).get("source") == src)
        ok = sum(1 for did in fresh if (by_code.get(src) and did in by_code[src].values()))
        print(f"{src}: {ok}/{n} dams updated" + (f"; errors: {errors[src]}" if src in errors else ""))
    gauges = dict(prev.get("gauges") or {})
    if not only or only == "usgs":
        want = {}
        for d in dams + (load_json(REF / "swim.json", []) or []):
            g = d.get("gauge") or {}
            if g.get("site"):
                want.setdefault(g.get("state") or d["state"], set()).add(g["site"])
        got, errs = fetch_gauges(want, get)
        if errs:
            errors["usgs"] = errs
        gauges.update(got)
        print(f"usgs: {len(got)}/{sum(len(v) for v in want.values())} gauges" + (f"; errors: {errs}" if errs else ""))
    out = {"generated_at": iso(now), "schedules": sched, "gauges": gauges,
           "errors": {k: v for k, v in errors.items()}, "sources": {
               "swpa": SWPA_PUBLIC, "lrn": LRN_URL, "sam": SAM_URL}}
    if not dry:
        save_json(OUT, out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", choices=("swpa", "lrn", "sam", "usgs"))
    a = ap.parse_args(argv)
    run(utcnow(), a.only, dry=a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
