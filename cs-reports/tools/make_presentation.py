#!/usr/bin/env python3
"""Two-page CS weekly presentation: Anthony's snapshot + Kent's layout, real numbers only.

Usage: make_presentation.py <out_dir_of_cs_weekly_report> <inputs.json> <out.html> [--facts]

inputs.json: the automatic numbers written by prep_inputs.py (weeks, Shopify
order bases, units sold, Zendesk reply metrics) plus the week's words, written
by whoever builds the report: product_questions, other_breakdown and "text"
(banner line, the three fixes, quotes, callouts). See inputs-2026-11-23.json.

A week whose tickets.csv is missing is read from history.json, which this
script keeps up to date, so only the report week has to be sorted.
--facts prints the week's counts (for writing the text) and stops.
"""
import base64, collections, csv, html, json, re, sys
import datetime as dt
from pathlib import Path

OUT, INP, DEST = Path(sys.argv[1]), json.load(open(sys.argv[2])), sys.argv[3]
FACTS = "--facts" in sys.argv
HERE = Path(__file__).resolve().parent
HIST_PATH = Path(INP.get("history", HERE.parent / "history.json"))
HIST = json.load(open(HIST_PATH)) if HIST_PATH.exists() else {}
T = INP.get("text", {})
WEEKS = INP["weeks"]                     # oldest .. report week
REPORT = WEEKS[-1]
e = html.escape

BLUE, RED, INK, MUTE, LINE, SOFT = "#1f3f9a", "#c8102e", "#111111", "#666666", "#e4e4e4", "#f4f4f4"


def load(week):
    rows = list(csv.DictReader(open(OUT / week / "tickets.csv")))
    for x in rows:
        x["amazon"] = bool(x["amazon_orders"]) or bool(re.search(r"(?i)amazon", x["summary"] + " " + x["product"]))
        x["shop"] = (not x["amazon"]) and bool(x["shopify_orders"] or x["product_source"] == "Shopify order")
        x["dmg"] = x["damage_type"] not in ("", "none")
        x["vendor"] = x["contact_reason"].startswith("Wholesale")
        x["cust"] = bool(x["contact_reason"]) and x["is_spam"] != "True" and x["is_social_post"] != "True" and not x["vendor"]
        x["sku1"] = x["product_sku"] if x["product_sku"] and "; " not in x["product_sku"] else ""
    return rows


def summary(week, S, c):
    seen, orders = set(), []
    for x in S:
        if x["dmg"] and x["sku1"]:
            key = (x["sku1"], (x["shopify_orders"].split() or [x["ticket_id"]])[0])
            if key not in seen:
                seen.add(key)
                orders.append([key[0], key[1], x["product"]])
    return dict(base=INP["base"][week], shop=len(S), shop_dmg=sum(x["dmg"] for x in S),
                shop_upset=sum(x["mood"] in ("frustrated", "angry") for x in S),
                reasons=dict(collections.Counter(x["contact_reason"] for x in c)), dmg_orders=orders)


def from_summary(sm):
    b = sm["base"]
    return dict(base=b, contact=sm["shop"] / b * 100, damage=sm["shop_dmg"] / b * 100, upset=sm["shop_upset"] / b * 100,
                reasons=collections.Counter(sm["reasons"]), dmg_orders=sm["dmg_orders"], shop_dmg=sm["shop_dmg"])


def stats(week):
    if not (OUT / week / "tickets.csv").exists():
        if week not in HIST:
            sys.exit(f"no tickets.csv and no history for week {week}")
        return from_summary(HIST[week])
    rows = load(week)
    c = [x for x in rows if x["cust"]]
    S = [x for x in c if x["shop"]]
    sm = summary(week, S, c)
    HIST[week] = sm
    return dict(from_summary(sm), rows=rows, cust=c, S=S, A=[x for x in c if x["amazon"]],
                O=[x for x in c if not x["amazon"] and not x["shop"]])


