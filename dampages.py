"""Dam release (generation) schedule pages: /dam-release/ and /dam-release/{dam}/, plus the dam block on lake pages.

Data: data/ref/dams.json (which dams, which source, which gauge) and data/dams/current.json (pipeline/dams.py).
Rules (same as the lake pages):
  - every schedule shows the calendar date the source printed; "now" is worked out in the reader's browser
    (site.js) from the dam's time zone, so a cached page never calls an old day "today";
  - a gauge reading shows its own time; past 6 h it is marked as possibly out of date, past 48 h it is not shown;
  - MW are what the source posts; flow in cfs is only shown as an estimate where the source gives the plant's
    capacity and full-power discharge (SWPA), and is labelled as an estimate.
"""
import datetime as dt
import html
import json
import re
from zoneinfo import ZoneInfo

E = html.escape
HUB = "/dam-release/"
GAUGE_SOFT_H, GAUGE_HARD_H = 6, 48
SRC_INFO = {
    "swpa": {"name": "Southwestern Power Administration (SWPA)", "short": "SWPA",
             "who": "Southwestern Power Administration schedules the hydropower; the U.S. Army Corps of Engineers runs the dam",
             "url": "https://www.energy.gov/swpa/generation-schedules", "phone": "866-494-1993"},
    "lrn": {"name": "U.S. Army Corps of Engineers, Nashville District", "short": "USACE Nashville",
            "who": "The U.S. Army Corps of Engineers (Nashville District) runs the dam and posts the schedule",
            "url": "https://www.lrn-wc.usace.army.mil/preschedule.shtml"},
    "sam": {"name": "U.S. Army Corps of Engineers, Mobile District", "short": "USACE Mobile",
            "who": "The U.S. Army Corps of Engineers (Mobile District) runs the dam and posts the schedule",
            "url": "https://spatialdata.usace.army.mil/Hydropower/"},
}
TZ_ABBR = {"America/Chicago": "Central time", "America/New_York": "Eastern time"}


def dam_url(d):
    return f"{HUB}{d['id']}/"


def hour_label(h):
    """0 -> '12–1 am', 13 -> '1–2 pm' (hour h covers h:00 to h+1:00)."""
    def one(x):
        x %= 24
        return f"{12 if x % 12 == 0 else x % 12}"
    a, b = h, h + 1
    sa = "am" if a < 12 else "pm"
    sb = "am" if b % 24 < 12 else "pm"
    return f"{one(a)} {sa}–{one(b)} {sb}" if sa != sb else f"{one(a)}–{one(b)} {sb}"


def runs(mw, nonzero=lambda v: v is not None and v != 0):
    """[(start_hour, end_hour_exclusive), ...] of consecutive non-zero hours."""
    out, start = [], None
    for h, v in enumerate(mw + [0]):
        if nonzero(v) and start is None:
            start = h
        elif not nonzero(v) and start is not None:
            out.append((start, h))
            start = None
    return out


def clock(h):
    h %= 24
    return "midnight" if h == 0 else "noon" if h == 12 else f"{h % 12} {'am' if h < 12 else 'pm'}"


def span_text(r):
    return f"{clock(r[0])} to {clock(r[1])}"


def day_base(mw):
    """A small output posted for all 24 hours (Bull Shoals 7 MW, Buford 6 MW) is a minimum-flow base, not a release
    window: the base is the day's lowest value when every hour is above zero, else 0."""
    vals = [v for v in mw if v is not None]
    return min(vals) if len(vals) == 24 and min(vals) > 0 else 0


def day_summary(mw):
    base = day_base(mw)
    gen = [v for v in mw if v and v > 0]
    above = [v for v in mw if v is not None and v > base]
    pump = [v for v in mw if v and v < 0]
    return {"hours": len(gen), "above": len(above), "base": base, "peak": max(gen) if gen else 0, "pump_hours": len(pump),
            "runs": runs(mw, lambda v: v is not None and v > base)}


