"""Swim spot pages: /swim/, /swim/{state}/, /swim/{state}/{spot}/ and /swimming-holes-near/{city}/.

Data: data/ref/swim.json (tools/swim_map.py: researched spots, each with the operator's page), the USGS gauge
readings in data/dams/current.json (pipeline/dams.py fetches the swim gauges too), data/ref/flow_stats.json
(typical flow for the date), and the lake pages.
Rules: every reading shows its time; past 6 h it is flagged, past 48 h it is not shown; we never say a spot is
"safe" or "open": the operator decides that, and every spot page links to the operator's page.
"""
import datetime as dt
import html
import math
import re
from zoneinfo import ZoneInfo

from dampages import range_bar

E = html.escape
HUB = "/swim/"
CITY_MAX_MI = 120
STATE_TZ = {"TX": "America/Chicago", "OK": "America/Chicago", "AR": "America/Chicago", "MO": "America/Chicago",
            "TN": "America/Chicago", "GA": "America/New_York", "NC": "America/New_York", "FL": "America/New_York",
            "CA": "America/Los_Angeles", "AZ": "America/Phoenix"}
# metro centres (city hall area), for "swimming holes near {city}" distances only
CITIES = {
    "austin-tx": ("Austin", "TX", 30.2672, -97.7431), "san-antonio-tx": ("San Antonio", "TX", 29.4241, -98.4936),
    "houston-tx": ("Houston", "TX", 29.7604, -95.3698), "dallas-tx": ("Dallas", "TX", 32.7767, -96.7970),
    "fort-worth-tx": ("Fort Worth", "TX", 32.7555, -97.3308), "waco-tx": ("Waco", "TX", 31.5493, -97.1467),
    "atlanta-ga": ("Atlanta", "GA", 33.7490, -84.3880), "raleigh-nc": ("Raleigh", "NC", 35.7796, -78.6382),
    "durham-nc": ("Durham", "NC", 35.9940, -78.8986), "charlotte-nc": ("Charlotte", "NC", 35.2271, -80.8431),
    "asheville-nc": ("Asheville", "NC", 35.5951, -82.5515), "nashville-tn": ("Nashville", "TN", 36.1627, -86.7816),
    "knoxville-tn": ("Knoxville", "TN", 35.9606, -83.9207), "chattanooga-tn": ("Chattanooga", "TN", 35.0456, -85.3097),
    "little-rock-ar": ("Little Rock", "AR", 34.7465, -92.2896), "fayetteville-ar": ("Fayetteville", "AR", 36.0626, -94.1574),
    "springfield-mo": ("Springfield", "MO", 37.2090, -93.2923), "st-louis-mo": ("St. Louis", "MO", 38.6270, -90.1994),
    "tulsa-ok": ("Tulsa", "OK", 36.1540, -95.9928), "oklahoma-city-ok": ("Oklahoma City", "OK", 35.4676, -97.5164),
    "sacramento-ca": ("Sacramento", "CA", 38.5816, -121.4944), "fresno-ca": ("Fresno", "CA", 36.7378, -119.7871),
    "redding-ca": ("Redding", "CA", 40.5865, -122.3917), "san-francisco-ca": ("San Francisco", "CA", 37.7749, -122.4194),
    "phoenix-az": ("Phoenix", "AZ", 33.4484, -112.0740), "flagstaff-az": ("Flagstaff", "AZ", 35.1983, -111.6513),
    "tucson-az": ("Tucson", "AZ", 32.2226, -110.9747), "orlando-fl": ("Orlando", "FL", 28.5384, -81.3789),
    "tampa-fl": ("Tampa", "FL", 27.9506, -82.4572), "gainesville-fl": ("Gainesville", "FL", 29.6516, -82.3248),
    "jacksonville-fl": ("Jacksonville", "FL", 30.3322, -81.6557), "tallahassee-fl": ("Tallahassee", "FL", 30.4383, -84.2807),
}
TYPE_WORD = {"spring pool": "Spring", "spring-fed river": "Spring-fed river", "river": "River", "creek": "Creek",
             "lake swim beach": "Lake swim area", "waterfall pool": "Waterfall pool"}