W = {w: stats(w) for w in WEEKS}
R, P = W[REPORT], W[WEEKS[-2]]
rows, cust, S, A, O = R["rows"], R["cust"], R["S"], R["A"], R["O"]
SD, AD, OD = [x for x in S if x["dmg"]], [x for x in A if x["dmg"]], [x for x in O if x["dmg"]]
D = [x for x in cust if x["dmg"]]
ch = collections.Counter(x["channel"] for x in rows)
spam = sum(x["is_spam"] == "True" for x in rows)
social = sum(x["is_social_post"] == "True" and x["is_spam"] != "True" for x in rows)
# Newer tickets.csv files carry a set_aside column: "Missed call, no voicemail" or
# "Merged into #N" (a duplicate of another ticket). Older files have no column.
if rows and "set_aside" in rows[0]:
    empty = sum(x["set_aside"].startswith("Missed call") for x in rows)
    merged = sum(x["set_aside"].startswith("Merged") for x in rows)
    autocancel = sum(x["set_aside"].startswith("Shopify cancel") for x in rows)
else:
    empty = sum(x["phone_kind"].startswith("missed") for x in rows)
    merged = 0
    autocancel = 0
vendor = sum(x["vendor"] and x["is_spam"] != "True" and x["is_social_post"] != "True" for x in rows)
mood = collections.Counter(x["mood"] for x in cust)
missing_amz = sum(x["damage_type"] == "missing hardware or parts" for x in AD)
missing_shop = sum(x["damage_type"] == "missing hardware or parts" for x in SD)
breakage = ("broken glass or acrylic", "cracked or broken frame", "scratched, chipped or dented frame")
shop_break = sum(x["damage_type"] in breakage for x in SD)
Z = INP["zendesk"]
assert len(cust) + spam + social + empty + vendor + merged + autocancel == len(rows), "ticket buckets must add up"
assert len(S) + len(A) + len(O) == len(cust)

font = "".join(
    f"@font-face{{font-family:'DM Sans';font-weight:{w};src:url(data:font/woff2;base64,"
    f"{base64.b64encode(open(INP.get('font_dir', str(HERE / 'assets')) + f'/dm-sans-latin-{w}-normal.woff2','rb').read()).decode()}) format('woff2')}}"
    for w in (400, 500, 600, 700))
logo = base64.b64encode(open(INP.get("logo", str(HERE / "assets" / "americanflat-logo.png")), "rb").read()).decode()


def wk_label(w):
    import datetime as dt
    d = dt.date.fromisoformat(w)
    return f"{d:%b} {d.day}"


def dots(n, color):
    k = round(n)
    return '<div class="dots">' + "".join(
        f'<i style="background:{color}"></i>' if i < k else "<i></i>" for i in range(100)) + "</div>"


def spark(key, color):
    vals = [W[w][key] for w in WEEKS]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.25 or 0.5
    lo, hi = lo - pad, hi + pad
    xs = [8 + i * (184 / (len(vals) - 1)) for i in range(len(vals))]
    ys = [34 - (v - lo) / (hi - lo) * 28 for v in vals]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    circles = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{3.2 if i == len(xs) - 1 else 2.2}" fill="{color if i == len(xs) - 1 else "#9a9a9a"}" stroke="#fff" stroke-width="1.5"/>'
                      for i, (x, y) in enumerate(zip(xs, ys)))
    labels = "".join(f'<text x="{x:.1f}" y="47" text-anchor="middle">{e(wk_label(w))}</text>' for x, w in zip(xs, WEEKS))
    return (f'<svg viewBox="0 0 200 50" class="spark"><polyline points="{pts}" fill="none" stroke="#b5b5b5" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"/>{circles}{labels}</svg>')


def change(key, better_down=True):
    now, prev = R[key], P[key]
    if round(now, 1) == round(prev, 1):
        return f'<div class="chg flat">● Same as last week ({prev:.1f})</div>'
    up = now > prev
    good = (not up) if better_down else up
    arrow = "▲" if up else "▼"
    return (f'<div class="chg {"good" if good else "bad"}"><b>{arrow}</b> {"Up" if up else "Down"} from '
            f'{prev:.1f} last week</div>')


def kpi(key, label, n, color):
    return (f'<div class="kpi"><div class="kt"><div><div class="big">{R[key]:.1f}</div><div class="kl">{label}</div>'
            f'<div class="ks">{n} orders</div></div>{dots(R[key], color)}</div>{change(key)}{spark(key, color)}'
            f'<div class="kf">Last {len(WEEKS)} weeks</div></div>')