def summary_sentence(name, mw, date_txt):
    s = day_summary(mw)
    rs = s["runs"]
    when = "; ".join(span_text(r) for r in rs[:4]) + ("; and more" if len(rs) > 4 else "")
    if not s["hours"]:
        txt = f"No hydropower generation is scheduled at {E(name)} for {E(date_txt)}."
    elif s["base"]:
        txt = (f"{E(name)} is scheduled to run at least {s['base']:,.0f} MW all day on {E(date_txt)}"
               + (f", with more generation for <strong>{s['above']} hour{'s' if s['above'] != 1 else ''}</strong> ({E(when)}), "
                  f"peaking at <strong>{s['peak']:,.0f} MW</strong>." if s["above"] else ", with no larger releases scheduled."))
    else:
        txt = (f"{E(name)} is scheduled to generate for <strong>{s['hours']} hour{'s' if s['hours'] != 1 else ''}</strong> "
               f"on {E(date_txt)} ({E(when)}), peaking at <strong>{s['peak']:,.0f} MW</strong>.")
    if s["pump_hours"]:
        txt += f" It is also scheduled to pump water back into the lake for {s['pump_hours']} hour{'s' if s['pump_hours'] != 1 else ''}."
    return txt


class DamPages:
    """Mixed into build.Site."""

    # ---------------------------------------------------------------- data
    def dams_plan(self):
        self.dams = [d for d in (self.load_ref("dams.json") or []) if d.get("published", True) is not False]
        cur = self.load_data_json("dams/current.json") or {}
        self.dam_sched = cur.get("schedules") or {}
        self.dam_gauges = cur.get("gauges") or {}
        self.dam_gen_at = cur.get("generated_at")
        self.dams_by_lake = {}
        for d in self.dams:
            if d.get("lake_id"):
                self.dams_by_lake.setdefault(d["lake_id"], []).append(d)
        if self.dams and not self.state_filter and self.batch in (None, 1, 2, 3, 4, 5, 6, 7, 8, 9):
            self.planned.add(HUB)
            self.planned |= {dam_url(d) for d in self.dams}

    def dam_days(self, d):
        """[(date, [24 MW])] sorted, from the stored schedule (yesterday onwards)."""
        rec = self.dam_sched.get(d["id"]) or {}
        out = []
        for k, v in sorted((rec.get("days") or {}).items()):
            if isinstance(v, list) and len(v) == 24:
                out.append((dt.date.fromisoformat(k), v))
        return out

    def dam_tz(self, d):
        rec = self.dam_sched.get(d["id"]) or {}
        return rec.get("tz") or d.get("tz") or "America/Chicago"

    def dam_today(self, d):
        """The dam's local 'today' at build time and its schedule (None if not posted)."""
        tz = ZoneInfo(self.dam_tz(d))
        today = self.now.astimezone(tz).date()
        days = dict(self.dam_days(d))
        return today, days.get(today), days.get(today + dt.timedelta(days=1))

    def gauge_reading(self, d):
        g = d.get("gauge") or {}
        site = g.get("site")
        if not site:
            return None
        r = self.dam_gauges.get(site) or {}
        q = r.get("00060")
        if not q:
            return None
        t = dt.datetime.fromisoformat(q["at"].replace("Z", "+00:00"))
        age_h = (self.now - t).total_seconds() / 3600
        if age_h > GAUGE_HARD_H:
            return None
        out = {"site": site, "name": g.get("name") or site, "cfs": q["value"], "at": t, "age_h": age_h,
               "stale": age_h > GAUGE_SOFT_H}
        for p, k in (("00065", "stage_ft"), ("00010", "temp_c")):
            x = r.get(p)
            if x:
                tx = dt.datetime.fromisoformat(x["at"].replace("Z", "+00:00"))
                if (self.now - tx).total_seconds() / 3600 <= GAUGE_HARD_H:
                    out[k] = x["value"]
        return out

    def cfs_est(self, d, mw):
        """Approximate discharge for a MW value where the source gives capacity and full-power discharge (SWPA)."""
        p = (self.dam_sched.get(d["id"]) or {}).get("plant") or {}
        cap, full = p.get("capacity_mw"), p.get("full_cfs")
        if not cap or not full or mw is None or mw <= 0:
            return None
        return min(full, mw / cap * full)

    # ---------------------------------------------------------------- blocks
    def sched_table(self, d, day, mw, tzname, tid):
        rec = self.dam_sched.get(d["id"]) or {}
        has_cfs = bool((rec.get("plant") or {}).get("full_cfs"))
        one = rec.get("one_unit_mw")
        top = max([abs(v) for v in mw if v] or [1])
        head = "<th scope=\"col\">Hour</th><th scope=\"col\">Generation</th>" + (
            "<th scope=\"col\">Approx. release</th>" if has_cfs else "") + ("<th scope=\"col\">Units</th>" if one else "")
        rows = []
        for h, v in enumerate(mw):
            if v is None:
                cell = '<td class="muted">blank</td>'
            elif v < 0:
                cell = f'<td><span class="db db--p" style="--w:{abs(v) / top * 100:.0f}%"></span>{abs(v):,.0f} MW pumping</td>'
            elif v == 0:
                cell = '<td class="muted">0 MW</td>'
            else:
                cell = f'<td><span class="db" style="--w:{v / top * 100:.0f}%"></span><strong>{v:,.0f} MW</strong></td>'
            extra = ""
            if has_cfs:
                c = self.cfs_est(d, v)
                extra += f"<td>{('≈ ' + format(round(c, -2), ',.0f') + ' cfs') if c else '–'}</td>"
            if one:
                u = "–" if not v or v <= 0 else ("1" if v <= one[1] else "2 or more")
                extra += f"<td>{u}</td>"
            rows.append(f'<tr data-h="{h}"><th scope="row">{hour_label(h)}</th>{cell}{extra}</tr>')
        return (f'<div class="tw"><table class="dt" id="{tid}" data-day="{day.isoformat()}"><caption class="vh">'
                f'{E(d["name"])} generation schedule for {E(f"{day:%A, %B} {day.day}")}, {E(tzname)}</caption>'
                f'<thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')

    def gauge_block(self, d, gr, tz):
        if not gr:
            return ""
        t = gr["at"].astimezone(tz)
        when = f'<time datetime="{gr["at"].strftime("%Y-%m-%dT%H:%M:%SZ")}">{t.strftime("%I:%M %p").lstrip("0")} {t.tzname()}, {t:%a, %b} {t.day}</time>'
        tiles = [("River flow", f'{gr["cfs"]:,.0f}', "cfs")]
        if gr.get("stage_ft") is not None:
            tiles.append(("Gauge height", f'{gr["stage_ft"]:,.2f}', "ft"))
        if gr.get("temp_c") is not None:
            tiles.append(("Water temperature", f'{gr["temp_c"] * 9 / 5 + 32:,.0f}', f'°F ({gr["temp_c"]:.1f} °C)'))
        ti = "".join(f'<li class="ti"><span class="ti__k">{E(k)}</span><span class="ti__v">{E(v)} <small>{E(u)}</small></span></li>'
                     for k, v, u in tiles)
        stale = (' <strong class="warn-t">This reading may be out of date.</strong>' if gr["stale"] else "")
        return (f'<ul class="tiles tiles--g">{ti}</ul><p class="small muted">USGS gauge {self.ext("https://waterdata.usgs.gov/monitoring-location/" + gr["site"].replace("USGS-", "") + "/", gr["name"], "ext src-link")}'
                f', reading at {when} (provisional).{stale} The gauge shows the water actually in the river; the schedule shows what is planned.</p>')

    def dam_lake_card(self, d):
        lk = self.lake_by_id.get(d.get("lake_id") or "")
        if not lk:
            return ""
        url = self.lake_url(lk)
        if url not in self.planned:
            return ""
        if lk["id"] in self.live_ids:
            v = self.view(lk)
            if v["fresh"] != "unknown" and v["elev"] is not None:
                return (f'<p class="dlk">{self.ico("gauge")}<span>{self.a(url, lk["name"] + " water level")}: '
                        f'<strong>{v["elev"]:,.2f} ft</strong>{(", " + self.vs_words(v)) if v.get("vs") is not None else ""} '
                        f'({E(v.get("when_wd") or "")}, {E(v["short"])}).</span></p>')
        return f'<p class="dlk">{self.ico("gauge")}<span>{self.a(url, lk["name"] + " water level")}</span></p>'

    def dam_faq(self, d, today, mw_t, mw_tm, gr, info):
        name, short = d["name"], d["short"]
        qa = []
        dt_txt = f"{today:%A, %B} {today.day}"
        if mw_t is not None:
            s = day_summary(mw_t)
            if s["hours"]:
                a = re.sub(r"</?strong>", "", summary_sentence(name, mw_t, dt_txt)) + f" Times are {E(TZ_ABBR.get(self.dam_tz(d), ''))}."
            else:
                a = (f"{E(info['short'])} posted no generation at {E(name)} for {dt_txt}. The river below the dam can still carry "
                     "minimum flows, leakage or spillway releases.")
            a += " Schedules can change during the day without notice."
        else:
            a = (f"The schedule for {dt_txt} was not posted when this page was last updated. This page checks {E(info['short'])} every hour.")
        qa.append((f"Is {short} Dam generating today?" if not name.endswith(("Lock and Dam",)) else f"Is {name} generating today?", a))
        qa.append((f"How do I read the {short} generation schedule?",
                   "Each row is one hour in local time. The number is the planned power output in megawatts (MW). 0 MW means no water "
                   "is scheduled to go through the turbines that hour. More MW means more water: the river below the dam rises quickly "
                   "when generation starts and drops again after it stops, with a delay that grows the farther downstream you are."))
        p = (self.dam_sched.get(d["id"]) or {}).get("plant") or {}
        if p.get("full_cfs") and p.get("capacity_mw"):
            qa.append((f"How much water does {name} release when generating?",
                       f"SWPA lists {E(p.get('name') or short)} with {p.get('units')} generating unit{'s' if p.get('units') != 1 else ''}, "
                       f"{p['capacity_mw']:,.0f} MW of capacity and about {p['full_cfs']:,.0f} cubic feet per second (cfs) at full power. "
                       "The approximate release in the table scales that figure by the scheduled MW, so treat it as an estimate."))
        one = (self.dam_sched.get(d["id"]) or {}).get("one_unit_mw")
        if one:
            qa.append((f"How many units are running at {short}?",
                       f"The Nashville District says {one[0]}–{one[1]} MW at {E(short)} means one unit is generating; more than that means two or more."))
        if gr:
            qa.append((f"What is the river flow below {name} right now?",
                       f"The USGS gauge below the dam read {gr['cfs']:,.0f} cfs at {gr['at'].astimezone(ZoneInfo(self.dam_tz(d))).strftime('%I:%M %p').lstrip('0')} "
                       f"on {gr['at'].astimezone(ZoneInfo(self.dam_tz(d))):%b} {gr['at'].astimezone(ZoneInfo(self.dam_tz(d))).day}"
                       + ". That is a provisional reading and is refreshed every hour on this page."))
        qa.append(("Where does this schedule come from?",
                   f"{E(info['who'])}. We copy the posted hourly schedule every hour and show the date it is for. "
                   f"The original is on {self.ext(info['url'], info['short'] + '’s site')}"
                   + (f"; SWPA also reads it by phone at {info['phone']}." if info.get("phone") else ".")))
        return qa

    # ---------------------------------------------------------------- pages
    def dam_page(self, d):
        url = dam_url(d)
        name, short = d["name"], d["short"]
        src = (d.get("schedule") or {}).get("source")
        info = SRC_INFO.get(src, {"name": src, "short": src, "who": src, "url": ""})
        tzn = self.dam_tz(d)
        tz = ZoneInfo(tzn)
        tzlab = TZ_ABBR.get(tzn, tzn)
        today, mw_t, mw_tm = self.dam_today(d)
        days = self.dam_days(d)
        gr = self.gauge_reading(d)
        rec = self.dam_sched.get(d["id"]) or {}
        river_short = d["river"].replace(" River", "").split(" (")[0]
        title = f"{name} Generation Schedule Today ({river_short})"
        if len(title) > 65:
            title = f"{name} Generation Schedule Today"
        if len(title) + len(" | " + self.brand) <= 65:
            title += " | " + self.brand
        desc = (f"{name} generation schedule for today and tomorrow, hour by hour: megawatts"
                + (", approximate release" if (rec.get("plant") or {}).get("full_cfs") else "")
                + (" and the USGS river flow below the dam" if d.get("gauge") else "") + ". Updated every hour.")
        if len(desc) > 160:
            desc = f"{name} generation schedule for today and tomorrow, hour by hour, with the date of each schedule. Updated every hour."
        crumbs = [("Home", "/"), ("Dam release schedules", HUB), (name, url)]
        sections, toc = [], []

        def sec(sid, icon, h, sub, inner):
            if inner:
                sections.append(self.sec(sid, icon, h, sub, inner))
                toc.append((sid, re.sub(r"<[^>]+>", "", h)))

        # top panel: static summary (dated), browser fills the "now" line
        if mw_t is not None:
            lead = f'<p class="dlead">{summary_sentence(name, mw_t, f"{today:%A, %B} {today.day}")}</p>'
        elif days:
            last_day, last_mw = days[-1]
            lead = (f'<p class="dlead">{E(info["short"])} has not posted a schedule for {E(f"{today:%A, %B} {today.day}")} yet. '
                    f'The latest posted day is {E(f"{last_day:%A, %B} {last_day.day}")}.</p>')
        else:
            lead = (f'<p class="dlead">No recent generation schedule from {E(info["short"])} for {E(name)}. '
                    f'This page checks every hour and shows a schedule as soon as one is posted.</p>')
        sched_json = json.dumps({"tz": tzn, "days": {k.isoformat(): v for k, v in days}}, separators=(",", ":"))
        sched_safe = sched_json.replace("</", "<\\/")
        panel = (f'<section class="dpn" aria-label="Generation now"><p class="dpn__k">{self.ico("clock")}Right now at {E(short)}</p>'
                 f'<p class="dpn__now" id="dam-now" data-tz="{E(tzn)}">Checking the schedule for your time…</p>'
                 f'<noscript><p class="dpn__now">Find the current hour ({E(tzlab)}) in the table below.</p></noscript>'
                 f'<p class="dpn__next" id="dam-next" hidden></p>{lead}'
                 f'<script type="application/json" id="dam-sched">{sched_safe}</script></section>')
        gb = self.gauge_block(d, gr, tz)
        top = f'<div class="dtop{"" if gb else " dtop--one"}">{panel}' + (f'<div class="dgauge"><h2 class="dgh">Below the dam now</h2>{gb}</div>' if gb else "") + "</div>"
        # schedule tables
        for i, (day, mw) in enumerate(days):
            if day < today:
                continue
            lab = "Today" if day == today else ("Tomorrow" if day == today + dt.timedelta(days=1) else f"{day:%A}")
            sec(f"s-{day.isoformat()}", "cal", f"{lab}: {E(f'{day:%A, %B} {day.day}')}",
                f"Hourly schedule as posted by {E(info['short'])}. Times are {E(tzlab)}.",
                f'<p class="small">{summary_sentence(name, mw, f"{day:%A}")}</p>' + self.sched_table(d, day, mw, tzlab, f"t-{day.isoformat()}"))
        if mw_t is not None and mw_tm is None:
            sections.append(f'<p class="small muted dnote">Tomorrow’s schedule is not posted yet. This page checks {E(info["short"])} every hour.</p>')
        # how to read + caution
        how = ('<ul class="dlst"><li><strong>MW (megawatts)</strong> is the planned power output for that hour. Water through the turbines makes the power, '
               'so more MW means more water in the river below the dam.</li>'
               '<li><strong>0 MW</strong> means no generation is planned that hour. The river can still carry a minimum flow, leakage or water through the '
               'spillway or sluice gates, which are not part of this schedule.</li>'
               '<li><strong>Hour ending.</strong> The source posts each hour by its end time; we show the span, so “2–3 pm” is the hour ending at 3 pm.</li>'
               '<li><strong>Downstream delay.</strong> The rise reaches places farther down the river later. Local outfitters and the operator can tell you the usual travel time.</li>'
               + ('<li><strong>Pumping</strong> means the plant uses power to move water from the lower lake back up into the main lake.</li>'
                  if any(v and v < 0 for _, mw in days for v in mw) else "") + "</ul>")
        sec("how-to-read", "info", "How to read the schedule", "", how)
        caution = (f'<div class="dwarn">{self.ico("shield")}<p><strong>Water below a dam can rise fast and with little warning.</strong> '
                   f'Schedules change without notice for weather, power demand or flood control, and horns or lights may be the only signal '
                   f'that a release is starting. Stay out of posted restricted areas, wear a life jacket and watch the water level, not just the clock. '
                   f'{self.brand} is independent and is not a government website. Do not use this page for navigation, flood or safety decisions.</p></div>')
        sec("caution", "shield", "Before you wade, fish or float", "", caution)
        lake = self.dam_lake_card(d)
        sec("lake", "drop", "The lake behind the dam", "", lake)
        # other dams nearby on the same source
        sib = [o for o in self.dams if o["id"] != d["id"] and (o.get("schedule") or {}).get("source") == src]
        if sib:
            items = "".join(f'<li>{self.a(dam_url(o), o["name"])} <span class="muted">· {E(o["river"])}, {E(o["state"])}</span></li>' for o in sib)
            sec("more-dams", "link", f"More schedules from {E(info['short'])}", "", f'<ul class="dsib">{items}</ul>')
        graph = []
        qa = self.dam_faq(d, today, mw_t, mw_tm, gr, info)
        faq = self.faq_html(qa, graph)
        sec("questions", "help", "Questions", "", f'<div class="qs">{faq}</div>')
        fa = rec.get("fetched_at")
        src_line = (f'<p class="small muted dsrc">Schedule source: {self.ext(info["url"], info["name"], "ext src-link")}'
                    + (f'. Last copied <time datetime="{fa}">{dt.datetime.fromisoformat(fa.replace("Z", "+00:00")).astimezone(tz).strftime("%I:%M %p").lstrip("0")} '
                       f'{dt.datetime.fromisoformat(fa.replace("Z", "+00:00")).astimezone(tz).tzname()}, '
                       f'{dt.datetime.fromisoformat(fa.replace("Z", "+00:00")).astimezone(tz):%a, %b} {dt.datetime.fromisoformat(fa.replace("Z", "+00:00")).astimezone(tz).day}</time>'
                       if fa else "") + ". The posted schedule is the source’s plan, not a measurement.</p>")
        also = f'<p class="aka">{E(d["river"])} · {E(", ".join(self.states.get(s, {}).get("name", s) for s in d["states"]))}' + (
            f' · also searched as {E(", ".join(d["also"]))}' if d.get("also") else "") + "</p>"
        toc_html = "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc)
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>{E(name)} generation schedule</h1>{also}</header>'
                + top + f'<div class="layout"><div class="main-col">{"".join(sections)}{src_line}'
                + f'<nav class="xl" aria-label="Related"><h2>More</h2><p class="chips-l">{self.a(HUB, "All dam release schedules")}'
                + (self.a(self.lake_url(self.lake_by_id[d["lake_id"]]), self.lake_by_id[d["lake_id"]]["name"] + " level")
                   if d.get("lake_id") in self.lake_by_id and self.lake_url(self.lake_by_id[d["lake_id"]]) in self.planned else "")
                + self.a("/sources/", "Data sources") + self.a("/corrections/", "Report a problem") + "</p></nav></div>"
                + f'<aside class="rail"><nav class="toc" aria-label="On this page"><h2>On this page</h2><ol>{toc_html}</ol></nav></aside></div>')
        graph.append({"@type": "Dam", "@id": self.site_url + url + "#dam", "name": name,
                      **({"alternateName": d["also"]} if d.get("also") else {}),
                      "containedInPlace": [{"@type": "State", "name": self.states.get(s, {}).get("name", s)} for s in d["states"]]})
        self.write(url, title, desc, self.with_sprite(body), crumbs=crumbs, lastmod=fa, group="dams", graph=graph, kind="dam",
                   body_class='class="pg-lake pg-dam"', css="lake", about_id=self.site_url + url + "#dam")

    def dam_hub(self):
        crumbs = [("Home", "/"), ("Dam release schedules", HUB)]
        rows = []
        for d in sorted(self.dams, key=lambda x: (x["state"], x["name"])):
            today, mw_t, _ = self.dam_today(d)
            if mw_t is None:
                st, key = '<span class="muted">Not posted yet</span>', -1
            else:
                s = day_summary(mw_t)
                if not s["hours"]:
                    st = "No generation scheduled"
                elif s["base"]:
                    st = (f'{s["base"]:,.0f} MW all day' + (f', more for {s["above"]} h (peak {s["peak"]:,.0f} MW)' if s["above"] else ""))
                else:
                    st = f'{s["hours"]} h, peak {s["peak"]:,.0f} MW'
                key = s["above"]
            gr = self.gauge_reading(d)
            flow = f'{gr["cfs"]:,.0f}' if gr else "–"
            rows.append(f'<tr><th scope="row">{self.a(dam_url(d), d["name"])}</th><td>{E(d["river"])}</td><td>{E(d["state"])}</td>'
                        f'<td data-v="{key}">{st}</td><td data-v="{gr["cfs"] if gr else -1}">{flow}</td>'
                        f'<td>{E(SRC_INFO.get((d.get("schedule") or {}).get("source"), {}).get("short", ""))}</td></tr>')
        when = self.dam_gen_at
        table = ('<div class="tw"><table class="dt dt--hub" data-sort><caption class="vh">Dam generation schedules</caption>'
                 '<thead><tr><th scope="col">Dam</th><th scope="col">River</th><th scope="col">State</th><th scope="col">Today (as posted)</th>'
                 '<th scope="col">Flow below (cfs)</th><th scope="col">Source</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table></div>")
        intro = ('<p>Hour-by-hour hydropower generation schedules for dams run by the U.S. Army Corps of Engineers in the South and Midwest, '
                 'copied every hour from the agencies that post them, with the river flow at the USGS gauge below each dam where there is one. '
                 'Anglers, paddlers and tubers use them to plan around rising water.</p>'
                 '<p class="small muted">“Today” in the table is each dam’s own local date when this page was built'
                 + (f' (<time datetime="{when}">{E(when[:10])}</time>)' if when else "") + '. Each dam page shows the current hour in your browser.</p>')
        srcs = "".join(f'<li>{self.ext(v["url"], v["name"])}: ' + str(sum(1 for d in self.dams if (d.get("schedule") or {}).get("source") == k))
                       + " dams</li>" for k, v in SRC_INFO.items())
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + '<header class="lk-head"><h1>Dam release and generation schedules</h1></header>'
                + intro + table
                + self.sec("sources", "book", "Where the schedules come from", "", f'<ul class="dlst">{srcs}</ul>'
                           '<p class="small">TVA dams (South Holston, Norris, Cherokee and others) are not listed yet: TVA’s schedule pages '
                           'block automated reading, and we only show data we can check every hour.</p>')
                + f'<div class="dwarn">{self.ico("shield")}<p>Schedules change without notice. Water below a dam can rise fast. '
                  f'{self.brand} is independent and is not a government website; do not use it for navigation, flood or safety decisions.</p></div>')
        self.write(HUB, f"Dam Release & Generation Schedules Today | {self.brand}",
                   f"Today's hydropower generation schedules for {len(self.dams)} Corps of Engineers dams (Table Rock, Bull Shoals, Center Hill, "
                   f"Wolf Creek, Buford and more), hour by hour, updated every hour.",
                   self.with_sprite(body), crumbs=crumbs, lastmod=self.dam_gen_at, group="dams", kind="hub",
                   body_class='class="pg-lake pg-dam"', css="lake")

    def lake_dam_block(self, lk):
        """Short block on a lake page: today's posted schedule at its dam, linking to the dam page."""
        ds = [d for d in self.dams_by_lake.get(lk["id"], []) if dam_url(d) in self.planned]
        if not ds:
            return ""
        out = []
        for d in ds:
            today, mw_t, _ = self.dam_today(d)
            if mw_t is None:
                s = "Today’s schedule is not posted yet."
            else:
                s = summary_sentence(d["name"], mw_t, f"{today:%A, %B} {today.day}")
            out.append(f'<p class="small">{s} {self.a(dam_url(d), "Hourly " + d["name"] + " generation schedule", cls="more__a")}</p>')
        return "".join(out)

    def build_dams(self):
        if HUB not in self.planned:
            return
        for d in self.dams:
            self.dam_page(d)
        self.dam_hub()
