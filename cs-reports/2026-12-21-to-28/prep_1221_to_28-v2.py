#!/usr/bin/env python3
"""Fill the automatic numbers in a CS weekly inputs.json.

Usage: prep_inputs.py <week_start YYYY-MM-DD, a Monday> <tickets.csv of that week> <inputs.json>

Writes: weeks (report week + 3 before), base (Shopify orders placed in the two
weeks before each ticket week), base_label, range_label, units_sold +
units_label (per SKU), zendesk (reply metrics, working days only).
Keeps anything else already in inputs.json (text, product_questions, ...).
Needs: bq CLI (project americanflat), ZENDESK_API (+ ZENDESK_EMAIL).
"""
import csv, datetime as dt, json, os, statistics, subprocess, sys
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

week = dt.date.fromisoformat(sys.argv[1]); csv_path, out = sys.argv[2], Path(sys.argv[3])
assert week.weekday() == 0, "week_start must be a Monday"
inp = json.load(open(out)) if out.exists() else {}
ET = ZoneInfo("America/New_York")
lab = lambda d: f"{d:%b} {d.day}"
weeks = [week - dt.timedelta(weeks=k) for k in (3, 2, 1, 0)]
end = dt.date(2026, 12, 28)  # report Dec 21-28 (Anthony, 2026-12-29)


def bq(sql):
    r = subprocess.run(["bq", "--project_id=americanflat", "query", "--use_legacy_sql=false", "--format=json",
                        "--max_rows=100000", sql], capture_output=True, text=True, check=True)
    return json.loads(r.stdout[r.stdout.index("["):])


orders = {r["d"]: int(r["n"]) for r in bq(f"""
SELECT CAST(DATE(processed_at,'America/New_York') AS STRING) d, COUNT(*) n FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY processed_at DESC) rn FROM shopify.orders)
WHERE rn=1 AND DATE(processed_at,'America/New_York') BETWEEN '{weeks[0] - dt.timedelta(days=14)}' AND '{end}'
GROUP BY d""")}


def base(w):
    days = [w - dt.timedelta(days=i) for i in range(1, 15)]
    return sum(orders.get(str(d), 0) for d in days)


u0 = weeks[0] - dt.timedelta(days=28)
units = {r["sku"]: int(r["units"]) for r in bq(f"""
SELECT sku, SUM(quantity) units FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY line_item_id ORDER BY _ingested_at DESC) rn FROM shopify.order_line_items)
WHERE rn=1 AND sku IS NOT NULL AND DATE(order_created_at,'America/New_York') BETWEEN '{u0}' AND '{end}' GROUP BY sku""")}

# ---- Zendesk reply metrics, working days only (weekends + holidays removed)
def nth(y, m, wd, n):  # nth weekday of month (n=-1: last)
    if n > 0:
        d = dt.date(y, m, 1); d += dt.timedelta((wd - d.weekday()) % 7); return d + dt.timedelta(weeks=n - 1)
    d = dt.date(y, m + 1, 1) - dt.timedelta(days=1); return d - dt.timedelta((d.weekday() - wd) % 7)


HOL = set()
for y in (week.year - 1, week.year, week.year + 1):
    tg = nth(y, 11, 3, 4)
    HOL |= {dt.date(y, 1, 1), nth(y, 5, 0, -1), dt.date(y, 7, 4), nth(y, 9, 0, 1), tg, tg + dt.timedelta(1),
            dt.date(y, 12, 24), dt.date(y, 12, 25), dt.date(y, 12, 31)}
HOL |= {dt.date.fromisoformat(d) for d in inp.get("extra_days_off", [])}


OPEN, CLOSE = 9, 17  # team's open hours, Eastern (Anthony, 2026-12-11); 8 open hours = 1 working day
DAY_H = CLOSE - OPEN

# Reply target (Anthony, 2026-12-24): every ticket answered within 2 business days of arriving
# during the holiday season, and within 1 business day the rest of the year. Season dates:
# Dec 7, 2026 - Jan 15, 2027 (Anthony). Add later seasons to inputs.json as
# "holiday_seasons": [["YYYY-MM-DD", "YYYY-MM-DD"]].
SEASONS = [(dt.date(2026, 12, 7), dt.date(2027, 1, 15))] + [
    (dt.date.fromisoformat(a), dt.date.fromisoformat(b)) for a, b in inp.get("holiday_seasons", [])]


def target_h(a):
    """Open hours allowed for a first reply to a ticket that arrived at a."""
    return 2 * DAY_H if any(s0 <= a.date() <= s1 for s0, s1 in SEASONS) else DAY_H


def working_hours(a, b):
    """Open hours between a and b: Mon-Fri, 9-5 Eastern, holidays left out."""
    t, tot = a, 0.0
    while t < b:
        n = min(b, (t + dt.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0))
        if t.weekday() < 5 and t.date() not in HOL and OPEN <= t.hour < CLOSE:
            tot += (n - t).total_seconds() / 3600
        t = n
    return tot