def bars(items, prev=None, top=None, hi=None):
    m = max(v for _, v in items)
    out = []
    for i, (k, v) in enumerate(items[:top] if top else items):
        tick = ""
        if prev is not None and prev.get(k):
            tick = f'<span class="tick" style="left:{min(prev[k] / m, 1) * 100:.1f}%"></span>'
        col = RED if (hi and k == hi) else BLUE
        out.append(f'<div class="brow"><div class="bl">{e(k)}</div><div class="bt"><div class="bb" style="width:{v / m * 100:.1f}%;'
                   f'background:{col}"></div>{tick}</div><div class="bv">{v}</div></div>')
    return "".join(out)


def squares(items, color_for):
    return "".join(
        f'<div class="srow"><div class="sl">{e(k)}</div><div class="sq">{"".join(f"<i style=background:{color_for(k)}></i>" for _ in range(v))}</div>'
        f'<div class="sv">{v}</div></div>' for k, v in items)


LBL = {"broken glass or acrylic": "Broken glass", "cracked or broken frame": "Cracked frame",
       "scratched, chipped or dented frame": "Scratched or dented", "manufacturing defect": "Factory defect",
       "packaging damage only": "Box damaged only", "damaged print or mat": "Print or mat",
       "missing hardware or parts": "Missing hardware", "other damage": "Damage, type unclear"}


def dmg_items(xs):
    c = collections.Counter(LBL[x["damage_type"]] for x in xs)
    unclear = c.pop("Damage, type unclear", 0)
    items = sorted(c.items(), key=lambda kv: -kv[1])
    return items + ([("Damage, type unclear", unclear)] if unclear else [])


def sq_color(k):
    return RED if k == "Missing hardware" else ("#bdbdbd" if k == "Damage, type unclear" else BLUE)


# products to watch: Shopify damage reports over all loaded weeks, single SKU
prod = collections.Counter()
prod_now = collections.Counter()
names = {}
seen = set()
for w in WEEKS:
    for sku, order, name in W[w]["dmg_orders"]:
        names.setdefault(sku, name)
        if (sku, order) in seen:
            continue
        seen.add((sku, order))
        prod[sku] += 1
        if w == REPORT:
            prod_now[sku] += 1
units = INP["units_sold"]
watch = sorted(prod.items(), key=lambda kv: (-kv[1], -prod_now[kv[0]], names[kv[0]]))[:4]
shop_dmg_all = sum(W[w]["shop_dmg"] for w in WEEKS)
shop_dmg_sku = sum(prod.values())

reasons = [(k, v) for k, v in R["reasons"].most_common() if k != "Other"]
prev_reasons = dict(P["reasons"])
REN = {"Where is my order / tracking": "Where is my order", "Cancel or change order": "Cancel or change",
       "Discount, price or payment": "Discount or payment"}
reasons = [(REN.get(k, k), v) for k, v in reasons]
prev_reasons = {REN.get(k, k): v for k, v in prev_reasons.items()}

json.dump(HIST, open(HIST_PATH, "w"), indent=1, sort_keys=True)
if FACTS:
    print(json.dumps(dict(
        week=REPORT, tickets=len(rows), customers=len(cust), spam=spam, social=social, empty_missed_calls=empty, merged=merged, autocancel=autocancel, vendor=vendor,
        shopify=len(S), amazon=len(A), no_order=len(O), damage_all=len(D), damage_shopify=len(SD), damage_amazon=len(AD), damage_no_order=len(OD),
        damage_types_shopify=dict(collections.Counter(x["damage_type"] for x in SD)),
        damage_types_amazon=dict(collections.Counter(x["damage_type"] for x in AD)),
        reasons=dict(R["reasons"]), reasons_last_week=dict(P["reasons"]), channels=dict(ch),
        phone_kinds=dict(collections.Counter(x["phone_kind"] for x in rows if x["channel"] == "phone")),
        mood=dict(mood), rates={k: round(R[k], 1) for k in ("contact", "damage", "upset")},
        rates_last_week={k: round(P[k], 1) for k in ("contact", "damage", "upset")}), indent=1))
    sys.exit(0)


