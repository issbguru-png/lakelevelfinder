"""Great Lakes water temperature pages: /great-lakes/, /great-lakes/{lake}/ and /great-lakes/{lake}/{town}/.

Data: data/ref/greatlakes.json (lakes, towns, shore stations) and data/greatlakes/current.json (pipeline/greatlakes.py):
NOAA GLERL GLSEA lake-average surface temperature (daily, with normals from 1995 onward), the GLSEA grid value
nearest each town, NOAA CO-OPS shore stations, and NWS beach and shoreline alerts.
Rules: every value shows its date or time; stale values are flagged, then hidden; satellite and shore readings are
labelled as what they are; we describe the water, we never say whether to swim.
"""
import datetime as dt
import html
import math
from zoneinfo import ZoneInfo

from charts import line_chart

E = html.escape
GL_HUB = "/great-lakes/"
LAKE_DAYS_FLAG, LAKE_DAYS_HIDE = 4, 10       # lake-average date age (days): flag / hide
GRID_DAYS_FLAG, GRID_DAYS_HIDE = 3, 10       # town satellite value
COOPS_H_FLAG, COOPS_H_HIDE = 6, 48           # shore station
ALERTS_H_OK = 3                              # NWS alert check
TZ = {"IL": "America/Chicago", "WI": "America/Chicago", "MN": "America/Chicago", "IN": "America/Chicago",
      "MI": "America/Detroit", "OH": "America/New_York", "PA": "America/New_York", "NY": "America/New_York"}
LAKE_TZ = {"lake-michigan": "America/Chicago", "lake-superior": "America/Chicago"}
STATE_NAME = {"IL": "Illinois", "WI": "Wisconsin", "MN": "Minnesota", "IN": "Indiana", "MI": "Michigan", "OH": "Ohio",
              "PA": "Pennsylvania", "NY": "New York"}