rows = list(csv.DictReader(open(csv_path)))
cust = [x["ticket_id"] for x in rows if x["contact_reason"] and x["is_spam"] != "True" and x["is_social_post"] != "True"
        and not x["contact_reason"].startswith("Wholesale")]
s = requests.Session(); s.auth = (os.environ.get("ZENDESK_EMAIL", "administrator@americanflat.com") + "/token", os.environ["ZENDESK_API"])
tk = {}
for i in range(0, len(cust), 100):
    d = s.get("https://americanflat.zendesk.com/api/v2/tickets/show_many.json",
              params={"ids": ",".join(cust[i:i + 100]), "include": "metric_sets"}, timeout=60).json()
    ms = {m["ticket_id"]: m for m in d.get("metric_sets", [])}
    for t in d["tickets"]:
        tk[t["id"]] = (t, ms.get(t["id"]))
hrs, open_no, open_chat, open_recent = [], 0, 0, 0
now_et = dt.datetime.now(ET)
for t, m in tk.values():
    mins = (m or {}).get("reply_time_in_minutes", {}).get("calendar")
    if mins is None:
        # Unanswered = New or Open with no reply, matching the Zendesk views. Pending/On-Hold
        # are waiting on the customer, and a ticket we opened ourselves (submitter isn't the
        # customer) never gets a first-reply time, so it isn't unanswered. (Anthony, 2026-12-24)
        if t["status"] in ("new", "open") and t["submitter_id"] == t["requester_id"]:
            # Only count it as overdue once it is past its reply target (2 business days in the
            # holiday season, 1 otherwise); younger ones are still inside the window, so a mid-day
            # run doesn't make the team look behind. (Anthony, 2026-12-24)
            a = dt.datetime.fromisoformat(t["created_at"].replace("Z", "+00:00")).astimezone(ET)
            if working_hours(a, now_et) > target_h(a):
                open_no += 1; open_chat += t["via"]["channel"] in ("chat", "native_messaging", "messaging", "web_messaging")
            else:
                open_recent += 1
        continue
    a = dt.datetime.fromisoformat(t["created_at"].replace("Z", "+00:00")).astimezone(ET)
    hrs.append(working_hours(a, a + dt.timedelta(minutes=mins)))


def email_reply(mon, span=5):
    """Email first-reply time for tickets created Mon-Fri of the week starting mon.
    Email = the email inbox and contact form (not phone voicemails, chat or social).
    Pulled straight from Zendesk the same way for every week, so weeks compare fairly.
    Returns (open hours, clock hours, hours to solve, target hours) per replied ticket, plus
    the number of unanswered emails already past their target (they count as misses)."""
    import re
    ids, url = [], "https://americanflat.zendesk.com/api/v2/search/export.json"
    p = {"query": f"type:ticket created>={mon} created<{mon + dt.timedelta(days=span)}", "filter[type]": "ticket", "page[size]": 1000}
    while url:
        d = s.get(url, params=p, timeout=60).json(); p = None
        ids += [t["id"] for t in d["results"]]
        url = d.get("links", {}).get("next") if d.get("meta", {}).get("has_more") else None
    out, late = [], []
    for i in range(0, len(ids), 100):
        d = s.get("https://americanflat.zendesk.com/api/v2/tickets/show_many.json",
                  params={"ids": ",".join(map(str, ids[i:i + 100])), "include": "metric_sets"}, timeout=60).json()
        ms = {m["ticket_id"]: m for m in d.get("metric_sets", [])}
        for t in d["tickets"]:
            subj = t.get("subject") or ""
            if t["via"]["channel"] not in ("email", "web", "api", "mail"):
                continue
            if re.search(r"\bMissed call\b|\bQuo CX line\b|\bcall from\b|voicemail", subj, re.I):
                continue
            mins = ((ms.get(t["id"]) or {}).get("reply_time_in_minutes") or {}).get("calendar")
            a = dt.datetime.fromisoformat(t["created_at"].replace("Z", "+00:00")).astimezone(ET)
            if mins is None:
                if (t["status"] in ("new", "open") and t["submitter_id"] == t["requester_id"]
                        and working_hours(a, now_et) > target_h(a)):
                    late.append(a.date())
                continue
            fr = ((ms.get(t["id"]) or {}).get("full_resolution_time_in_minutes") or {}).get("calendar")
            solved_h = fr / 60 if fr is not None and t["status"] in ("solved", "closed") else None
            out.append((working_hours(a, a + dt.timedelta(minutes=mins)), mins / 60, solved_h, target_h(a), a.date()))
    return out, late