# Reply-time boxes. With zendesk.email (from prep_inputs.py) they show email
# and contact-form replies only, against last week measured the same way.
EM = Z.get("email")
if EM:
    pv = EM.get("prev_median_h")
    if pv is None:
        vs = ""
    elif round(EM["median_h"], 1) == round(pv, 1):
        vs = f" · same as last week"
    else:
        vs = f" · {'up' if EM['median_h'] > pv else 'down'} from {pv:.1f}h last week"
    if T.get("reply_basis") == "clock" and EM.get("clock_median_h") is not None:
        cur, pv = EM["clock_median_h"], EM.get("prev_clock_median_h")
        vs = "" if pv is None else (" · same as last week" if round(cur, 1) == round(pv, 1) else
                                    f" · {'up' if cur > pv else 'down'} from {pv:.1f}h last week")
        reply_box = (f'<div class="ht"><div class="big">{cur:.1f}h</div><div class="kl">typical first email reply</div>'
                     f'<div class="ks">Clock time{vs} ({EM["replied"]} emails)</div></div>')
        over_box = (f'<div class="ht alert"><div class="big">{EM["clock_over_day"]}</div><div class="kl">emails waited over a day</div>'
                    f'<div class="ks">of the {EM["replied"]} that got a reply</div></div>')
    else:
        reply_box = (f'<div class="ht"><div class="big">{EM["median_h"]:.1f}h</div><div class="kl">typical first email reply</div>'
                     f'<div class="ks">Open hours{vs} ({EM["replied"]} emails)</div></div>')
        over_box = (f'<div class="ht alert"><div class="big">{EM["over_day"]}</div><div class="kl">emails waited over 8 open hours</div>'
                    f'<div class="ks">of the {EM["replied"]} that got a reply</div></div>')
    def wl(w):
        a, b = dt.date.fromisoformat(w["week"]), dt.date.fromisoformat(w["last"])
        return f"{a:%b} {a.day}–{b.day if a.month == b.month else f'{b:%b} {b.day}'}"

    def by_week(key):
        """Per-week figures when a report spans weeks, so the tile shows the change (Anthony, 2026-12-24)."""
        wk = [w for w in EM.get(key, []) if w["total"]]
        if len(wk) < 2:
            return None
        return (" → ".join(f"{w['on'] / w['total'] * 100:.0f}%" for w in wk),
                " · ".join(f"{wl(w)}: {w['on']} of {w['total']}" for w in wk))

    if "solved_2d" in EM and EM["replied"]:
        pct_now = EM["solved_2d"] / EM["replied"] * 100
        pct_prev = EM["prev_solved_2d"] / EM["prev_replied"] * 100 if EM.get("prev_replied") else None
        vs2 = "" if pct_prev is None else (" · same as last week" if round(pct_now) == round(pct_prev) else
                                          f" · {'up' if pct_now > pct_prev else 'down'} from {pct_prev:.0f}% last week")
        over_box = (f'<div class="ht"><div class="big">{pct_now:.0f}%</div><div class="kl">emails solved within 2 days</div>'
                    f'<div class="ks">{EM["solved_2d"]} of {EM["replied"]}{vs2}</div></div>')
        sw = by_week("solved_2d_by_week")
        if sw:
            over_box = (f'<div class="ht"><div class="big">{sw[0]}</div><div class="kl">emails solved within 2 days</div>'
                        f'<div class="ks">{sw[1]}</div></div>')
else:
    reply_box = f'''<div class="ht"><div class="big">{(f"{Z['median_first_reply_h']:.1f}h" if 'median_first_reply_days' in Z else f"{Z['median_first_reply_h']:.0f}h")}</div><div class="kl">{'open hours to first reply' if 'median_first_reply_days' in Z else 'typical first reply'}</div><div class="ks">Median wait for a written reply ({Z['replied']} tickets)</div></div>'''
    over_box = f'''<div class="ht alert"><div class="big">{Z['over_day']}</div><div class="kl">{'waited over 8 open hours' if 'median_first_reply_days' in Z else 'waited over a day'}</div><div class="ks">of the {Z['replied']} that got a reply</div></div>'''