def mi(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def f_of(c):
    return c * 9 / 5 + 32


class SwimPages:
    """Mixed into build.Site."""

    def swim_plan(self):
        raw = self.load_ref("swim.json") or []
        self.flow_stats = self.load_ref("flow_stats.json") or {}
        self.spots = [s for s in raw if s.get("lat") is not None and s.get("state") in self.states
                      and s.get("published", True) is not False]
        self.swim_states = sorted({s["state"] for s in self.spots}, key=lambda c: self.states[c]["name"])
        self.swim_cities = {}
        for slug, (name, st, la, lo) in CITIES.items():
            near = sorted(((mi((la, lo), (s["lat"], s["lon"])), s) for s in self.spots), key=lambda x: x[0])
            near = [(d, s) for d, s in near if d <= CITY_MAX_MI]
            if len(near) >= 4:
                self.swim_cities[slug] = (name, st, la, lo, near)
        self.spots_by_lake = {}
        for s in self.spots:
            if s.get("lake_id"):
                self.spots_by_lake.setdefault(s["lake_id"], []).append(s)
        if self.spots and not self.state_filter:
            self.planned.add(HUB)
            self.planned |= {self.swim_state_url(c) for c in self.swim_states}
            self.planned |= {self.spot_url(s) for s in self.spots}
            self.planned |= {f"/swimming-holes-near/{c}/" for c in self.swim_cities}

    def swim_state_url(self, code):
        return f"{HUB}{self.states[code]['slug']}/"

    def spot_url(self, s):
        return f"{self.swim_state_url(s['state'])}{s['id']}/"

    # ---------------------------------------------------------------- conditions
    def spot_reading(self, s):
        """{"cfs", "temp_c", "stage_ft", "at", "stale", "typical": (p25, p50, p75) or None} or None."""
        g = s.get("gauge") or {}
        r = self.dam_gauges.get(g.get("site") or "") or {}
        out, latest = {}, None
        for p, k in (("00060", "cfs"), ("00010", "temp_c"), ("00065", "stage_ft")):
            x = r.get(p)
            if not x:
                continue
            t = dt.datetime.fromisoformat(x["at"].replace("Z", "+00:00"))
            if (self.now - t).total_seconds() / 3600 > 48:
                continue
            out[k] = x["value"]
            latest = t if latest is None or t > latest else latest
        if not out:
            return None
        out["at"] = latest
        out["stale"] = (self.now - latest).total_seconds() / 3600 > 6
        st = self.flow_stats.get(g.get("site"))
        out["typical"] = None
        if st and out.get("cfs") is not None:
            loc = latest.astimezone(ZoneInfo(STATE_TZ.get(s["state"], "America/Chicago"))).date()
            i = (dt.date(2024, loc.month, loc.day) - dt.date(2024, 1, 1)).days
            vals = (st["p25"][i], st["p50"][i], st["p75"][i])
            if all(v is not None for v in vals):
                out["typical"] = vals
        return out

    @staticmethod
    def flow_words(cfs, typ):
        if typ is None or cfs is None:
            return None, ""
        p25, p50, p75 = typ
        if cfs < p25:
            return "low", "lower than usual for the date"
        if cfs <= p75:
            return "usual", "about usual for the date"
        if cfs <= max(p75, 3 * p50):
            return "high", "higher than usual for the date"
        return "very-high", "much higher than usual for the date"

    def when_txt(self, t, s):
        z = t.astimezone(ZoneInfo(STATE_TZ.get(s["state"], "America/Chicago")))
        return (f'<time datetime="{t.strftime("%Y-%m-%dT%H:%M:%SZ")}">{z.strftime("%I:%M %p").lstrip("0")} {z.tzname()}, '
                f'{z:%a, %b} {z.day}</time>')

    def cond_line(self, s, rd, short=False):
        if not rd:
            return '<span class="muted">No current gauge reading</span>'
        bits = []
        if rd.get("temp_c") is not None:
            bits.append(f'water <strong>{f_of(rd["temp_c"]):.0f} °F</strong>')
        if rd.get("cfs") is not None:
            band, words = self.flow_words(rd["cfs"], rd.get("typical"))
            bits.append(f'flow <strong>{rd["cfs"]:,.0f} cfs</strong>' + (f" ({words})" if words else ""))
        if not bits and rd.get("stage_ft") is not None:
            bits.append(f'gauge height <strong>{rd["stage_ft"]:,.2f} ft</strong>')
        txt = ", ".join(bits)
        if not txt:
            return '<span class="muted">No current gauge reading</span>'
        if short:
            return txt[0].upper() + txt[1:] if txt else ""
        return (txt[0].upper() + txt[1:] + f" at {self.when_txt(rd['at'], s)}"
                + (' <strong class="warn-t">may be out of date</strong>' if rd["stale"] else "") + ".")

    def spot_lake_view(self, s):
        """The lake page's view for a lake swim area with a current reading, else None."""
        lk = self.lake_by_id.get(s.get("lake_id") or "")
        if not lk or lk["id"] not in self.live_ids:
            return None
        v = self.view(lk)
        return v if v["fresh"] != "unknown" and v["elev"] is not None else None

    def spot_short(self, o):
        rd = self.spot_reading(o)
        if rd:
            return self.cond_line(o, rd, True)
        v = self.spot_lake_view(o)
        if v:
            return f'{E(v["lk"]["name"])} {v["elev"]:,.2f} ft' + (f', {self.vs_words(v)}' if v.get("vs") is not None else "")
        return "no gauge reading"

    # ---------------------------------------------------------------- pages
    # ---------------------------------------------------------------- shared bits
    TYPE_GROUP = {"spring pool": "spring", "spring-fed river": "spring", "river": "river", "creek": "river",
                  "lake swim beach": "lake", "waterfall pool": "falls"}
    GROUP_LABEL = (("spring", "Springs"), ("river", "Rivers & creeks"), ("lake", "Lake swim areas"), ("falls", "Waterfalls"))

    @staticmethod
    def temp_word(f):
        """Descriptive water temperature (not a judgement on whether to swim)."""
        return ("cold", "Cold water") if f < 60 else ("cool", "Cool water") if f < 70 else ("mild", "Mild water") if f < 80 else ("warm", "Warm water")

    def spot_chips(self, s, rd=None, lv=None):
        rd = rd if rd is not None else self.spot_reading(s)
        out = []
        if rd and rd.get("temp_c") is not None:
            f = f_of(rd["temp_c"])
            out.append(f'<span class="chip chip--{self.temp_word(f)[0]}">{f:.0f} °F water</span>')
        if rd and rd.get("cfs") is not None:
            band, words = self.flow_words(rd["cfs"], rd.get("typical"))
            out.append(f'<span class="chip chip--{band or "ghost"}">{rd["cfs"]:,.0f} cfs'
                       + (f' · {E(words.replace(" for the date", ""))}' if words else "") + "</span>")
        if not rd:
            lv = lv if lv is not None else self.spot_lake_view(s)
            if lv:
                out.append(f'<span class="chip chip--lake">{E(lv["lk"]["name"])} {lv["elev"]:,.1f} ft</span>')
        if not out:
            out.append('<span class="chip chip--ghost">No gauge reading on this water</span>')
        return "".join(out)

    def spot_card(self, s, dist=None, show_state=False):
        rd = self.spot_reading(s)
        lv = None if rd else self.spot_lake_view(s)
        grp = self.TYPE_GROUP.get(s.get("type"), "river")
        tags = " ".join([grp, s["state"]] + (["data"] if (rd or lv) else []))
        meta = " · ".join(x for x in (TYPE_WORD.get(s.get("type"), ""), s.get("water"), s.get("near_town"),
                                      self.states[s["state"]]["name"] if show_state else None) if x)
        text = " ".join(x for x in (s["name"], s.get("water") or "", s.get("near_town") or "", s.get("county") or "",
                                    self.states[s["state"]]["name"]) if x).lower()
        return (f'<li class="sc{" sc--d" if dist is not None else ""}" data-tags="{E(tags)}" data-text="{E(text)}">'
                + (f'<span class="sc__d">{dist:,.0f} mi</span>' if dist is not None else "")
                + f'<h3 class="sc__h">{self.a(self.spot_url(s), s["name"])}</h3><p class="sc__m">{E(meta)}</p>'
                + f'<div class="sc__c">{self.spot_chips(s, rd, lv)}</div></li>')

    def spot_list(self, rows, lid, show_dist=False, show_state=False, state_filter=False):
        """Cards with filter chips (water type, data, optionally state) and a search box."""
        from collections import Counter
        groups = Counter(self.TYPE_GROUP.get(s.get("type"), "river") for _, s in rows)
        withdata = sum(1 for _, s in rows if self.spot_reading(s) or self.spot_lake_view(s))
        btn = lambda f, lab, n, on=False: (f'<button type="button" class="fchip" data-f="{f}" aria-pressed="{"true" if on else "false"}">'
                                          f'{E(lab)}<span class="n">{n}</span></button>')
        chips = btn("", "All", len(rows), True) + "".join(btn(g, lab, groups[g]) for g, lab in self.GROUP_LABEL if groups.get(g))
        if 0 < withdata < len(rows):
            chips += btn("data", "With water data now", withdata)
        if state_filter:
            sc = Counter(s["state"] for _, s in rows)
            chips += "".join(btn(c, self.states[c]["name"], n) for c, n in sorted(sc.items(), key=lambda x: self.states[x[0]]["name"]))
        bar = (f'<div class="fbar" data-filter-for="{lid}"><input class="fbar__s" type="search" placeholder="Search a spot, river or town" '
               f'aria-label="Search swim spots"><div class="fbar__c" role="group" aria-label="Filter swim spots"><span class="fbar__l">Show</span>{chips}</div></div>')
        cards = "".join(self.spot_card(s, d if show_dist else None, show_state) for d, s in rows)
        return bar + f'<ul class="sc-l sc-l--3" id="{lid}">{cards}</ul><p class="f-empty" hidden>No spot matches.</p>'

    def swim_note(self):
        return ('<p class="small muted">Water temperature and flow come from the nearest USGS gauge on the same water and are provisional. '
                '“Usual” is the middle half of past years for the same date. Each spot page shows the reading time.</p>')

    def swim_warn(self):
        return (f'<div class="dwarn">{self.ico("shield")}<p>Conditions change fast after rain and dam releases. Swim only where the operator allows it. '
                f'{E(self.brand)} is independent and is not a government website; do not use it for navigation, flood or safety decisions.</p></div>')

    # ---------------------------------------------------------------- pages
    def spot_page(self, s):
        url = self.spot_url(s)
        st = self.states[s["state"]]
        name = s["name"]
        rd = self.spot_reading(s)
        lv = None if rd else self.spot_lake_view(s)
        tzn = STATE_TZ.get(s["state"], "America/Chicago")
        tz = ZoneInfo(tzn)
        crumbs = [("Home", "/"), ("Swim spots", HUB), (f"{st['name']} swimming holes", self.swim_state_url(s["state"])), (name, url)]
        lake_only = not s.get("gauge") and lv is not None
        title = f"{name}: Lake Level Today" if lake_only else f"{name}: Water Temperature & Flow Today"
        if len(title) > 65:
            title = f"{name}: Swimming Conditions Today"
        if len(title) > 65:
            title = name[:64]
        desc = (f"{name} ({s.get('water') or TYPE_WORD.get(s.get('type'), '')}, {st['name']}): today's water temperature and river flow "
                f"from the nearest USGS gauge, compared with the usual for the date, plus access notes and the operator's page.")
        if not s.get("gauge"):
            ln = (self.lake_by_id.get(s.get("lake_id") or "") or {}).get("name")
            desc = (f"{name} on {ln}, {st['name']}: today's lake level, swim area rules and the operator's page." if ln
                    else f"{name}, {st['name']}: swim area rules, access and the operator's page.")
        desc = desc[:158]
        graph, sections, toc = [], [], []

        def sec(sid, icon, h, sub, inner, label=None):
            if inner:
                sections.append(self.sec(sid, icon, h, sub, inner))
                toc.append((sid, label or re.sub(r"<[^>]+>", "", h)))

        off = s.get("official_url")
        maps = (f"https://www.google.com/maps/search/?api=1&query={s['lat']},{s['lon']}" if s.get("coord_precision", "spot") == "spot" else None)
        ctas = ('<div class="wx-ctas">'
                + (self.ext(off, "Hours, fees & closures", "wx-cta ext") if off else "")
                + (self.ext(maps, "Directions", "wx-cta wx-cta--ghost ext") if maps else "") + "</div>")
        g = s.get("gauge") or {}
        side = ""
        if rd:
            pills = ""
            if rd.get("temp_c") is not None:
                k, w = self.temp_word(f_of(rd["temp_c"]))
                pills += f'<span class="wx-pill wx-pill--{"off" if k in ("mild", "warm") else "base"}">{w}</span> '
            band, words = self.flow_words(rd.get("cfs"), rd.get("typical"))
            if band:
                pills += (f'<span class="wx-pill wx-pill--{"on" if band in ("high", "very-high") else "off"}">'
                          f'{E(words[0].upper() + words[1:].replace(" for the date", ""))} flow</span>')
            bits = []
            if rd.get("temp_c") is not None:
                bits.append(f'Water <strong>{f_of(rd["temp_c"]):.0f} °F</strong>')
            if rd.get("cfs") is not None:
                bits.append(f'flow <strong>{rd["cfs"]:,.0f} cfs</strong>')
            if not bits and rd.get("stage_ft") is not None:
                bits.append(f'gauge height <strong>{rd["stage_ft"]:,.2f} ft</strong>')
            notes = ""
            if band in ("high", "very-high"):
                notes += '<p class="wx-sub">High water brings faster currents, cold inflows and floating debris. Check with the operator before going in.</p>'
            if rd.get("temp_c") is not None and f_of(rd["temp_c"]) < 70:
                notes += '<p class="wx-sub">The National Weather Service warns that water below 70 °F can cause cold shock, even on a warm day.</p>'
            hero = (f'<section class="wx-now" aria-label="Water conditions"><p class="wx-k">{self.ico("drop")}Water conditions</p>'
                    f'<p class="sc__c" style="margin-top:12px">{pills}</p>'
                    f'<p class="wx-big">{" · ".join(bits)}</p>'
                    f'<p class="wx-sub">Reading at {self.when_txt(rd["at"], s)}' + (" (may be out of date)" if rd["stale"] else "") + f'</p>{notes}{ctas}</section>')
            m = []
            if rd.get("temp_c") is not None:
                m.append(("Water", f'{f_of(rd["temp_c"]):.0f}', f'°F · {rd["temp_c"]:.1f} °C'))
            if rd.get("cfs") is not None:
                m.append(("Flow", f'{rd["cfs"]:,.0f}', "cfs"))
            if rd.get("stage_ft") is not None:
                m.append(("Gauge height", f'{rd["stage_ft"]:,.2f}', "ft"))
            tiles = "".join(f'<li><span class="wk">{E(k)}</span><span class="wv">{E(v)}<small>{E(u)}</small></span></li>' for k, v, u in m)
            rb = range_bar(rd["cfs"], rd["typical"]) if rd.get("typical") and rd.get("cfs") is not None else ""
            dist = g.get("dist_km", 0) * 0.621
            side = (f'<div class="wx-side"><h2>{self.ico("gauge")}Gauge readings</h2><ul class="wx-m">{tiles}</ul>{rb}'
                    f'<p class="wx-note">USGS gauge {self.ext("https://waterdata.usgs.gov/monitoring-location/" + g["site"].replace("USGS-", "") + "/", g["name"], "ext src-link")}'
                    + (f', about {round(dist)} mile{"s" if round(dist) != 1 else ""} from the spot' if dist >= 1 else ", next to the spot")
                    + '. Provisional data.</p></div>')
        elif lv:
            lk = lv["lk"]
            band = self.badge(lv["band"], False, True) if lv.get("badges") else ""
            hero = (f'<section class="wx-now" aria-label="Lake level"><p class="wx-k">{self.ico("gauge")}Lake level</p>'
                    + (f'<p class="sc__c" style="margin-top:12px">{band}</p>' if band else "")
                    + f'<p class="wx-big">{E(lk["name"])} is at <strong>{lv["elev"]:,.2f} ft</strong></p>'
                    f'<p class="wx-sub">{E(self.vs_words(lv)) + " · " if lv.get("vs") is not None else ""}{E(lv.get("when_wd") or "")} ({E(lv["short"])})</p>'
                    f'<p class="wx-sub">A low lake can leave a swim beach far from the water or close it; a high lake can cover it. '
                    f'{self.a(self.lake_url(lk), "Full " + lk["name"] + " level page")}.</p>{ctas}</section>')
        else:
            why = ("The nearest USGS gauge has not reported in the last 48 hours." if g.get("site")
                   else "There is no USGS gauge on this water close enough to show its readings here.")
            hero = (f'<section class="wx-now wx-now--na" aria-label="Water conditions"><p class="wx-k">{self.ico("drop")}Water conditions</p>'
                    f'<span class="wx-pill wx-pill--na">No current reading</span><p class="wx-sub">{E(why)} The operator’s page has the latest on the water and closures.</p>{ctas}</section>')
        top = f'<div class="wx-hero{"" if side else " wx-hero--one"}">{hero}{side}</div>'
        facts = [("drop", f"<b>{E(TYPE_WORD.get(s.get('type'), s.get('type') or ''))}</b>"), ("map", E(s.get("water") or "")),
                 ("loc", E(", ".join(x for x in (s.get("near_town"), st["name"]) if x)))]
        if s.get("season"):
            facts.append(("cal", "Seasonal"))
        facts_html = '<ul class="wx-facts">' + "".join(f"<li>{self.ico(i)}{t}</li>" for i, t in facts if t) + "</ul>"
        rows = [("drop", "Type", TYPE_WORD.get(s.get("type"), s.get("type") or "")), ("map", "Water", s.get("water")),
                ("loc", "Where", ", ".join(x for x in (s.get("near_town"), (s.get("county") + " County") if s.get("county") else None, st["name"]) if x)
                 + (" (approximate location)" if s.get("coord_precision") == "town" else "")),
                ("flag", "Run by", s.get("managed_by")), ("info", "Access", s.get("access")), ("cal", "Season", s.get("season")),
                ("shield", "Swim rules", s.get("rules"))]
        fl = '<ul class="wx-fl">' + "".join(f'<li>{self.ico(i)}<div><span class="wk">{E(k)}</span><span class="wv">{E(v)}</span></div></li>'
                                           for i, k, v in rows if v) + "</ul>"
        fl += ('<p class="small muted" style="margin-top:10px">We copied these details from the operator once; check the operator’s page for '
               'today’s hours, fees, reservations and closures.</p>')
        sec("about-spot", "info", f"About {E(name)}", "Access and rules as published by the operator.", fl, label="About")
        lake = self.lake_by_id.get(s.get("lake_id") or "")
        if lake and self.lake_url(lake) in self.planned and lake["id"] in self.live_ids:
            sec("lake", "gauge", "Lake level", "", f'<ul class="lkcs lkcs--nb">{self.home_card(lake, None, True)}</ul>')
        near = sorted(((mi((s["lat"], s["lon"]), (o["lat"], o["lon"])), o) for o in self.spots if o["id"] != s["id"]), key=lambda x: x[0])[:6]
        if near:
            sec("nearby", "map", "Nearby swim spots", "Straight-line distance.",
                '<ul class="sc-l">' + "".join(self.spot_card(o, dd) for dd, o in near) + "</ul>", label="Nearby")
        caution = (f'<div class="dwarn">{self.ico("shield")}<p><strong>Rivers and springs change fast.</strong> Rain upstream can raise a river '
                   'within hours, and dam releases can raise it within minutes. Swim only where the operator allows it, never alone, and '
                   f'stay out after heavy rain or when the water is murky or fast. {E(self.brand)} is independent and is not a government '
                   'website; do not use this page for navigation, flood or safety decisions.</p></div>')
        sec("caution", "shield", "Before you swim", "", caution, label="Before you swim")
        qa = [(f"Can you swim at {name}?",
               f"The operator, {E(s.get('managed_by') or 'the site operator')}, lists swimming at {E(name)}. "
               + (f"{E(s['season'])}. " if s.get("season") else "")
               + "Hours, fees and temporary closures change, so check the operator’s page linked on this page before you go.")]
        if rd and rd.get("temp_c") is not None:
            qa.append((f"How cold is the water at {name} today?",
                       f"The nearest USGS gauge read {f_of(rd['temp_c']):.0f} °F ({rd['temp_c']:.1f} °C) at "
                       f"{rd['at'].astimezone(tz).strftime('%I:%M %p').lstrip('0')} on {rd['at'].astimezone(tz):%b} {rd['at'].astimezone(tz).day}."))
        if rd and rd.get("cfs") is not None:
            band, words = self.flow_words(rd["cfs"], rd.get("typical"))
            qa.append((f"Is the water high at {name} today?",
                       f"The gauge read {rd['cfs']:,.0f} cubic feet per second (cfs)" + (f", {words}" if words else "")
                       + (f" (usually {rd['typical'][0]:,}–{rd['typical'][2]:,} cfs for this date)." if rd.get("typical") else ".")))
        if lv:
            qa.append((f"What is the lake level at {name} today?",
                       f"{E(lv['lk']['name'])} is at {lv['elev']:,.2f} ft" + (f", {E(self.vs_words(lv))}" if lv.get("vs") is not None else "")
                       + f" ({E(lv.get('when_wd') or '')}, {E(lv['short'])})."))
        faq = self.faq_html(qa, graph)
        sec("questions", "help", "Questions", "", f'<div class="qs">{faq}</div>')
        dam_links = [d for d in self.dams if lake and d.get("lake_id") == lake["id"]]
        chips = [self.a(self.swim_state_url(s["state"]), f"All {st['name']} swim spots"), self.a(HUB, "Swim spots by state")]
        if lake and self.lake_url(lake) in self.planned:
            chips.append(self.a(self.lake_url(lake), lake["name"] + " level"))
        chips += [self.a(f"/dam-release/{d['id']}/", d["name"] + " schedule") for d in dam_links if f"/dam-release/{d['id']}/" in self.planned]
        also = f'<p class="aka">{E(TYPE_WORD.get(s.get("type"), ""))} · {E(s.get("water") or "")} · {E(st["name"])}</p>'
        toc_html = "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc)
        jump = '<nav class="jump" aria-label="Jump to a section"><ul>' + "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc) + "</ul></nav>"
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>{E(name)} swimming conditions</h1>{also}</header>'
                + top + facts_html + jump + f'<div class="layout"><div class="main-col">{"".join(sections)}'
                + f'<nav class="xl" aria-label="Related"><h2>More</h2><p class="chips-l">{"".join(chips)}</p></nav></div>'
                + f'<aside class="rail"><nav class="toc" aria-label="On this page"><h2>On this page</h2><ol>{toc_html}</ol></nav></aside></div>')
        place = {"@type": "TouristAttraction", "@id": self.site_url + url + "#spot", "name": name,
                 "geo": {"@type": "GeoCoordinates", "latitude": s["lat"], "longitude": s["lon"]},
                 "containedInPlace": {"@type": "State", "name": st["name"]}}
        if off:
            place["sameAs"] = off
        graph.append(place)
        lm = rd["at"].strftime("%Y-%m-%dT%H:%M:%SZ") if rd else None
        thin = not rd and not (lake and self.lake_url(lake) in self.planned)   # no gauge reading and no lake page: kept out of the index
        self.write(url, title, desc, self.with_sprite(body), crumbs=crumbs, lastmod=lm, group="swim", graph=graph, kind="swim",
                   noindex=thin, body_class='class="pg-lake pg-dam"', css=("lake", "water"), about_id=self.site_url + url + "#spot")

    def swim_summary(self, spots):
        n_data = sum(1 for s in spots if self.spot_reading(s) or self.spot_lake_view(s))
        temps = [(f_of(r["temp_c"]), s) for s in spots for r in [self.spot_reading(s)] if r and r.get("temp_c") is not None]
        warm = max(temps, key=lambda x: x[0]) if temps else None
        return ('<ul class="wx-sum">'
                f'<li><span class="wv">{len(spots)}</span><span class="wk">swim spots</span></li>'
                f'<li><span class="wv">{n_data}</span><span class="wk">with water data now</span></li>'
                + (f'<li><span class="wv">{warm[0]:.0f} °F</span><span class="wk">warmest water now: {self.a(self.spot_url(warm[1]), warm[1]["name"])}</span></li>' if warm else "")
                + "</ul>")

    def swim_state_page(self, code):
        st = self.states[code]
        url = self.swim_state_url(code)
        spots = sorted((s for s in self.spots if s["state"] == code), key=lambda x: x["name"])
        rows = [(None, s) for s in spots]
        crumbs = [("Home", "/"), ("Swim spots", HUB), (f"{st['name']} swimming holes", url)]
        n = len(rows)
        intro = (f'<p class="lead">{n} places to swim in {E(st["name"])} where the operator allows swimming: rivers, creeks, springs and lake swim areas, '
                 'each with the water temperature and flow at the nearest USGS gauge (or the lake level) and a link to the operator’s rules.</p>')
        cities = [(c, v) for c, v in self.swim_cities.items() if v[1] == code]
        cl = ('<ul class="st-g">' + "".join(f'<li><a href="/swimming-holes-near/{c}/">Near {E(v[0])}<span>{len(v[4])} spots</span></a></li>' for c, v in cities)
              + "</ul>") if cities else ""
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>Swimming holes in {E(st["name"])}</h1></header>'
                + intro + self.swim_summary(spots) + self.spot_list(rows, "spot-list") + self.swim_note()
                + (self.sec("cities", "loc", "Swimming holes by city", "", cl) if cl else "") + self.swim_warn())
        lms = [r["at"] for s in spots for r in [self.spot_reading(s)] if r]
        self.write(url, f"Swimming Holes in {st['name']}: Water Temp & Flow Today",
                   (f"{n} swimming holes, springs and swim areas in {st['name']} with today's water temperature and river flow from USGS gauges, "
                    "and each operator's rules.")[:158],
                   self.with_sprite(body), crumbs=crumbs, lastmod=max(lms).strftime("%Y-%m-%dT%H:%M:%SZ") if lms else None,
                   group="swim", kind="hub", body_class='class="pg-lake pg-dam"', css=("lake", "water"))

    def swim_city_page(self, slug):
        name, code, la, lo, near = self.swim_cities[slug]
        url = f"/swimming-holes-near/{slug}/"
        st = self.states[code]
        crumbs = [("Home", "/"), ("Swim spots", HUB), (f"Near {name}", url)]
        intro = (f'<p class="lead">Swimming holes, springs and lake swim areas within {CITY_MAX_MI} miles of {E(name)}, {E(st["name"])}, nearest first, '
                 'with today’s water temperature and flow where a USGS gauge is close by. Distances are straight-line from downtown.</p>')
        multi = len({s["state"] for _, s in near}) > 1
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>Swimming holes near {E(name)}</h1></header>'
                + intro + self.swim_summary([s for _, s in near]) + self.spot_list(near, "spot-list", show_dist=True, show_state=multi)
                + self.swim_note() + self.swim_warn())
        self.write(url, f"Swimming Holes Near {name}: Water Temp & Flow Today",
                   (f"{len(near)} swimming holes and swim spots near {name}, {st['name']}, nearest first, with today's water temperature "
                    "and flow from USGS gauges.")[:158],
                   self.with_sprite(body), crumbs=crumbs, group="swim", kind="hub", body_class='class="pg-lake pg-dam"', css=("lake", "water"))

    def swim_hub(self):
        crumbs = [("Home", "/"), ("Swim spots", HUB)]
        states = ('<ul class="st-g">' + "".join(f'<li><a href="{self.swim_state_url(c)}">{E(self.states[c]["name"])}'
                                               f'<span>{sum(1 for s in self.spots if s["state"] == c)} spots</span></a></li>' for c in self.swim_states) + "</ul>")
        cities = ('<ul class="st-g">' + "".join(f'<li><a href="/swimming-holes-near/{c}/">Near {E(v[0])}<span>{len(v[4])}</span></a></li>'
                                               for c, v in sorted(self.swim_cities.items(), key=lambda x: x[1][0])) + "</ul>")
        rows = [(None, s) for s in sorted(self.spots, key=lambda x: (self.states[x["state"]]["name"], x["name"]))]
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + '<header class="lk-head"><h1>Swimming holes and swim spots, with today’s water</h1></header>'
                '<p class="lead">Rivers, creeks, springs and lake swim areas where the operator allows swimming, each with the water temperature and flow '
                'from the nearest USGS gauge, or the lake level. Every reading shows its time; every spot links to the operator’s own page.</p>'
                + self.swim_summary(self.spots)
                + self.sec("states", "map", "By state", "", states)
                + (self.sec("cities", "loc", "Near a city", "", cities) if self.swim_cities else "")
                + self.sec("all", "drop", "All swim spots", "", self.spot_list(rows, "spot-list", show_state=True, state_filter=True))
                + self.swim_note() + self.swim_warn())
        self.write(HUB, f"Swimming Holes & Swim Spots: Water Temp Today | {self.brand}"[:65],
                   f"{len(self.spots)} swimming holes, springs and swim areas in {len(self.swim_states)} states with today's water temperature "
                   "and river flow from USGS gauges.",
                   self.with_sprite(body), crumbs=crumbs, group="swim", kind="hub", body_class='class="pg-lake pg-dam"', css=("lake", "water"))

    def lake_swim_block(self, lk):
        ss = [s for s in self.spots_by_lake.get(lk["id"], []) if self.spot_url(s) in self.planned]
        if not ss:
            return ""
        return '<ul class="sc-l">' + "".join(self.spot_card(s) for s in ss) + "</ul>"

    def build_swim(self):
        if HUB not in self.planned:
            return
        for s in self.spots:
            self.spot_page(s)
        for c in self.swim_states:
            self.swim_state_page(c)
        for c in self.swim_cities:
            self.swim_city_page(c)
        self.swim_hub()