(em_now, late_now), (em_prev, late_prev) = email_reply(week, 8), email_reply(week - dt.timedelta(weeks=1))


def by_week(em_cur, em_last, ok, late_cur=(), late_last=()):
    """Last week first, then each calendar week of this report, so the tile shows the change.
    A trailing week with only 1 weekday in the report folds into the week before it, so a
    lone Monday isn't shown as its own week. (Anthony, 2026-12-24 / 12-29)"""
    wk = lambda d: d - dt.timedelta(d.weekday())
    groups = {}
    for r in em_cur:
        groups.setdefault(wk(r[-1]), []).append(r)
    keys = sorted(groups)
    if len(keys) > 1 and len({r[-1] for r in groups[keys[-1]] if r[-1].weekday() < 5}) <= 1:
        groups[keys[-2]] += groups.pop(keys[-1]); keys = keys[:-1]
    out = []
    if em_last:
        out.append(dict(week=str(wk(em_last[0][-1])), last=str(max(r[-1] for r in em_last)),
                        on=sum(ok(r) for r in em_last), total=len(em_last) + len(late_last), prev=True))
    # unanswered emails already past target count as misses in the week they arrived
    late_in = {k: 0 for k in keys}
    for d in late_cur:
        late_in[wk(d) if wk(d) in late_in else keys[-1]] += 1
    for k in keys:
        rows = groups[k]
        out.append(dict(week=str(min(r[-1] for r in rows)), last=str(max(r[-1] for r in rows)),
                        on=sum(ok(r) for r in rows), total=len(rows) + late_in[k]))
    return out
def med(v):
    return round(statistics.median(v), 1) if v else None


# open = open hours (Mon-Fri 9-5 Eastern); clock = every hour, nights and weekends included
email = dict(median_h=med([o for o, c, *_ in em_now]) or 0, replied=len(em_now),
             over_day=sum(o > DAY_H for o, c, *_ in em_now),
             prev_median_h=med([o for o, c, *_ in em_prev]), prev_replied=len(em_prev),
             clock_median_h=med([c for o, c, *_ in em_now]), clock_over_day=sum(c > 24 for o, c, *_ in em_now),
             prev_clock_median_h=med([c for o, c, *_ in em_prev]),
             # solved within 2 days (48 clock hours) of arriving, out of every answered email;
             # Anthony's target, 2026-12-11 (from Andrea's "closed before the SLA" idea)
             solved_2d=sum(v is not None and v <= 48 for _, _, v, *_ in em_now),
             prev_solved_2d=sum(v is not None and v <= 48 for _, _, v, *_ in em_prev),
             # answered within the reply target (2 business days in the holiday season, 1 otherwise);
             # unanswered emails already past target count as misses. (Anthony, 2026-12-24)
             on_target=sum(o <= tg for o, _, _, tg, _ in em_now), late_open=len(late_now),
             prev_on_target=sum(o <= tg for o, _, _, tg, _ in em_prev), prev_late_open=len(late_prev),
             target_days=sorted({round(tg / DAY_H) for *_, tg, _ in em_now}),
             # one entry per calendar week (Mon-Sun) the emails arrived in; the page splits the
             # tile when a report spans more than one week (Anthony, 2026-12-24)
             on_target_by_week=by_week(em_now, em_prev, lambda r: r[0] <= r[3], late_now, late_prev),
             solved_2d_by_week=by_week(em_now, em_prev, lambda r: r[2] is not None and r[2] <= 48))

today = dt.date.today()
inp.update(
    week_start=str(week), weeks=[str(w) for w in weeks],
    base={**{str(w): base(w) for w in weeks}, str(week): base(week) + round(base(week + dt.timedelta(7)) / 5)},
    base_label={str(week): f"{lab(week - dt.timedelta(14))}–{(week - dt.timedelta(1)).day if (week - dt.timedelta(14)).month == (week - dt.timedelta(1)).month else lab(week - dt.timedelta(1))}"},
    range_label="Dec 21 – 28, 2026 (Mon–Fri, closed Dec 24–25)",
    units_sold=units, units_label=f"{lab(u0)} – {lab(end)}",
    zendesk=dict(median_first_reply_h=round(statistics.median(hrs), 1) if hrs else 0,
                 median_first_reply_days=round(statistics.median(hrs) / DAY_H, 1) if hrs else 0, replied=len(hrs),
                 over_day=sum(h > DAY_H for h in hrs), open_no_reply=open_no, open_no_reply_chat=open_chat, open_no_reply_recent=open_recent,
                 as_of=f"{lab(now_et)}, {now_et:%-I:%M %p} ET", basis="open hours only, 9\u20135 Eastern", email=email))
json.dump(inp, open(out, "w"), indent=1)
print(json.dumps({k: v for k, v in inp.items() if k not in ("units_sold", "text")}, indent=1))