# Reply target tile (Anthony, 2026-12-24): answered within 2 business days in the holiday
# season, 1 otherwise. Falls back to the damage total for older inputs without it.
if EM and "on_target" in EM:
    tot = EM["replied"] + EM.get("late_open", 0)
    pct_t = EM["on_target"] / tot * 100 if tot else 0
    ptot = (EM.get("prev_replied") or 0) + (EM.get("prev_late_open") or 0)
    vs_t = f" · {EM['prev_on_target'] / ptot * 100:.0f}% last week" if ptot and EM.get("prev_on_target") is not None else ""
    days = EM.get("target_days") or [1]
    tgt = "2 business days (holiday target)" if days == [2] else "1 business day" if days == [1] else "1–2 business days (holiday target where it applies)"
    target_box = (f'<div class="ht"><div class="big">{pct_t:.0f}%</div><div class="kl">answered on target</div>'
                  f'<div class="ks">{EM["on_target"]} of {tot} emails within {tgt}{vs_t}</div></div>')
    tw = by_week("on_target_by_week")
    if tw:  # a report spanning weeks shows each week, so a bad week and a good one don't blur
        target_box = (f'<div class="ht"><div class="big">{tw[0]}</div><div class="kl">answered on target</div>'
                      f'<div class="ks">{tw[1]} emails</div></div>')
else:
    target_box = (f'<div class="ht"><div class="big">{len(D)}</div><div class="kl">damage reports, all stores</div>'
                  f'<div class="ks">Shopify {len(SD)} · Amazon {len(AD)} · no order {len(OD)}</div></div>')

pq = INP["product_questions"]
other = INP["other_breakdown"]

