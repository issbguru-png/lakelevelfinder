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


def day_chips(mw):
    """Compact facts for one posted day: hours of generation, peak and when, base output, pumping."""
    s = day_summary(mw)
    if not s["hours"]:
        return '<p class="sc__c"><span class="chip chip--off">No generation scheduled</span></p>'
    peak_h = max(range(24), key=lambda h: mw[h] or 0)
    hrs = s["above"] if s["base"] else s["hours"]
    out = [f'<span class="chip chip--on">{hrs} h of {"larger releases" if s["base"] else "generation"}</span>',
           f'<span class="chip chip--ghost">Peak {s["peak"]:,.0f} MW at {hour_label(peak_h)}</span>']
    if s["runs"]:
        out.append(f'<span class="chip chip--ghost">{E("; ".join(span_text(r) for r in s["runs"][:3]))}</span>')
    if s["base"]:
        out.append(f'<span class="chip chip--ghost">Base {s["base"]:,.0f} MW all day</span>')
    if s["pump_hours"]:
        out.append(f'<span class="chip chip--pump">{s["pump_hours"]} h pumping back</span>')
    return '<p class="sc__c">' + "".join(out) + "</p>"


def timeline(mw, day, mini=False, cap=None):
    """24 bars (one per local hour, midnight to midnight). Height = MW against the larger of the day's peak and the
    plant capacity; class = on (above the day's base), base, pump or empty. site.js marks the current hour."""
    base = day_base(mw)
    top = max([abs(v) for v in mw if v] + [cap or 0] + [1])
    cells = []
    for h, v in enumerate(mw):
        if v is None or v == 0:
            cls, hh = "", 0
        elif v < 0:
            cls, hh = " tl__c--pump", abs(v) / top
        elif base and v <= base:
            cls, hh = " tl__c--base", v / top
        else:
            cls, hh = " tl__c--on", v / top
        tip = f"{hour_label(h)}: " + ("no generation" if not v else (f"{abs(v):,.0f} MW pumping" if v < 0 else f"{v:,.0f} MW"))
        cells.append(f'<span class="tl__c{cls}" data-h="{h}" title="{E(tip)}"><i class="tl__b" style="--h:{hh:.3f}"></i></span>')
    s = day_summary(mw)
    label = (f"Generation by hour on {day:%A, %B} {day.day}: " + (f"{s['hours']} hours, peak {s['peak']:,.0f} MW" if s["hours"] else "none"))
    ticks = "" if mini else '<div class="tl__x" aria-hidden="true">' + "".join(f"<span>{t}</span>" for t in ("12a", "3a", "6a", "9a", "12p", "3p", "6p", "9p")) + "</div>"
    return (f'<div class="tl{" tl--mini" if mini else ""}" data-day="{day.isoformat()}" role="img" aria-label="{E(label)}">'
            f'<div class="tl__g">{"".join(cells)}</div>{ticks}</div>')