GLSEA_URL = "https://coastwatch.glerl.noaa.gov/satellite-data-products/great-lakes-surface-environmental-analysis-glsea/"
GLSEA_STATS_URL = "https://coastwatch.glerl.noaa.gov/statistics/average-surface-water-temperature-glsea/"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def _dt(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _km_mi(k):
    return k * 0.621371


def _dist(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def _md(d):
    return f"{d.month:02d}-{d.day:02d}"


def _day(d):
    return f"{d:%b} {d.day}"


def _day_long(d):
    return f"{d:%B} {d.day}, {d.year}"


class GreatLakesPages:
    """Mixed into build.Site."""

    # ---------------------------------------------------------------- plan and data
    def greatlakes_plan(self):
        ref = self.load_ref("greatlakes.json") or {}
        cur = self.load_data_json("greatlakes/current.json") or {}
        self.gl_cur = self.load_data_json("greatlakes/lakes.json") or cur.get("lakes") or {}
        self.gl_towns_cur = cur.get("towns") or {}
        self.gl_lakes = [lk for lk in ref.get("lakes", []) if lk["slug"] in self.gl_cur]
        self.gl_lake = {lk["slug"]: lk for lk in self.gl_lakes}
        self.gl_towns = [t for t in ref.get("towns", []) if t["lake"] in self.gl_lake]
        self.gl_hist = {}
        p = self.data / "greatlakes" / "towns-history.csv"
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines()[1:]:
                parts = line.split(",")
                if len(parts) >= 3:
                    try:
                        self.gl_hist.setdefault(parts[1], []).append((dt.date.fromisoformat(parts[0]), float(parts[2])))
                    except ValueError:
                        pass
        if self.gl_lakes and not self.state_filter:
            self.planned.add(GL_HUB)
            self.planned |= {self.gl_lake_url(lk) for lk in self.gl_lakes}
            self.planned |= {self.gl_town_url(t) for t in self.gl_towns}

    def gl_lake_url(self, lk):
        return f"{GL_HUB}{lk['slug'] if isinstance(lk, dict) else lk}/"

    def gl_town_url(self, t):
        return f"{GL_HUB}{t['lake']}/{t['slug']}/"

    def gl_today(self, tzname="America/New_York"):
        return self.now.astimezone(ZoneInfo(tzname)).date()

    def gl_lake_view(self, lk):
        """Lake average: {"f", "date", "age", "stale", "normal", "delta", "chg7", "above_max", "below_min"} or None if too old."""
        c = self.gl_cur.get(lk["slug"]) or {}
        if c.get("f") is None or not c.get("date"):
            return None
        d = dt.date.fromisoformat(c["date"])
        age = (self.gl_today(LAKE_TZ.get(lk["slug"], "America/New_York")) - d).days
        if age > LAKE_DAYS_HIDE:
            return None
        n = (c.get("normal") or {}).get(_md(d))
        ser = c.get("series") or {}
        wk = ser.get((d - dt.timedelta(days=7)).isoformat())
        v = {"f": c["f"], "date": d, "age": age, "stale": age > LAKE_DAYS_FLAG, "normal": n, "chg7": None if wk is None else c["f"] - wk,
             "years": c.get("normal_years") or [1995, d.year - 1]}
        if n:
            v["delta"] = c["f"] - n[1]
            v["above_max"] = c["f"] > n[5]
            v["below_min"] = c["f"] < n[3]
        return v

    def gl_town_view(self, t):
        rec = self.gl_towns_cur.get(t["slug"]) or {}
        out = {}
        g = rec.get("grid")
        if g:
            pub = _dt(g["published"])
            age = (self.now - pub).total_seconds() / 86400
            if age <= GRID_DAYS_HIDE:
                out["grid"] = dict(g, pub=pub, stale=age > GRID_DAYS_FLAG, mi=_km_mi(g["km"]))
        c = rec.get("coops")
        if c:
            at = _dt(c["at"])
            h = (self.now - at).total_seconds() / 3600
            if h <= COOPS_H_HIDE:
                out["coops"] = dict(c, at_dt=at, stale=h > COOPS_H_FLAG)
        if rec.get("alerts_at") and (self.now - _dt(rec["alerts_at"])).total_seconds() / 3600 <= ALERTS_H_OK:
            out["alerts"] = [a for a in rec.get("alerts") or [] if not a.get("ends") or _dt(a["ends"]) > self.now]
            out["alerts_at"] = _dt(rec["alerts_at"])
        return out

    def gl_town_f(self, tv):
        if tv.get("grid"):
            return tv["grid"]["f"]
        if tv.get("coops"):
            return tv["coops"]["f"]
        return None

    # ---------------------------------------------------------------- words
    @staticmethod
    def gl_temp_word(f):
        return ("cold", "Cold water") if f < 60 else ("cool", "Cool water") if f < 70 else ("mild", "Mild water") if f < 80 else ("warm", "Warm water")

    def gl_vs_txt(self, v, short=False):
        if not v.get("normal"):
            return ""
        d = v["delta"]
        y0, y1 = v["years"]
        when = _day(v["date"])
        if abs(d) < 0.5:
            s = f"about normal for {when}"
        else:
            s = f"{abs(d):.1f} °F {'warmer' if d > 0 else 'colder'} than normal for {when}"
        if short:
            return s
        s += f" (the {y0}–{y1} middle value is {v['normal'][1]:.1f} °F)"
        if v.get("above_max"):
            s += f"; warmer than any {when} from {y0} to {y1}"
        elif v.get("below_min"):
            s += f"; colder than any {when} from {y0} to {y1}"
        return s

    def gl_time(self, t, tzname):
        z = t.astimezone(ZoneInfo(tzname))
        return (f'<time datetime="{t.strftime("%Y-%m-%dT%H:%M:%SZ")}">{z.strftime("%I:%M %p").lstrip("0")} {z.tzname()}, '
                f'{z:%b} {z.day}</time>')

    def gl_date(self, d):
        return f'<time datetime="{d.isoformat()}">{_day(d)}</time>'

    def gl_cold_note(self, f):
        if f < 70:
            return ('<p class="wx-sub">The National Weather Service warns that water below 70 °F can cause cold shock, '
                    'even on a warm day.</p>')
        return ""

    def gl_disclaimer(self):
        return (f'<div class="dwarn">{self.ico("shield")}<p>Water temperature changes with wind and upwelling, sometimes by 10–20 °F '
                'in a day near shore. Swim only at beaches where it is allowed, follow beach flags and lifeguards, and check the '
                f'National Weather Service before going in. {E(self.brand)} is independent and is not a government website. '
                'Do not use this page for navigation, flood or safety decisions.</p></div>')

    def gl_alerts_html(self, towns):
        """Shoreline alerts for these towns; None when the check is out of date for all of them."""
        rows, checked = [], []
        for t in towns:
            tv = self.gl_town_view(t)
            if "alerts" not in tv:
                continue
            checked.append(tv["alerts_at"])
            for a in tv["alerts"]:
                rows.append((t, a))
        if not checked:
            return None
        when = self.gl_time(max(checked), TZ.get(towns[0]["state"], "America/New_York"))
        if not rows:
            return (f'<p>No beach hazards, rip current or lakeshore flood alerts from the National Weather Service for '
                    f'{"this shore" if len(towns) == 1 else "these towns"} (checked {when}). Conditions can change quickly; '
                    f'see {self.ext("https://www.weather.gov/", "weather.gov")} before you go.</p>')
        seen, items = set(), []
        for t, a in rows:
            key = (a["event"], a.get("headline"))
            if key in seen:
                continue
            seen.add(key)
            items.append(f'<li><strong>{E(a["event"])}</strong>' + (f' · {E(a["headline"])}' if a.get("headline") else "")
                         + (f' ({self.ext(a["url"], "NWS alert")})' if a.get("url") else "") + "</li>")
        return f'<ul class="gl-al">{"".join(items)}</ul><p class="small muted">From the National Weather Service, checked {when}.</p>'

    # ---------------------------------------------------------------- shared blocks
    def gl_chart(self, lk, v):
        c = self.gl_cur.get(lk["slug"]) or {}
        ser = sorted((dt.date.fromisoformat(k), x) for k, x in (c.get("series") or {}).items())
        if len(ser) < 30:
            return ""
        d1 = ser[-1][0]
        d0 = d1 - dt.timedelta(days=364)
        pts = [(d, x) for d, x in ser if d >= d0]
        norm = []
        d = pts[0][0]
        while d <= d1:
            n = (c.get("normal") or {}).get(_md(d))
            if n:
                norm.append((d, n[1]))
            d += dt.timedelta(days=1)
        y0, y1 = (c.get("normal_years") or [1995, d1.year - 1])
        return line_chart(pts, title=f"{lk['name']} average surface temperature, last 12 months",
                          desc=f"Daily lake-average surface temperature in °F from {_day_long(pts[0][0])} to {_day_long(d1)}, "
                               f"with the {y0}–{y1} middle value for each date in grey.",
                          overlay=norm, overlay_label=f"Normal ({y0}–{y1} median)", line_label="This year",
                          unit="°F", label_dec=0, height=220, marks=False,
                          caption=f"NOAA GLERL GLSEA satellite analysis, lake-wide daily average. Last value {_day_long(d1)}.")

    def gl_month_table(self, lk):
        c = self.gl_cur.get(lk["slug"]) or {}
        mo = c.get("monthly") or {}
        if len(mo) < 12:
            return ""
        y0, y1 = c.get("normal_years") or [1995, 2025]
        this_year = self.gl_today().year
        hi = max(range(1, 13), key=lambda m: mo[str(m)]["avg"])
        lo = min(range(1, 13), key=lambda m: mo[str(m)]["avg"])
        rows = []

        def cell(x):
            return f'<td class="num">{x:.0f} °F</td>' if x is not None else '<td class="num">–</td>'
        for m in range(1, 13):
            r = mo[str(m)]
            mark = " mx" if m == hi else " mn" if m == lo else ""
            word = " (warmest)" if m == hi else " (coldest)" if m == lo else ""
            rows.append(f'<tr><th scope="row">{MONTHS[m - 1]}</th><td class="num{mark}">{r["avg"]:.0f} °F<span class="vh">{word}</span></td>'
                        + cell(r.get("last_year")) + cell(r.get("this_year"))
                        + f'<td class="num">{r["warmest"][0]:.0f} °F <small>{r["warmest"][1]}</small></td>'
                        + f'<td class="num">{r["coldest"][0]:.0f} °F <small>{r["coldest"][1]}</small></td></tr>')
        return ('<div class="tw"><table class="lt mt"><caption class="vh">' + E(lk["name"]) + ' average surface water temperature by month'
                f'</caption><thead><tr><th scope="col">Month</th><th scope="col" class="num">Average<small>{y0}–{y1}</small></th>'
                f'<th scope="col" class="num">{this_year - 1}</th><th scope="col" class="num">{this_year}</th>'
                '<th scope="col" class="num">Warmest</th><th scope="col" class="num">Coldest</th></tr></thead><tbody>'
                + "".join(rows) + "</tbody></table></div>"
                + f'<p class="small muted">The {this_year} column for {MONTHS[self.gl_today().month - 1]} covers the month so far. '
                'Warmest and coldest are the highest and lowest monthly averages since ' + str(y0) + '.</p>')

    def gl_town_card(self, t, dist=None):
        tv = self.gl_town_view(t)
        f = self.gl_town_f(tv)
        chips = ""
        if f is not None:
            k, _ = self.gl_temp_word(f)
            src = "near shore" if tv.get("grid") else "shore station"
            chips += f'<span class="chip chip--{k}">{f:.0f} °F {src}</span>'
            if tv.get("grid") and tv.get("coops"):
                chips += f'<span class="chip chip--ghost">{tv["coops"]["f"]:.0f} °F harbor</span>'
        else:
            chips += '<span class="chip chip--ghost">No current reading</span>'
        if tv.get("alerts"):
            chips += f'<span class="chip chip--high">{E(tv["alerts"][0]["event"])}</span>'
        meta = f'{E(STATE_NAME.get(t["state"], t["state"]))} · {E(self.gl_lake[t["lake"]]["name"])}'
        return (f'<li class="sc{" sc--d" if dist is not None else ""}">' + (f'<span class="sc__d">{dist:,.0f} mi</span>' if dist is not None else "")
                + f'<h3 class="sc__h">{self.a(self.gl_town_url(t), t["name"])}</h3><p class="sc__m">{meta}</p><div class="sc__c">{chips}</div></li>')

    def gl_sources(self):
        return (f'<p>Lake-wide averages and the near-shore values come from the {self.ext(GLSEA_URL, "Great Lakes Surface Environmental Analysis (GLSEA)")} '
                'by NOAA’s Great Lakes Environmental Research Laboratory: a daily map of surface temperature built from satellite '
                'images, about 1.8 km per cell, with cloudy areas filled from the most recent clear days. The normal for each date is the '
                f'middle value of every year since 1995 in NOAA’s {self.ext(GLSEA_STATS_URL, "daily lake averages")}. Shore readings come '
                f'from {self.ext("https://tidesandcurrents.noaa.gov/", "NOAA tide and water level stations")} in harbors, which often read '
                'colder than the main lake in late fall and warmer in spring. Beach alerts are from the '
                f'{self.ext("https://www.weather.gov/", "National Weather Service")}. Satellite values describe the top few millimetres of '
                'the water; deeper water and water stirred up by wind can be much colder.</p>')

    def gl_shell(self, crumbs, h1, aka, top, sections, toc, more):
        toc_html = "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc)
        jump = '<nav class="jump" aria-label="Jump to a section"><ul>' + toc_html + "</ul></nav>"
        return ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>{E(h1)}</h1><p class="aka">{aka}</p></header>'
                + top + jump + f'<div class="layout"><div class="main-col">{"".join(sections)}'
                + f'<nav class="xl" aria-label="Related"><h2>More</h2><p class="chips-l">{"".join(more)}</p></nav></div>'
                + f'<aside class="rail"><nav class="toc" aria-label="On this page"><h2>On this page</h2><ol>{toc_html}</ol></nav></aside></div>')

    # ---------------------------------------------------------------- lake page
    def gl_lake_page(self, lk):
        url = self.gl_lake_url(lk)
        name = lk["name"]
        tzn = LAKE_TZ.get(lk["slug"], "America/New_York")
        v = self.gl_lake_view(lk)
        c = self.gl_cur.get(lk["slug"]) or {}
        mo = c.get("monthly") or {}
        towns = [t for t in self.gl_towns if t["lake"] == lk["slug"]]
        crumbs = [("Home", "/"), ("Great Lakes water temperature", GL_HUB), (f"{name} water temperature", url)]
        graph, sections, toc = [], [], []

        def sec(sid, icon, h, sub, inner, label=None):
            if inner:
                sections.append(self.sec(sid, icon, h, sub, inner))
                toc.append((sid, label or h))

        if v:
            k, w = self.gl_temp_word(v["f"])
            pills = f'<span class="wx-pill wx-pill--{"off" if k in ("mild", "warm") else "base"}">{w}</span>'
            vs = self.gl_vs_txt(v)
            hero = (f'<section class="wx-now" aria-label="Lake-wide water temperature"><p class="wx-k">{self.ico("drop")}Lake-wide average</p>'
                    f'<p class="sc__c" style="margin-top:12px">{pills}</p>'
                    f'<p class="wx-big">{E(name)} is <strong><data class="gl-f" value="{v["f"]:.1f}">{v["f"]:.0f}&nbsp;°F</data></strong> '
                    f'<small>({(v["f"] - 32) * 5 / 9:.1f} °C)</small></p>'
                    f'<p class="wx-sub">Satellite average for {self.gl_date(v["date"])}' + (" (may be out of date)" if v["stale"] else "")
                    + (f". {E(vs[0].upper() + vs[1:])}." if vs else ".") + "</p>"
                    + (f'<p class="wx-sub">{"Up" if v["chg7"] > 0 else "Down"} {abs(v["chg7"]):.1f} °F in the last 7 days.</p>' if v.get("chg7") is not None and abs(v["chg7"]) >= 0.1 else "")
                    + self.gl_cold_note(v["f"]) + "</section>")
        else:
            hero = (f'<section class="wx-now wx-now--na" aria-label="Lake-wide water temperature"><p class="wx-k">{self.ico("drop")}Lake-wide average</p>'
                    '<span class="wx-pill wx-pill--na">Current temperature unknown</span><p class="wx-sub">The latest satellite analysis is more than '
                    f'{LAKE_DAYS_HIDE} days old, so it is not shown. See the {self.ext(GLSEA_URL, "NOAA GLSEA page")}.</p></section>')
        tv_all = [(t, self.gl_town_view(t)) for t in towns]
        with_f = sorted(((self.gl_town_f(tv), t) for t, tv in tv_all if self.gl_town_f(tv) is not None), key=lambda x: -x[0])
        side = ""
        if with_f:
            items = "".join(f'<li><span class="wk">{self.a(self.gl_town_url(t), t["name"])}</span><span class="wv">{f:.0f}<small>°F</small></span></li>'
                            for f, t in with_f[:6])
            side = (f'<div class="wx-side"><h2>{self.ico("loc")}Near shore today</h2><ul class="wx-m">{items}</ul>'
                    '<p class="wx-note">Satellite value nearest each town, or its NOAA harbor station. Warmest first.</p></div>')
        top = f'<div class="wx-hero{"" if side else " wx-hero--one"}">{hero}{side}</div>'
        # towns
        if towns:
            rows = []
            for t, tv in tv_all:
                g, co = tv.get("grid"), tv.get("coops")
                where = "at the shore" if g and g["mi"] < 1 else (f"{g['mi']:.0f} mi out" if g else "")
                gtxt = (f'{g["f"]:.0f} °F <small>{where}</small>' if g else "–")
                ctxt = (f'{co["f"]:.0f} °F <small>{self.gl_time(co["at_dt"], TZ.get(t["state"], tzn))}</small>' if co else "–")
                rows.append(f'<tr><th scope="row">{self.a(self.gl_town_url(t), t["name"] + ", " + t["state"])}</th>'
                            f'<td class="num">{gtxt}</td><td class="num">{ctxt}</td></tr>')
            pub = max((tv["grid"]["pub"] for _, tv in tv_all if tv.get("grid")), default=None)
            tbl = ('<div class="tw"><table class="lt mt"><caption class="vh">Water temperature by town</caption><thead><tr><th scope="col">Town</th>'
                   '<th scope="col" class="num">Near shore<small>satellite</small></th><th scope="col" class="num">Harbor station<small>NOAA</small></th>'
                   f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                   + (f'<p class="small muted">Satellite values from the GLSEA map published {self.gl_time(pub, tzn)}.</p>' if pub else ""))
            sec("towns", "loc", f"{E(name)} water temperature by town", "Near-shore satellite value and the NOAA harbor station, where there is one.",
                tbl, label="By town")
        ch = self.gl_chart(lk, v)
        sec("chart", "chart", "This year compared with normal", f"Lake-wide average, last 12 months, °F.", ch, label="Chart")
        sec("months", "cal", f"{E(name)} water temperature by month", "Monthly averages of the lake-wide value.", self.gl_month_table(lk), label="By month")
        al = self.gl_alerts_html(towns)
        sec("alerts", "flag", "Beach and shoreline alerts", "", al if al is not None else
            f'<p>The alert check is out of date. See {self.ext("https://www.weather.gov/", "weather.gov")} for beach hazards and rip current statements.</p>',
            label="Alerts")
        # questions
        qa = []
        if v:
            qa.append((f"How cold is {name} right now?",
                       f"The lake-wide surface average was {v['f']:.0f} °F ({(v['f'] - 32) * 5 / 9:.1f} °C) on {_day_long(v['date'])}, "
                       f"from NOAA’s daily satellite analysis" + (f", {self.gl_vs_txt(v, True)}" if v.get("normal") else "") + ". "
                       "Water near shore can be several degrees warmer or colder; see the town table on this page."))
        if len(mo) == 12:
            hi = max(range(1, 13), key=lambda m: mo[str(m)]["avg"])
            lo = min(range(1, 13), key=lambda m: mo[str(m)]["avg"])
            y0, y1 = c.get("normal_years") or [1995, 2025]
            qa.append((f"When is {name} warmest?",
                       f"{MONTHS[hi - 1]}, when the lake-wide surface averaged {mo[str(hi)]['avg']:.0f} °F from {y0} to {y1}. "
                       f"The warmest {MONTHS[hi - 1]} in that time averaged {mo[str(hi)]['warmest'][0]:.0f} °F ({mo[str(hi)]['warmest'][1]}). "
                       f"The coldest month is usually {MONTHS[lo - 1]} ({mo[str(lo)]['avg']:.0f} °F)."))
            warm = [m for m in range(1, 13) if mo[str(m)]["avg"] >= 65]
            qa.append((f"Is {name} warm enough to swim?",
                       (f"Only in high summer for most people: the lake-wide average reaches 65 °F or more in "
                        f"{' and '.join(MONTHS[m - 1] for m in warm)} in a typical year. " if warm else
                        f"The lake-wide average stays below 65 °F all year in a typical year. ")
                       + "Near-shore water can warm faster on calm sunny days, and an offshore wind can bring up cold water within hours. "
                       "Water below 70 °F can cause cold shock, so swim only at beaches where it is allowed."))
        qa.append((f"Where does this {name} water temperature come from?",
                   "From NOAA’s Great Lakes Surface Environmental Analysis (GLSEA), a daily satellite map of surface temperature, "
                   "and from NOAA harbor stations for the towns that have one. Each value on this page shows its own date or time."))
        sec("questions", "help", "Questions", "", f'<div class="qs">{self.faq_html(qa, graph)}</div>')
        sec("sources", "info", "About this data", "", self.gl_sources() + self.gl_disclaimer(), label="Data")
        more = [self.a(self.gl_lake_url(o), o["name"] + " water temperature") for o in self.gl_lakes if o["slug"] != lk["slug"]]
        more += [self.a(GL_HUB, "All Great Lakes"), self.a("/swim/", "Swimming holes")] if "/swim/" in self.planned else [self.a(GL_HUB, "All Great Lakes")]
        states = ", ".join(STATE_NAME[s] for s in lk.get("states") or [])
        aka = f'{E(states)} · {lk.get("area_sq_mi", 0):,} sq mi · deepest {lk.get("max_depth_ft", 0):,} ft'
        body = self.gl_shell(crumbs, f"{name} water temperature", aka, top, sections, toc, more)
        graph.append({"@type": "LakeBodyOfWater", "@id": self.site_url + url + "#lake", "name": name,
                      "sameAs": f"https://en.wikipedia.org/wiki/{name.replace(' ', '_')}"})
        title = f"{name} Water Temperature Today & by Month"
        desc = (f"{name} water temperature today: the lake-wide satellite average, near-shore values for {len(towns)} towns, "
                "normal for the date since 1995, monthly averages and beach alerts.")[:158]
        lm = v and dt.datetime.combine(v["date"], dt.time(12), tzinfo=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write(url, title, desc, self.with_sprite(body), crumbs=crumbs, lastmod=lm or None, group="greatlakes", graph=graph,
                   kind="greatlakes", body_class='class="pg-lake pg-dam"', css=("lake", "water"), about_id=self.site_url + url + "#lake")

    # ---------------------------------------------------------------- town page
    def gl_town_page(self, t):
        lk = self.gl_lake[t["lake"]]
        url = self.gl_town_url(t)
        tzn = TZ.get(t["state"], "America/New_York")
        name, lname = t["name"], lk["name"]
        tv = self.gl_town_view(t)
        lv = self.gl_lake_view(lk)
        crumbs = [("Home", "/"), ("Great Lakes water temperature", GL_HUB), (f"{lname} water temperature", self.gl_lake_url(lk)), (name, url)]
        graph, sections, toc = [], [], []

        def sec(sid, icon, h, sub, inner, label=None):
            if inner:
                sections.append(self.sec(sid, icon, h, sub, inner))
                toc.append((sid, label or h))

        g, co = tv.get("grid"), tv.get("coops")
        f = self.gl_town_f(tv)
        if f is not None:
            k, w = self.gl_temp_word(f)
            pills = f'<span class="wx-pill wx-pill--{"off" if k in ("mild", "warm") else "base"}">{w}</span>'
            if tv.get("alerts"):
                pills += f' <span class="wx-pill wx-pill--on">{E(tv["alerts"][0]["event"])}</span>'
            if g:
                where = "right off the shore" if g["mi"] < 1 else f"about {g['mi']:.0f} mile{'s' if round(g['mi']) != 1 else ''} offshore"
                line = (f'<p class="wx-big">{E(lname)} at {E(name)}: <strong><data class="gl-f" value="{g["f"]:.1f}">{g["f"]:.0f}&nbsp;°F</data></strong> '
                        f'<small>({g["c"]:.1f} °C)</small></p>'
                        f'<p class="wx-sub">Satellite surface temperature {where}, from the NOAA GLSEA map published {self.gl_time(g["pub"], tzn)}'
                        + (" (may be out of date)" if g["stale"] else "") + ".</p>")
            else:
                line = (f'<p class="wx-big">{E(lname)} at {E(name)}: <strong><data class="gl-f" value="{co["f"]:.1f}">{co["f"]:.0f}&nbsp;°F</data></strong></p>'
                        f'<p class="wx-sub">NOAA harbor station at {self.gl_time(co["at_dt"], tzn)}' + (" (may be out of date)" if co["stale"] else "") + ".</p>")
            if g and co:
                line += (f'<p class="wx-sub">The NOAA harbor station read {co["f"]:.0f} °F at {self.gl_time(co["at_dt"], tzn)}'
                         + (" (may be out of date)" if co["stale"] else "") + ". Harbor water often differs from the main lake.</p>")
            if lv:
                line += f'<p class="wx-sub">Lake-wide average {lv["f"]:.0f} °F on {self.gl_date(lv["date"])}' + (f", {E(self.gl_vs_txt(lv, True))}" if lv.get("normal") else "") + ".</p>"
            hero = (f'<section class="wx-now" aria-label="Water temperature"><p class="wx-k">{self.ico("drop")}Water temperature</p>'
                    f'<p class="sc__c" style="margin-top:12px">{pills}</p>{line}{self.gl_cold_note(f)}</section>')
        else:
            hero = (f'<section class="wx-now wx-now--na" aria-label="Water temperature"><p class="wx-k">{self.ico("drop")}Water temperature</p>'
                    '<span class="wx-pill wx-pill--na">No current reading</span><p class="wx-sub">Neither the satellite map nor a NOAA station has a '
                    f'recent value for {E(name)}. The {self.a(self.gl_lake_url(lk), lname + " page")} has the lake-wide average.</p></section>')
        m = []
        if g:
            m.append(("Near shore", f"{g['f']:.0f}", "°F"))
        if co:
            m.append(("Harbor", f"{co['f']:.0f}", "°F station"))
        if lv:
            m.append(("Lake average", f"{lv['f']:.0f}", "°F"))
            if lv.get("normal"):
                m.append(("Normal for the date", f"{lv['normal'][1]:.0f}", "°F lake-wide"))
        side = ""
        if m:
            tiles = "".join(f'<li><span class="wk">{E(a)}</span><span class="wv">{E(b)}<small>{E(cc)}</small></span></li>' for a, b, cc in m)
            note = ("NOAA station " + self.ext(f"https://tidesandcurrents.noaa.gov/stationhome.html?id={co['station']}", f"{co.get('name') or name} ({co['station']})", "ext src-link") + ". "
                    if co else "")
            side = f'<div class="wx-side"><h2>{self.ico("gauge")}Readings</h2><ul class="wx-m">{tiles}</ul><p class="wx-note">{note}Provisional data.</p></div>'
        top = f'<div class="wx-hero{"" if side else " wx-hero--one"}">{hero}{side}</div>'
        al = self.gl_alerts_html([t])
        sec("alerts", "flag", f"Beach alerts near {E(name)}", "", al if al is not None else
            f'<p>The alert check is out of date. See {self.ext("https://www.weather.gov/", "weather.gov")} for beach hazards and rip current statements.</p>',
            label="Alerts")
        hist = sorted(self.gl_hist.get(t["slug"]) or [])
        if len(hist) >= 2:
            rows = "".join(f'<tr><th scope="row">{self.gl_date(d)}</th><td class="num">{x:.0f} °F</td></tr>' for d, x in reversed(hist[-14:]))
            sec("recent", "cal", f"Recent days at {E(name)}", "Near-shore satellite value, one reading per day.",
                f'<div class="tw"><table class="lt"><caption class="vh">Recent water temperature at {E(name)}</caption><thead><tr>'
                f'<th scope="col">Day</th><th scope="col" class="num">Water</th></tr></thead><tbody>{rows}</tbody></table></div>', label="Recent days")
        sec("chart", "chart", f"{E(lname)} this year compared with normal", "Lake-wide average, last 12 months, °F.", self.gl_chart(lk, lv), label="Chart")
        sec("months", "cal", f"{E(lname)} water temperature by month", "Lake-wide monthly averages.", self.gl_month_table(lk), label="By month")
        near = sorted(((_dist((t["lat"], t["lon"]), (o["lat"], o["lon"])), o) for o in self.gl_towns if o["slug"] != t["slug"] and o["lake"] == t["lake"]),
                      key=lambda x: x[0])[:6]
        if near:
            sec("nearby", "map", f"Other {E(lname)} towns", "Straight-line distance.",
                '<ul class="sc-l">' + "".join(self.gl_town_card(o, d) for d, o in near) + "</ul>", label="Nearby")
        qa = []
        if f is not None:
            src = (f"the NOAA satellite map ({'right off the shore' if g and g['mi'] < 1 else 'the nearest lake cell'})" if g else "the NOAA harbor station")
            qa.append((f"What is the {lname} water temperature at {name} today?",
                       f"About {f:.0f} °F from {src}" + (f"; the harbor station read {co['f']:.0f} °F" if g and co else "")
                       + (f". The lake-wide average was {lv['f']:.0f} °F on {_day_long(lv['date'])}" if lv else "") + "."))
        mo = (self.gl_cur.get(lk["slug"]) or {}).get("monthly") or {}
        if len(mo) == 12:
            hi = max(range(1, 13), key=lambda x: mo[str(x)]["avg"])
            qa.append((f"When is the water warmest at {name}?",
                       f"Usually in {MONTHS[hi - 1]}, when {lname} averages {mo[str(hi)]['avg']:.0f} °F lake-wide. Near shore it can be warmer on "
                       "calm days and much colder after an offshore wind brings up deep water (upwelling)."))
        qa.append((f"Are there beach alerts at {name}?",
                   "This page lists beach hazards, rip current and lakeshore flood alerts from the National Weather Service when they are in effect. "
                   "Always follow beach flags and lifeguards on the day."))
        sec("questions", "help", "Questions", "", f'<div class="qs">{self.faq_html(qa, graph)}</div>')
        sec("sources", "info", "About this data", "", self.gl_sources() + self.gl_disclaimer(), label="Data")
        more = [self.a(self.gl_lake_url(lk), lname + " water temperature"), self.a(GL_HUB, "All Great Lakes")]
        if "/swim/" in self.planned:
            more.append(self.a("/swim/", "Swimming holes"))
        aka = f'{E(lname)} · {E(STATE_NAME.get(t["state"], t["state"]))}'
        body = self.gl_shell(crumbs, f"{lname} water temperature at {name}", aka, top, sections, toc, more)
        graph.append({"@type": "Place", "@id": self.site_url + url + "#place", "name": f"{name}, {STATE_NAME.get(t['state'], t['state'])}",
                      "geo": {"@type": "GeoCoordinates", "latitude": t["lat"], "longitude": t["lon"]},
                      "containedInPlace": {"@type": "LakeBodyOfWater", "name": lname}})
        title = f"{name} {lname} Water Temperature Today"
        if len(title) > 65:
            title = f"{name} Water Temperature Today"
        desc = (f"{lname} water temperature at {name}, {STATE_NAME.get(t['state'], t['state'])} today: near-shore satellite value"
                + (", NOAA harbor station" if t.get("coops") else "") + ", normal for the date, monthly averages and beach alerts.")[:158]
        lm = (g["pub"] if g else co["at_dt"] if co else None)
        self.write(url, title, desc, self.with_sprite(body), crumbs=crumbs, lastmod=lm.strftime("%Y-%m-%dT%H:%M:%SZ") if lm else None,
                   group="greatlakes", graph=graph, kind="greatlakes", body_class='class="pg-lake pg-dam"', css=("lake", "water"),
                   about_id=self.site_url + url + "#place")

    # ---------------------------------------------------------------- hub
    def gl_hub(self):
        crumbs = [("Home", "/"), ("Great Lakes water temperature", GL_HUB)]
        graph = []
        cards, views = [], []
        for lk in self.gl_lakes:
            v = self.gl_lake_view(lk)
            views.append((lk, v))
            if v:
                k, _ = self.gl_temp_word(v["f"])
                chips = f'<span class="chip chip--{k}">{v["f"]:.0f} °F lake-wide</span>'
                vs = self.gl_vs_txt(v, True)
                meta = f'{E(vs[0].upper() + vs[1:])}' if vs else f"On {_day(v['date'])}"
            else:
                chips, meta = '<span class="chip chip--ghost">Current temperature unknown</span>', ""
            n = sum(1 for t in self.gl_towns if t["lake"] == lk["slug"])
            cards.append(f'<li class="sc"><h3 class="sc__h">{self.a(self.gl_lake_url(lk), lk["name"])}</h3><p class="sc__m">{meta}</p>'
                         f'<div class="sc__c">{chips}<span class="chip chip--ghost">{n} towns</span></div></li>')
        dates = [v["date"] for _, v in views if v]
        summary = ""
        if dates:
            warm = max(((v["f"], lk) for lk, v in views if v), key=lambda x: x[0])
            cold = min(((v["f"], lk) for lk, v in views if v), key=lambda x: x[0])
            summary = ('<ul class="wx-sum">'
                       f'<li><span class="wv">{warm[0]:.0f} °F</span><span class="wk">warmest: {self.a(self.gl_lake_url(warm[1]), warm[1]["name"])}</span></li>'
                       f'<li><span class="wv">{cold[0]:.0f} °F</span><span class="wk">coldest: {self.a(self.gl_lake_url(cold[1]), cold[1]["name"])}</span></li>'
                       f'<li><span class="wv">{sum(1 for t in self.gl_towns if self.gl_town_f(self.gl_town_view(t)) is not None)}</span><span class="wk">shore towns with a reading</span></li></ul>')
        towns = ""
        for lk in self.gl_lakes:
            ts = [t for t in self.gl_towns if t["lake"] == lk["slug"]]
            towns += (f'<h3 class="gl-h3">{E(lk["name"])}</h3><ul class="st-g">'
                      + "".join(f'<li><a href="{self.gl_town_url(t)}">{E(t["name"])}<span>'
                                + (f'{self.gl_town_f(self.gl_town_view(t)):.0f} °F' if self.gl_town_f(self.gl_town_view(t)) is not None else "–")
                                + "</span></a></li>" for t in ts) + "</ul>")
        qa = []
        if dates:
            qa.append(("Which Great Lake is warmest right now?",
                       f"{warm[1]['name']}, at {warm[0]:.0f} °F lake-wide on {_day_long(max(dates))}. {cold[1]['name']} is the coldest at {cold[0]:.0f} °F. "
                       "Shallow Lake Erie warms first in spring and cools first in fall; deep Lake Superior stays cold all year."))
        qa.append(("Where does the Great Lakes water temperature come from?",
                   "From NOAA’s Great Lakes Surface Environmental Analysis (GLSEA), a daily satellite map of the lakes’ surface temperature, "
                   "and from NOAA harbor stations. Each value shows its own date or time."))
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + '<header class="lk-head"><h1>Great Lakes water temperatures today</h1></header>'
                '<p class="lead">The surface temperature of Lakes Michigan, Erie, Superior, Huron and Ontario from NOAA’s daily satellite '
                'analysis, compared with the normal for the date since 1995, plus near-shore values for shore towns and beach alerts '
                'from the National Weather Service.</p>' + summary
                + self.sec("lakes", "drop", "The five lakes", "", f'<ul class="sc-l sc-l--3">{"".join(cards)}</ul>')
                + self.sec("towns", "loc", "Water temperature by town", "Near-shore satellite value, or the NOAA harbor station.", towns)
                + self.sec("questions", "help", "Questions", "", f'<div class="qs">{self.faq_html(qa, graph)}</div>')
                + self.sec("sources", "info", "About this data", "", self.gl_sources() + self.gl_disclaimer()))
        lm = max(dates).isoformat() + "T12:00:00Z" if dates else None
        self.write(GL_HUB, "Great Lakes Water Temperatures Today: All Five Lakes",
                   "Great Lakes water temperatures today: lake-wide satellite averages for all five lakes, near-shore values for "
                   f"{len(self.gl_towns)} towns, normals and beach alerts.",
                   self.with_sprite(body), crumbs=crumbs, lastmod=lm, group="greatlakes", graph=graph, kind="hub",
                   body_class='class="pg-lake pg-dam"', css=("lake", "water"))

    def build_greatlakes(self):
        if GL_HUB not in self.planned:
            return
        for lk in self.gl_lakes:
            self.gl_lake_page(lk)
        for t in self.gl_towns:
            self.gl_town_page(t)
        self.gl_hub()