css = f"""{font}
@page {{ size: Letter; margin: 0 }}
*{{box-sizing:border-box}}
body{{margin:0;font-family:'DM Sans',Inter,Arial,sans-serif;color:{INK};background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
.page{{width:8.5in;height:11in;padding:.34in .42in .3in;position:relative;overflow:hidden;page-break-after:always;display:flex;flex-direction:column}}
.page:last-child{{page-break-after:auto}}
.logo{{display:block;margin:0 auto 6px;height:19px}}
.head{{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:10px}}
h1{{font-size:26px;margin:0;font-weight:700;letter-spacing:-.4px}} .sub{{font-size:11px;color:{MUTE};margin-top:2px}}
.hr{{font-size:10px;color:{MUTE};text-align:right;line-height:1.4}}
.banner{{background:#111;color:#fff;border-radius:8px;padding:13px 18px 13px 44px;position:relative;margin-bottom:14px}}
.banner:before{{content:"";position:absolute;left:18px;top:19px;width:13px;height:13px;border-radius:50%;background:{RED}}}
.banner b{{font-size:21px;display:block;letter-spacing:-.2px}} .banner span{{font-size:11.5px;color:#ddd}}
h2{{font-size:15px;margin:0 0 7px;font-weight:700}} h2 small{{font-size:10.5px;color:{MUTE};font-weight:400;margin-left:6px}}
.kpis{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px}}
.kpi{{border:1px solid {LINE};border-radius:8px;padding:10px 12px 8px}}
.kt{{display:flex;justify-content:space-between;gap:6px}}
.big{{font-size:38px;font-weight:700;line-height:1;letter-spacing:-1px}} .kl{{font-size:12.5px;font-weight:600;margin-top:4px}} .ks{{font-size:10px;color:{MUTE}}}
.dots{{display:grid;grid-template-columns:repeat(10,7px);gap:2.5px;align-content:start}} .dots i{{width:7px;height:7px;border-radius:50%;background:#e2e2e2}}
.chg{{font-size:11px;font-weight:600;margin:8px 0 2px}} .chg b{{display:inline-block;width:16px;height:16px;border-radius:50%;text-align:center;line-height:16px;font-size:8px;margin-right:4px}}
.chg.good b{{border:1.5px solid #111;color:#111;line-height:13px}} .chg.bad b{{background:{RED};color:#fff}} .chg.flat{{color:{MUTE}}}
.spark{{width:100%;height:44px;display:block}} .spark text{{font-size:7.5px;fill:{MUTE};font-family:'DM Sans',sans-serif}}
.kf{{font-size:9.5px;color:{MUTE};border-top:1px solid {LINE};padding-top:4px;margin-top:2px}}
.fix{{border:1px solid {LINE};border-radius:8px;padding:9px 12px;display:grid;grid-template-columns:34px 1fr 150px;gap:12px;align-items:center;margin-bottom:6px}}
.ic{{width:34px;height:34px;border-radius:50%;background:#111;display:flex;align-items:center;justify-content:center}} .ic svg{{width:17px;height:17px}}
.fix b{{font-size:13px;display:block}} .fix span{{font-size:10.5px;color:#444;line-height:1.35;display:block;margin-top:1px}}
.on{{font-size:12.5px;color:#111;display:inline}} .own{{border-left:1px solid {LINE};padding-left:10px;font-size:10px;color:{MUTE};line-height:1.9}} .own u{{text-decoration:none;border-bottom:1px solid #bbb;display:inline-block;width:78px}}
.note{{font-size:10px;color:{MUTE};margin:2px 0 12px}}
.how{{display:grid;grid-template-columns:repeat(4,1fr);gap:9px}}
.ht{{border:1px solid {LINE};border-radius:8px;padding:9px 11px}} .ht .big{{font-size:28px}} .ht .kl{{font-size:11.5px}} .ht .ks{{font-size:9.5px;line-height:1.35;margin-top:2px}}
.ht.alert .big{{color:{RED}}}
.foot{{margin-top:auto;font-size:8.8px;color:{MUTE};line-height:1.45;border-top:1px solid {LINE};padding-top:6px}}
.rule{{border-top:2px solid #111;padding-top:7px;display:flex;justify-content:space-between;align-items:baseline;margin-bottom:10px}}
.rule h1{{font-size:17px}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:12px}}
.brow{{display:grid;grid-template-columns:120px 1fr 26px;gap:8px;align-items:center;font-size:11px;margin:4px 0}}
.bt{{position:relative;height:13px;background:{SOFT};border-radius:0 4px 4px 0}} .bb{{height:13px;border-radius:0 4px 4px 0}}
.tick{{position:absolute;top:-3px;width:0;height:19px;border-left:2px dotted #333}} .bv{{text-align:right;font-weight:700}}
.card{{border:1px solid {LINE};border-radius:8px;padding:9px 12px}}
table{{width:100%;border-collapse:collapse;font-size:10.5px}} th{{text-align:left;color:{MUTE};font-weight:500;font-size:9.5px;padding:3px 0;border-bottom:1px solid {LINE}}}
td{{padding:4.5px 0;border-bottom:1px solid {LINE}}} td.n,th.n{{text-align:right}}
.srow{{display:grid;grid-template-columns:118px 1fr 20px;gap:6px;align-items:center;font-size:10.5px;margin:3.5px 0}}
.sq{{display:flex;gap:2.5px;flex-wrap:wrap}} .sq i{{width:12px;height:12px;border-radius:2px}} .sv{{text-align:right;font-weight:700}}
.call{{border-left:3px solid {RED};background:{SOFT};padding:6px 9px;font-size:10px;margin-top:7px;border-radius:0 5px 5px 0;line-height:1.4}}
.call.b{{border-color:{BLUE}}}
.quotes{{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin-bottom:11px}}
.q{{border:1px solid {LINE};border-radius:8px;padding:9px 11px;font-size:11px;display:flex;flex-direction:column;justify-content:space-between;line-height:1.38}}
.q div{{border-top:1px solid {LINE};margin-top:8px;padding-top:5px;font-size:9.8px;color:#444}}
.mood{{display:flex;height:16px;gap:2px;border-radius:4px;overflow:hidden;margin-bottom:5px}}
.ml{{display:flex;justify-content:space-between;font-size:10px}} .ml span i{{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:-1px}}
.prodn{{font-weight:600}} .sku{{color:{MUTE};font-size:9px}}
"""

ICON_BOX = '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linejoin="round"><path d="M12 2 3 7v10l9 5 9-5V7z"/><path d="M3 7l9 5 9-5M12 12v10"/></svg>'
ICON_PHONE = '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linejoin="round"><path d="M5 3h4l2 5-2.5 1.5a11 11 0 0 0 6 6L16 13l5 2v4a2 2 0 0 1-2 2A17 17 0 0 1 3 5a2 2 0 0 1 2-2z"/></svg>'
ICON_CHAT = '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linejoin="round"><path d="M4 4h16v12H8l-4 4z"/><path d="M8 9h8M8 12h5"/></svg>'

voicemail = sum(x["phone_kind"] == "voicemail" for x in rows)
blank_vm = other.get("Voicemail with no usable message", 0)
chat_lost = other.get("Chat ended before saying why", 0)

ICONS = {"box": ICON_BOX, "phone": ICON_PHONE, "chat": ICON_CHAT}
fixes_html = "".join(
    f'<div class="fix"><div class="ic">{ICONS.get(f.get("icon"), ICON_BOX)}</div><div><b>{e(f["title"])}</b><span>{e(f["body"])}</span></div>'
    f'<div class="own">Owner<br><b class="on">{e(f["owner"])}</b></div></div>' for f in T["fixes"])
