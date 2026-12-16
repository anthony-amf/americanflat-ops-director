"""Weekly customer-service tracker: is it getting better, and is the cause upstream?

Reads every out/<week>/ the weekly report has written (run it with --include-weekends
so a week is Monday to Sunday, the same as the order counts), adds that week's Shopify
order count, and writes one page that shows each measure over time:

  - customers who contacted us, per 100 orders  ("what % of orders start a ticket")
  - customers with a damaged item, per 100 orders  ("what % of orders arrive damaged")
  - where-is-my-order and missing-item customers, per 100 orders
  - email reply time and share answered within 1 business day
  - chat replies the customer likely never saw
  - share of missed callers who had to call again

Counts are of distinct customers (Zendesk requester), so one person writing three
times counts once. Shopify's automatic cancel notices, merged tickets and missed calls
without a voicemail are left out, the same as in the weekly report.

Contacts also include Amazon, Target and other marketplace customers, while the order
count is Shopify only, so the per-order rates run a little high. The trend is what to
read.

Usage:
  python cs_trend.py                 # writes ../cx/cs-weekly-tracker.html and out/trend.json
  python cs_trend.py --no-shopify    # use only the stored order counts
"""
import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cs_weekly_report as m  # noqa: E402

ORDERS = HERE / "orders_per_week.csv"  # Shopify orders per Mon-Sun week; counts only, committed
PAGE = HERE.parent / "cx" / "cs-weekly-tracker.html"
TEMPLATE = HERE / "trend_template.html"


def order_counts(weeks, use_api: bool) -> dict:
    stored = {r["week_start"]: int(r["shopify_orders"]) for r in csv.DictReader(ORDERS.open())} \
        if ORDERS.exists() else {}
    if use_api:
        m.load_dotenv(HERE / ".env")
        m.load_dotenv(HERE.parent / ".env")
        store, tok = m.env("SHOPIFY_STORE"), m.env("SHOPIFY_ADMIN_TOKEN")
        cid, sec = m.env("SHOPIFY_CLIENT_ID"), m.env("SHOPIFY_CLIENT_SECRET")
        if store and not tok and cid and sec:
            tok = m.shopify_client_token(store, cid, sec)
        if store and tok:
            shop = m.Shopify(store, tok, m.env("SHOPIFY_API_VERSION", default="2026-10"))
            for w in weeks:
                start = dt.date.fromisoformat(w)
                # Without read_all_orders Shopify only sees the last 60 days; a week that
                # straddles that line comes back short, so ask only about recent weeks.
                if start < dt.date.today() - dt.timedelta(days=53):
                    continue
                q = f"created_at:>={start} created_at:<{start + dt.timedelta(days=7)}"
                d = shop.gql("query($q:String!){ordersCount(query:$q,limit:null){count}}", {"q": q})
                n = (d.get("ordersCount") or {}).get("count") or 0
                if n:
                    stored[w] = n
            ORDERS.write_text("week_start,shopify_orders\n" + "".join(f"{w},{n}\n" for w, n in sorted(stored.items())))
    return stored


def week_row(folder: Path, orders: int) -> dict | None:
    summ = json.loads((folder / "summary.json").read_text())
    if summ.get("weekdays_only", True) is not False:
        m.log(f"skip {folder.name}: weekdays only; rerun with --include-weekends")
        return None
    rows = list(csv.DictReader((folder / "tickets.csv").open()))
    if rows and "requester_id" not in rows[0]:
        m.log(f"skip {folder.name}: written before requester_id; rerun the week")
        return None
    real = [r for r in rows if not r["set_aside"] and not m.SHOPIFY_CANCEL_NOTICE.match(r["subject"] or "")
            and r["is_spam"] not in ("True", "true") and r["is_social_post"] not in ("True", "true")
            and r["contact_reason"] != "Wholesale, partnership or vendor pitch"]

    def people(rs):
        return len({r["requester_id"] or r["ticket_id"] for r in rs})

    by_reason = lambda *names: people([r for r in real if r["contact_reason"] in names])  # noqa: E731
    R = summ.get("reach") or {}
    per100 = lambda n: round(100 * n / orders, 1) if orders else None  # noqa: E731
    customers = people(real)
    return {
        "week": folder.name,
        "orders": orders,
        "contacts": len(real),
        "customers": customers,
        "customers_per_100": per100(customers),
        "damaged_per_100": per100(by_reason("Damaged item")),
        "wismo_per_100": per100(by_reason("Where is my order / tracking")),
        "missing_per_100": per100(by_reason("Missing item or part", "Wrong item received")),
        "email_median_hours": R.get("written_median_hours"),
        "email_within_1_day_pct": round(100 * R["written_within_1_day"] / R["written"]) if R.get("written") else None,
        "chat_unseen": R.get("chats_reply_likely_unseen"),
        "callers_again_pct": round(100 * R["callers_2plus"] / R["unanswered_callers"])
        if (R.get("unanswered_callers") or 0) >= 5 else None,  # too few callers to be a rate
        "sorting": summ.get("sorting"),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-shopify", action="store_true", help="use only the stored order counts")
    args = ap.parse_args()
    folders = sorted(p for p in (HERE / "out").glob("20*-*-*") if (p / "summary.json").exists())
    counts = order_counts([p.name for p in folders], not args.no_shopify)
    out = []
    for f in folders:
        if not counts.get(f.name):
            m.log(f"skip {f.name}: no order count")
            continue
        r = week_row(f, counts[f.name])
        if r:
            out.append(r)
    if not out:
        sys.exit("No weeks to show. Run cs_weekly_report.py --include-weekends first.")
    (HERE / "out" / "trend.json").write_text(json.dumps(out, indent=2))
    page = TEMPLATE.read_text().replace("/*DATA*/[]", json.dumps(out)).replace(
        "/*BUILT*/", dt.date.today().strftime("%b %-d, %Y"))
    PAGE.write_text(page)
    m.log(f"{len(out)} weeks -> {PAGE}")
    for r in out:
        print(r["week"], r["orders"], r["customers"], r["customers_per_100"], r["damaged_per_100"],
              r["email_median_hours"], r["email_within_1_day_pct"], r["chat_unseen"], r["callers_again_pct"])


if __name__ == "__main__":
    main()