def range_bar(now, typ, unit="cfs"):
    """Today's value against the usual band (25th to 75th percentile for the date)."""
    p25, p50, p75 = typ
    hi = max(now * 1.15, p75 * 1.6, 1)
    pos = lambda x: max(0.0, min(100.0, x / hi * 100))
    return (f'<div class="rb" role="img" aria-label="{now:,.0f} {unit} now; usually {p25:,.0f} to {p75:,.0f} {unit} for this date">'
            f'<div class="rb__t"><span class="rb__u" style="left:{pos(p25):.1f}%;width:{max(1.5, pos(p75) - pos(p25)):.1f}%"></span>'
            f'<span class="rb__m" style="left:{pos(now):.1f}%"></span></div>'
            f'<div class="rb__l"><span>Usual for the date: <b>{p25:,.0f}–{p75:,.0f}</b> {unit}</span><span>Now <b>{now:,.0f}</b></span></div></div>')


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

    def flow_typical(self, site, when, tzname):
        """(p25, p50, p75) cfs for the local calendar day of `when`, from data/ref/flow_stats.json, or None."""
        st = (getattr(self, "flow_stats", None) or {}).get(site)
        if not st:
            return None
        loc = when.astimezone(ZoneInfo(tzname)).date()
        i = (dt.date(2024, loc.month, loc.day) - dt.date(2024, 1, 1)).days
        vals = (st["p25"][i], st["p50"][i], st["p75"][i])
        return vals if all(v is not None for v in vals) else None

    def gauge_side(self, d, gr, tz):
        """Side card: what the river below the dam is doing now, against the usual range for the date."""
        if not gr:
            return ""
        t = gr["at"].astimezone(tz)
        when = f'<time datetime="{gr["at"].strftime("%Y-%m-%dT%H:%M:%SZ")}">{t.strftime("%I:%M %p").lstrip("0")} {t.tzname()}, {t:%a, %b} {t.day}</time>'
        m = [("River flow", f'{gr["cfs"]:,.0f}', "cfs")]
        if gr.get("temp_c") is not None:
            m.append(("Water", f'{gr["temp_c"] * 9 / 5 + 32:,.0f}', "°F"))
        if gr.get("stage_ft") is not None:
            m.append(("Gauge height", f'{gr["stage_ft"]:,.2f}', "ft"))
        tiles = "".join(f'<li><span class="wk">{E(k)}</span><span class="wv">{E(v)}<small>{E(u)}</small></span></li>' for k, v, u in m)
        typ = self.flow_typical(gr["site"], gr["at"], self.dam_tz(d))
        rb = range_bar(gr["cfs"], typ) if typ else ""
        stale = ' <strong class="warn-t">May be out of date.</strong>' if gr["stale"] else ""
        return (f'<div class="wx-side"><h2>{self.ico("drop")}Below the dam now</h2><ul class="wx-m">{tiles}</ul>{rb}'
                f'<p class="wx-note">USGS gauge {self.ext("https://waterdata.usgs.gov/monitoring-location/" + gr["site"].replace("USGS-", "") + "/", gr["name"], "ext src-link")}'
                f', {when}, provisional.{stale} The gauge shows the water in the river now; the schedule is the plan.</p></div>')

    def day_card(self, d, day, mw, lab, info, tzlab):
        """One day: summary, the 24-hour timeline and the numbers in a collapsed table."""
        return (f'<div class="wx-day"><h3>{E(lab)}<small>{E(f"{day:%A, %B} {day.day}")} · {E(tzlab)}</small></h3>'
                f'{day_chips(mw)}{timeline(mw, day, cap=self.dam_cap(d))}'
                f'<details class="wx-more"><summary>Hour-by-hour numbers</summary>{self.sched_table(d, day, mw, tzlab, "t-" + day.isoformat())}</details></div>')

    def dam_cap(self, d):
        p = (self.dam_sched.get(d["id"]) or {}).get("plant") or {}
        return p.get("capacity_mw")

    def dam_card(self, d, show_flow=True):
        """Card for lists: name, river, today's status (filled in the browser) and a mini timeline."""
        today, mw_t, _ = self.dam_today(d)
        tzn = self.dam_tz(d)
        data = json.dumps({"tz": tzn, "d": today.isoformat(), "m": mw_t}, separators=(",", ":"))
        gr = self.gauge_reading(d) if show_flow else None
        st = self.states.get(d["state"], {}).get("name", d["state"])
        if mw_t is None:
            chip, mini = '<span class="chip chip--ghost">Today not posted yet</span>', ""
        else:
            s = day_summary(mw_t)
            static = ("No generation today" if not s["hours"] else
                      (f'{s["above"]} h above base today' if s["base"] else f'{s["hours"]} h today, peak {s["peak"]:,.0f} MW'))
            chip, mini = f'<span class="chip chip--ghost" data-dchip>{E(static)}</span>', timeline(mw_t, today, mini=True, cap=self.dam_cap(d))
        tags = " ".join([d["state"]] + [x for x in d.get("states", []) if x != d["state"]])
        return (f'<li class="sc dcard" data-tags="{E(tags)}" data-text="{E((d["name"] + " " + d["river"] + " " + st + " " + " ".join(d.get("also") or [])).lower())}" '
                f"data-dsched='{E(data)}'><h3 class=\"sc__h\">{self.a(dam_url(d), d['name'])}</h3>"
                f'<p class="sc__m">{E(d["river"])} · {E(st)}</p>{mini}<div class="sc__c">{chip}'
                + (f'<span class="chip chip--ghost">Below: {gr["cfs"]:,.0f} cfs</span>' if gr else "") + "</div></li>")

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
        plant = rec.get("plant") or {}
        river_short = d["river"].replace(" River", "").split(" (")[0]
        title = f"{name} Generation Schedule Today ({river_short})"
        if len(title) > 65:
            title = f"{name} Generation Schedule Today"
        if len(title) + len(" | " + self.brand) <= 65:
            title += " | " + self.brand
        desc = (f"{name} generation schedule for today and tomorrow, hour by hour: megawatts"
                + (", approximate release" if plant.get("full_cfs") else "")
                + (" and the USGS river flow below the dam" if d.get("gauge") else "") + ". Updated every hour.")
        if len(desc) > 160:
            desc = f"{name} generation schedule for today and tomorrow, hour by hour, with the date of each schedule. Updated every hour."
        crumbs = [("Home", "/"), ("Dam release schedules", HUB), (name, url)]
        sections, toc = [], []

        def sec(sid, icon, h, sub, inner, label=None):
            if inner:
                sections.append(self.sec(sid, icon, h, sub, inner))
                toc.append((sid, label or re.sub(r"<[^>]+>", "", h)))

        # facts row
        facts = [("map", f"<b>{E(d['river'])}</b>"), ("loc", E(", ".join(self.states.get(x, {}).get("name", x) for x in d["states"])))]
        if plant.get("units") and plant.get("capacity_mw"):
            facts.append(("bars", f"{plant['units']} unit{'s' if plant['units'] != 1 else ''} · {plant['capacity_mw']:,.0f} MW"))
        if plant.get("full_cfs"):
            facts.append(("drop", f"Full power ≈ {plant['full_cfs']:,.0f} cfs"))
        facts.append(("clock", E(tzlab)))
        facts_html = '<ul class="wx-facts">' + "".join(f"<li>{self.ico(i)}{t}</li>" for i, t in facts) + "</ul>"
        # hero
        if mw_t is not None:
            foot = summary_sentence(name, mw_t, f"{today:%A, %B} {today.day}")
        elif days:
            ld = days[-1][0]
            foot = (f'{E(info["short"])} has not posted {E(f"{today:%A, %B} {today.day}")} yet; the latest posted day is '
                    f'{E(f"{ld:%A, %B} {ld.day}")}.')
        else:
            foot = f'No recent schedule from {E(info["short"])} for {E(name)}. This page checks every hour.'
        sched_json = json.dumps({"tz": tzn, "days": {k.isoformat(): v for k, v in days}}, separators=(",", ":")).replace("</", "<\\/")
        hero_now = (f'<section class="wx-now{"" if mw_t is not None else " wx-now--na"}" aria-label="Generation now" aria-live="polite">'
                    f'<p class="wx-k">{self.ico("clock")}Right now at {E(short)}</p>'
                    f'<span class="wx-pill wx-pill--na" id="dam-pill">{"Schedule below" if mw_t is not None else "Not posted yet"}</span>'
                    f'<p class="wx-big" id="dam-now">{"Find the current hour in the timeline below." if mw_t is not None else "No schedule for today yet."}</p>'
                    f'<p class="wx-sub" id="dam-next" hidden></p><p class="wx-cd" id="dam-cd" hidden></p>'
                    f'<p class="wx-foot">{foot}</p>'
                    f'<script type="application/json" id="dam-sched">{sched_json}</script></section>')
        side = self.gauge_side(d, gr, tz)
        top = f'<div class="wx-hero{"" if side else " wx-hero--one"}">{hero_now}{side}</div>'
        # timeline cards
        cards = []
        for day, mw in days:
            if day < today:
                continue
            lab = "Today" if day == today else ("Tomorrow" if day == today + dt.timedelta(days=1) else f"{day:%A}")
            cards.append(self.day_card(d, day, mw, lab, info, tzlab))
        if mw_t is not None and mw_tm is None:
            cards.append(f'<p class="small muted dnote">Tomorrow’s schedule is not posted yet. This page checks {E(info["short"])} every hour.</p>')
        key = ('<p class="tl__key"><span><i class="k-on"></i>Generating</span>'
               + ('<span><i class="k-base"></i>Base output</span>' if any(day_base(mw) for _, mw in days) else "")
               + ('<span><i class="k-pump"></i>Pumping back</span>' if any(v and v < 0 for _, mw in days for v in mw) else "")
               + "<span><i></i>No generation</span><span>Bar height = MW</span></p>")
        sec("schedule", "cal", "Release timeline", f"Hourly hydropower schedule as posted by {E(info['short'])}.", "".join(cards) + (key if cards else ""),
            label="Timeline")
        how = ('<ul class="dlst"><li><strong>MW (megawatts)</strong> is the planned power output for that hour. Water through the turbines makes the power, '
               'so more MW means more water in the river below the dam.</li>'
               '<li><strong>0 MW</strong> means no generation is planned that hour. The river can still carry a minimum flow, leakage or water through the '
               'spillway or sluice gates, which are not part of this schedule.</li>'
               '<li><strong>Hour ending.</strong> The source posts each hour by its end time; we show the span, so “2–3 pm” is the hour ending at 3 pm.</li>'
               '<li><strong>Downstream delay.</strong> The rise reaches places farther down the river later. Local outfitters and the operator can tell you the usual travel time.</li>'
               + ('<li><strong>Pumping</strong> means the plant uses power to move water from the lower lake back up into the main lake.</li>'
                  if any(v and v < 0 for _, mw in days for v in mw) else "") + "</ul>")
        sec("how-to-read", "info", "How to read the schedule", "", how, label="How to read")
        caution = (f'<div class="dwarn">{self.ico("shield")}<p><strong>Water below a dam can rise fast and with little warning.</strong> '
                   f'Schedules change without notice for weather, power demand or flood control, and horns or lights may be the only signal '
                   f'that a release is starting. Stay out of posted restricted areas, wear a life jacket and watch the water level, not just the clock. '
                   f'{self.brand} is independent and is not a government website. Do not use this page for navigation, flood or safety decisions.</p></div>')
        sec("caution", "shield", "Before you wade, fish or float", "", caution, label="Before you go")
        lk = self.lake_by_id.get(d.get("lake_id") or "")
        if lk and self.lake_url(lk) in self.planned and lk["id"] in self.live_ids:
            sec("lake", "gauge", "The lake behind the dam", "", f'<ul class="lkcs lkcs--nb">{self.home_card(lk, None, True)}</ul>', label="Lake level")
        sib = [o for o in self.dams if o["id"] != d["id"] and (o.get("schedule") or {}).get("source") == src]
        if sib:
            sec("more-dams", "link", f"More schedules from {E(info['short'])}", "Today’s posted schedule at each dam.",
                '<ul class="sc-l sc-l--3">' + "".join(self.dam_card(o, show_flow=False) for o in sib) + "</ul>", label="More dams")
        graph = []
        qa = self.dam_faq(d, today, mw_t, mw_tm, gr, info)
        faq = self.faq_html(qa, graph)
        sec("questions", "help", "Questions", "", f'<div class="qs">{faq}</div>')
        fa = rec.get("fetched_at")
        src_line = ""
        if fa or info.get("url"):
            ft = dt.datetime.fromisoformat(fa.replace("Z", "+00:00")).astimezone(tz) if fa else None
            src_line = (f'<p class="small muted dsrc">Schedule source: {self.ext(info["url"], info["name"], "ext src-link")}'
                        + (f'. Last copied <time datetime="{fa}">{ft.strftime("%I:%M %p").lstrip("0")} {ft.tzname()}, {ft:%a, %b} {ft.day}</time>' if ft else "")
                        + ". The posted schedule is the source’s plan, not a measurement.</p>")
        also = (f'<p class="aka">{E(d["river"])} · {E(", ".join(self.states.get(x, {}).get("name", x) for x in d["states"]))}'
                + (f' · also searched as {E(", ".join(d["also"]))}' if d.get("also") else "") + "</p>")
        toc_html = "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc)
        jump = '<nav class="jump" aria-label="Jump to a section"><ul>' + "".join(f'<li><a href="#{i}">{E(t)}</a></li>' for i, t in toc) + "</ul></nav>"
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + f'<header class="lk-head"><h1>{E(name)} generation schedule</h1>{also}</header>'
                + top + facts_html + jump + f'<div class="layout"><div class="main-col">{"".join(sections)}{src_line}'
                + f'<nav class="xl" aria-label="Related"><h2>More</h2><p class="chips-l">{self.a(HUB, "All dam release schedules")}'
                + (self.a(self.lake_url(lk), lk["name"] + " level") if lk and self.lake_url(lk) in self.planned else "")
                + self.a("/swim/", "Swim spots") + self.a("/sources/", "Data sources") + self.a("/corrections/", "Report a problem") + "</p></nav></div>"
                + f'<aside class="rail"><nav class="toc" aria-label="On this page"><h2>On this page</h2><ol>{toc_html}</ol></nav></aside></div>')
        graph.append({"@type": "Dam", "@id": self.site_url + url + "#dam", "name": name,
                      **({"alternateName": d["also"]} if d.get("also") else {}),
                      "containedInPlace": [{"@type": "State", "name": self.states.get(x, {}).get("name", x)} for x in d["states"]]})
        self.write(url, title, desc, self.with_sprite(body), crumbs=crumbs, lastmod=fa, group="dams", graph=graph, kind="dam",
                   body_class='class="pg-lake pg-dam"', css=("lake", "water"), about_id=self.site_url + url + "#dam")

    def dam_hub(self):
        crumbs = [("Home", "/"), ("Dam release schedules", HUB)]
        ds = sorted(self.dams, key=lambda x: (self.states.get(x["state"], {}).get("name", x["state"]), x["name"]))
        posted = sum(1 for d in ds if self.dam_today(d)[1] is not None)
        rivers = len({d["river"].split(" (")[0] for d in ds})
        summary = ('<ul class="wx-sum"><li><span class="wv wv--on" id="dam-count">–</span><span class="wk">generating this hour</span></li>'
                   f'<li><span class="wv">{len(ds)}</span><span class="wk">dams</span></li>'
                   f'<li><span class="wv">{posted}</span><span class="wk">with today’s schedule posted</span></li>'
                   f'<li><span class="wv">{rivers}</span><span class="wk">rivers</span></li></ul>')
        from collections import Counter
        cnt = Counter(d["state"] for d in ds)
        chips = ('<div class="fbar" data-filter-for="dam-list"><input class="fbar__s" type="search" placeholder="Search a dam, river or lake" aria-label="Search dams">'
                 '<div class="fbar__c" role="group" aria-label="Filter by state"><span class="fbar__l">State</span>'
                 f'<button type="button" class="fchip" data-f="" aria-pressed="true">All<span class="n">{len(ds)}</span></button>'
                 + "".join(f'<button type="button" class="fchip" data-f="{c}" aria-pressed="false">{E(self.states.get(c, {}).get("name", c))}<span class="n">{n}</span></button>'
                           for c, n in sorted(cnt.items(), key=lambda x: self.states.get(x[0], {}).get("name", x[0])))
                 + '</div></div>')
        cards = '<ul class="sc-l sc-l--3" id="dam-list">' + "".join(self.dam_card(d) for d in ds) + '</ul><p class="f-empty" hidden>No dam matches that search.</p>'
        intro = ('<p class="lead">Hour-by-hour hydropower schedules for Corps of Engineers dams in the South and Midwest, copied every hour from the agencies '
                 'that post them, with the river flow at the USGS gauge below each dam. Anglers, paddlers and tubers use them to plan around rising water.</p>')
        srcs = "".join(f'<li>{self.ext(v["url"], v["name"])}: ' + str(sum(1 for d in self.dams if (d.get("schedule") or {}).get("source") == k))
                       + " dams</li>" for k, v in SRC_INFO.items())
        body = ("{{sprite}}" + self.crumbs_html(crumbs) + '<header class="lk-head"><h1>Dam release and generation schedules</h1></header>'
                + intro + summary + chips + cards
                + '<p class="tl__key"><span><i class="k-on"></i>Generating</span><span><i class="k-base"></i>Base output</span><span><i></i>No generation</span>'
                  '<span>Each bar is one hour of today, midnight to midnight, local time</span></p>'
                + self.sec("sources", "book", "Where the schedules come from", "", f'<ul class="dlst">{srcs}</ul>'
                           '<p class="small">TVA dams (South Holston, Norris, Cherokee and others) are not listed yet: TVA’s schedule pages '
                           'block automated reading, and we only show data we can check every hour.</p>')
                + f'<div class="dwarn">{self.ico("shield")}<p>Schedules change without notice. Water below a dam can rise fast. '
                  f'{self.brand} is independent and is not a government website; do not use it for navigation, flood or safety decisions.</p></div>')
        self.write(HUB, f"Dam Release & Generation Schedules Today | {self.brand}",
                   f"Today's hydropower generation schedules for {len(self.dams)} Corps of Engineers dams (Table Rock, Bull Shoals, Center Hill, "
                   f"Wolf Creek, Buford and more), hour by hour, updated every hour.",
                   self.with_sprite(body), crumbs=crumbs, lastmod=self.dam_gen_at, group="dams", kind="hub",
                   body_class='class="pg-lake pg-dam"', css=("lake", "water"))

    def lake_dam_block(self, lk):
        """Lake page block: today's posted schedule at its dam as a card with the mini timeline (status filled in the browser)."""
        ds = [d for d in self.dams_by_lake.get(lk["id"], []) if dam_url(d) in self.planned]
        if not ds:
            return ""
        return '<ul class="sc-l">' + "".join(self.dam_card(d) for d in ds) + "</ul>"

    def build_dams(self):
        if HUB not in self.planned:
            return
        for d in self.dams:
            self.dam_page(d)
        self.dam_hub()