quotes_html = "".join(
    f'<div class="q">“{e(q["text"])}”<div><b>{e(q["tag"])}</b> {e(q["note"])} · #{e(str(q["ticket"]))}</div></div>' for q in T["quotes"])

page1 = f"""
<div class="page">
<img class="logo" src="data:image/png;base64,{logo}" alt="americanflat">
<div class="head"><div><h1>Customer service this week</h1><div class="sub">{e(INP['range_label'])} · Built by Anthony and the CX team</div></div>
<div class="hr">Zendesk tickets, sorted by Claude<br>Page 1 of 2 · the week in one page</div></div>

<div class="banner"><b>About {round(R['damage'])} in every 100 Shopify orders arrive damaged.</b>
<span>{e(T['banner_sub'])}</span></div>

<h2>Out of every 100 Shopify orders<small>{R['base']:,} orders placed {e(INP['base_label'][REPORT])} · damage shows up 1–2 weeks after ordering</small></h2>
<div class="kpis">{kpi('contact', 'contacted us', len(S), BLUE)}{kpi('damage', 'reported damage', len(SD), RED)}{kpi('upset', 'were upset', sum(x['mood'] in ('frustrated','angry') for x in S), '#111')}</div>

<h2>Three things we are fixing<small>one owner each</small></h2>
{fixes_html}
<div class="note">{e(T['fixes_note'])}</div>

<h2>How fast we answered<small>{e(T.get('how_fast_note', 'customer tickets only'))} · {e('clock time, every hour counted' if T.get('reply_basis') == 'clock' else Z.get('basis', 'every hour counted'))}</small></h2>
<div class="how">
{reply_box}
{over_box}
<div class="ht alert"><div class="big">{Z['open_no_reply']}</div><div class="kl">{'past the reply target' if EM and 'on_target' in EM else 'waiting over 1 business day'}</div><div class="ks">No reply from us as of {e(Z['as_of'])}{'' if Z.get('open_no_reply_recent') is None else f" · {Z['open_no_reply_recent']} newer ones still inside it"}</div></div>
{target_box}
</div>

<div class="foot"><b>How we count.</b> {len(rows)} tickets came in; {len(cust)} were customers after setting aside {empty} empty missed calls, {spam} spam, {vendor} vendor pitches, {social} social-post comments{f', {autocancel} automatic Shopify cancellation notices' if autocancel else ''}{f' and {merged} duplicates merged into another ticket' if merged else ''}. A <b>damage report</b> is any customer message reporting damage or a defect ({len(D)}); in {R['reasons'].get('Damaged item',0)} damage was the main reason. <b>Rates</b> are this week's Shopify tickets ÷ Shopify orders placed the two weeks before; Amazon has no order counts yet. <b>Upset</b> = frustrated or angry, read from the tone of the message, not a survey. Reply times come from Zendesk{' for email and the contact form only (chat and phone left out),' if EM else ''}{' counting every hour on the clock, nights and weekends included,' if T.get('reply_basis') == 'clock' else ' and count only open hours (9–5 Eastern, Mon–Fri, holidays left out)' if 'open hours' in Z.get('basis', '') else (' and leave out weekends and holidays' if 'working' in Z.get('basis', '') else ', counting every hour')} and don't include phone callbacks.{' <b>Solved within 2 days</b> = fully solved within 48 hours of arriving, out of every email we answered.' if EM and 'solved_2d' in EM else ''}{' <b>On target</b> = first reply within 2 business days for emails that arrive in the holiday season (Dec 7 – Jan 15), 1 business day otherwise; unanswered emails already past target count as misses.' if EM and 'on_target' in EM else ''}</div>
</div>"""

shop_items, amz_items = dmg_items(SD), dmg_items(AD)
unclear_s = dict(shop_items).get("Damage, type unclear", 0)
total_pq = R["reasons"].get("Product question", 0)

page2 = f"""
<div class="page">
<div class="rule"><h1>The detail</h1><span class="sub">For the team. Giorgio can stop at page one.</span></div>
<div class="two">
<div><h2>{e(T.get('reasons_title') or (reasons[0][0] + ' is the top reason people write'))}</h2>{bars(reasons, prev_reasons, top=7, hi='Damaged item')}
<div class="note" style="margin:5px 0 0">Dotted line is last week. "Other" ({R['reasons'].get('Other',0)}) is {', '.join(f'{v} {k.lower()}' for k, v in other.items())}.</div><h2 style="margin-top:16px">The mood<small>{len(cust)} customers · read from tone, not a survey</small></h2>
<div class="mood">{''.join(f'<div style="flex:{mood[k]};background:{c}"></div>' for k, c in (('satisfied', BLUE), ('neutral', '#e2e2e2'), ('frustrated', '#9a9a9a'), ('angry', RED)))}</div>
<div class="ml">{''.join(f'<span><i style="background:{c}"></i>{n} <b>{mood[k]}</b></span>' for k, n, c in (('satisfied','Happy',BLUE),('neutral','Neutral','#e2e2e2'),('frustrated','Frustrated','#9a9a9a'),('angry','Angry',RED)))}</div></div>
<div><h2>{total_pq} shoppers asked a question before buying</h2><div class="card">
<div class="sub" style="margin:0 0 4px">{e(T['pq_note'])}</div>
<table><tr><th>What they asked</th><th class="n">Times</th></tr>{''.join(f'<tr><td>{e(k)}</td><td class="n"><b>{v}</b></td></tr>' for k, v in pq.items())}</table>
{f'<div class="call b">{e(T["pq_call"])}</div>' if T.get('pq_call') else ''}</div></div>
</div>

<h2>{e(T['damage_title'])}<small>one square per report</small></h2>
<div class="two">
<div class="card"><b style="font-size:12px">Shopify, {len(SD)} reports</b>{squares(shop_items, sq_color)}
{f'<div class="call b">{e(T["shop_call"])}</div>' if T.get('shop_call') else ''}</div>
<div class="card"><b style="font-size:12px">Amazon, {len(AD)} reports</b>{squares(amz_items, sq_color)}
{f'<div class="call">{e(T["amz_call"])}</div>' if T.get('amz_call') else ''}</div>
</div>

<h2>Products to watch<small>damaged Shopify orders, last {len(WEEKS)} weeks · repeat messages about one order count once</small></h2>
<table style="margin-bottom:4px"><tr><th>Product</th><th class="n">This week</th><th class="n">Last {len(WEEKS)} weeks</th><th class="n">Sold, same span</th><th class="n">Per 100 sold</th></tr>
{''.join(f'<tr><td><span class="prodn">{e(names[k])}</span><br><span class="sku">{e(k)}</span></td><td class="n">{prod_now[k]}</td><td class="n"><b>{v}</b></td><td class="n">{units.get(k,0):,}</td><td class="n"><b>{(v / units[k] * 100) if units.get(k) else 0:.1f}</b></td></tr>' for k, v in watch)}
</table>
<div class="note">{shop_dmg_sku} damaged orders in these {len(WEEKS)} weeks name a single product ({shop_dmg_all} damage messages in all). Counts this small point where to look, not a verdict. Amazon has none until order lookup works.</div>

<h2>In customers' words</h2>
<div class="quotes">
{quotes_html}
</div>

<div class="foot"><b>Where they bought:</b> Shopify {len(S)}, Amazon {len(A)}, no order given {len(O)} (= {len(cust)} customers). <b>Channels</b> (all {len(rows)} tickets): {ch['email']} email, {ch['chat']} chat, {ch['phone']} phone, {ch['contact form']} contact form, {ch['social']} social. {e(T.get('phone_note', "Answered phone calls aren't in Zendesk yet, so phone counts only missed calls."))} Products: per 100 sold = damage reports ÷ units sold on Shopify in orders placed {e(INP['units_label'])}.</div>
</div>"""

Path(DEST).write_text(f"<!doctype html><html><head><meta charset='utf-8'><title>CS weekly · {e(INP['range_label'])}</title><style>{css}</style></head><body>{page1}{page2}</body></html>")
print(json.dumps({w: {k: round(W[w][k], 2) for k in ("contact", "damage", "upset")} | {"base": W[w]["base"]} for w in WEEKS}, indent=1))
print("watch", [(k, v, units.get(k)) for k, v in watch], "shop dmg sku", shop_dmg_sku, "/", shop_dmg_all)
