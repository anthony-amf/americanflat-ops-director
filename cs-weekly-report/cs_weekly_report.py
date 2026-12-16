#!/usr/bin/env python3
"""Weekly customer-service report (the Friday report for Giorgio).

For one Monday-Sunday week it:
  1. pulls every Zendesk ticket created that week, with its full comment thread;
  2. finds the product behind each ticket: a SKU written in the ticket, else the
     Shopify order number looked up through the Admin GraphQL API;
  3. has Claude sort each ticket into one of 11 fixed contact reasons plus a damage
     type, mood and customer quote, and flag spam and social posts (Zendesk tags
     are NOT used for any of this);
  4. writes out/<week>/report.md, tickets.csv and summary.json, and appends the
     ticket rows to BigQuery when BQ_TABLE is set.

Claude results, Shopify lookups and Zendesk comment threads are cached in cache/,
so a re-run of the same week costs nothing for tickets that haven't changed.

Usage:
  python cs_weekly_report.py                         # last full Mon-Sun week
  python cs_weekly_report.py --week-start 2026-11-23
  python cs_weekly_report.py --week-start 2026-11-23 --limit 10
  python cs_weekly_report.py --week-start 2026-11-23 --no-llm   # keyword sorting only

See README.md for setup.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
OUT = HERE / "out"

MODEL = "claude-opus-5-5"
PROMPT_VERSION = "v3"  # bump to force re-sorting every cached ticket
MAX_TICKET_CHARS = 30_000  # longer threads keep the first and last parts; flagged in the CSV

# ---------------------------------------------------------------------------
# Fixed categories. Change these here; the prompt, schema and report follow.
# ---------------------------------------------------------------------------
CONTACT_REASONS = [
    "Where is my order / tracking",
    "Damaged item",
    "Missing item or part",
    "Wrong item received",
    "Return or exchange",
    "Refund status",
    "Cancel or change order",
    "Product question",
    "Discount, price or payment",
    "Wholesale, partnership or vendor pitch",
    "Other",
]
DAMAGE_TYPES = [
    "none",
    "broken glass or acrylic",
    "cracked or broken frame",
    "scratched, chipped or dented frame",
    "damaged print or mat",
    "manufacturing defect",
    "packaging damage only",
    "other damage",
]
MOODS = ["satisfied", "neutral", "frustrated", "angry"]
WORDS = "customer's words"  # product_source label

CHANNELS = ["email", "contact form", "chat", "phone", "social", "other"]

# Order numbers. Shopify orders are #3xxxx today; accept 4-6 digits after "#" or
# "order". Amazon order ids are 3-7-7 digits.
SHOPIFY_ORDER_RE = re.compile(
    r"(?:#|\border\s*(?:number|no\.?|num(?:ber)?|id)?\s*[:#]?\s*#?)\s*(\d{4,6})\b", re.I
)
NOT_ORDER_BEFORE = re.compile(
    r"(?:ticket|merged into|content from|request|case|\bst\.?|street|ave\.?|suite|ste\.?|unit|apt\.?)\s*#?$", re.I
)
AMAZON_ORDER_RE = re.compile(r"\b\d{3}-\d{7}-\d{7}\b")
# Americanflat SKUs look like WMW1624NAOAK1218, LX2434BLK2030, PRO_MW1114NAOAK,
# A250P074SHOW7174: upper-case letters and digits (optionally a PREFIX_), with
# a size or code number inside.
SKU_RE = re.compile(r"\b(?:[A-Z]{2,4}_)?[A-Z]{1,5}\d{3,4}[A-Z]{2,8}[A-Z0-9]{0,8}\b")
SKU_STOPWORDS = re.compile(r"^(1Z|USPS|UPS|FEDEX|TBA|AC[0-9a-f])", re.I)

BOILERPLATE = [
    re.compile(r"If you redact any data from this comment.*", re.I),
    re.compile(r"We couldn't deliver this message to .*", re.I),
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def env(*names: str, default: str | None = None) -> str | None:
    """First non-empty environment variable among `names` (lets .env aliases work)."""
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return default


def load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines). Never overrides variables already set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


# ---------------------------------------------------------------------------
# Zendesk
# ---------------------------------------------------------------------------
class Zendesk:
    def __init__(self, subdomain: str, email: str, token: str):
        self.base = f"https://{subdomain}.zendesk.com/api/v2"
        self.s = requests.Session()
        self.s.auth = (f"{email}/token", token)

    def get(self, url: str, params: dict | None = None) -> dict:
        for attempt in range(8):
            r = self.s.get(url, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                wait = int(r.headers.get("Retry-After", 2 ** attempt))
                log(f"  Zendesk {r.status_code}, waiting {wait}s")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return {}

    def tickets_created(self, start: dt.date, end: dt.date) -> list[dict]:
        """Tickets created on start..end-1. Zendesk search caps a query at 1,000 results."""
        q = f"type:ticket created>={start.isoformat()} created<{end.isoformat()}"
        url, params, out = f"{self.base}/search.json", {
            "query": q, "per_page": 100, "sort_by": "created_at", "sort_order": "asc"
        }, []
        while url:
            d = self.get(url, params)
            out += d.get("results", [])
            url, params = d.get("next_page"), None
        if len(out) >= 1000:
            log("WARNING: Zendesk search returned 1,000 tickets, its cap; some may be missing.")
        return out

    def agent_ids(self) -> set[int]:
        """Everyone who can answer tickets (agents and admins)."""
        ids = set()
        for role in ("agent", "admin"):
            url, params = f"{self.base}/users.json", {"role": role, "per_page": 100}
            while url:
                d = self.get(url, params)
                ids |= {u["id"] for u in d.get("users", [])}
                url, params = d.get("next_page"), None
        return ids

    def emails(self, user_ids: list[int]) -> dict[int, str]:
        """Requester id -> email on file ("" if none, e.g. an anonymous chat visitor)."""
        out = {}
        for i in range(0, len(user_ids), 100):
            d = self.get(f"{self.base}/users/show_many.json",
                         {"ids": ",".join(map(str, user_ids[i:i + 100]))})
            out |= {u["id"]: u.get("email") or "" for u in d.get("users", [])}
        return out

    def comments(self, ticket: dict) -> list[dict]:
        """Full comment thread, cached by ticket id + updated_at."""
        tid = ticket["id"]
        key = hashlib.sha1(f"{tid}|{ticket.get('updated_at')}".encode()).hexdigest()[:12]
        f = CACHE / "zendesk" / f"{tid}_{key}.json"
        if f.exists():
            return json.loads(f.read_text())
        url, out = f"{self.base}/tickets/{tid}/comments.json", []
        while url:
            d = self.get(url)
            out += d.get("comments", [])
            url = d.get("next_page")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out))
        time.sleep(0.1)  # stay well under the comments endpoint's rate limit
        return out


def clean_text(s: str) -> str:
    s = html.unescape(s or "")
    s = s.replace(" ", " ").replace("\xa0", " ")
    for rx in BOILERPLATE:
        s = rx.sub("", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def thread_text(ticket: dict, comments: list[dict]) -> str:
    """Subject plus every comment, each labelled Customer or Agent/Bot."""
    parts = [f"Subject: {clean_text(ticket.get('subject') or '')}"]
    req = ticket.get("requester_id")
    for c in comments:
        body = clean_text(c.get("plain_body") or c.get("body") or "")
        if not body:
            continue
        who = "Customer" if c.get("author_id") == req else "Agent/Bot"
        vis = "" if c.get("public", True) else " (internal note)"
        parts.append(f"[{who}{vis}]\n{body}")
    return "\n\n".join(parts)


def channel_of(t: dict) -> str:
    via = (t.get("via") or {}).get("channel") or ""
    subj = t.get("subject") or ""
    if via == "voice" or re.search(r"\bMissed call\b|\bQuo CX line\b|\bcall from\b", subj, re.I):
        return "phone"
    if via in ("native_messaging", "chat", "chat_transcript", "messaging"):
        return "chat"
    if via in ("facebook", "instagram_dm", "twitter", "whatsapp") or via.startswith("sunshine_conversations"):
        return "social"
    if "Contact Us Request" in subj:
        return "contact form"
    if via in ("email", "web", "api", "mail"):
        return "email"
    return "other"


def phone_kind(t: dict, text: str) -> str:
    """For phone tickets: 'missed (no voicemail)', 'voicemail' or 'call'."""
    if re.search(r"No voicemail left", text, re.I):
        return "missed (no voicemail)"
    src = ((t.get("via") or {}).get("source") or {}).get("rel")
    if src == "voicemail" or re.search(r"Call transcript|voicemail", text, re.I):
        return "voicemail"
    return "call"


# ---------------------------------------------------------------------------
# Order numbers / SKUs
# ---------------------------------------------------------------------------
def find_shopify_orders(text: str) -> list[str]:
    seen = []
    for m in SHOPIFY_ORDER_RE.finditer(text):
        n = m.group(1)
        # "#47992" after "ticket"/"merged into" is a Zendesk ticket; "St #60330" is our
        # own street address in email footers.
        if NOT_ORDER_BEFORE.search(text[max(0, m.start() - 30):m.start() + 1]):
            continue
        # Shopify order numbers are 5 digits today (#3xxxx); this keeps zip codes,
        # years and phone fragments out. Widen when numbering passes 99999.
        if 10000 <= int(n) <= 99999 and not re.fullmatch(r"20[2-3]\d", n) and n not in seen:
            seen.append(n)
    return seen


def find_amazon_orders(text: str) -> list[str]:
    return list(dict.fromkeys(AMAZON_ORDER_RE.findall(text)))


def find_skus(text: str) -> list[str]:
    out = []
    for m in SKU_RE.findall(text):
        if SKU_STOPWORDS.match(m) or not re.search(r"\d", m) or len(m) < 8:
            continue
        if m not in out:
            out.append(m)
    return out


# ---------------------------------------------------------------------------
# Shopify
# ---------------------------------------------------------------------------
ORDERS_QUERY = """
query($q: String!) {
  orders(first: 50, query: $q) {
    nodes {
      name
      createdAt
      lineItems(first: 50) {
        nodes { title variantTitle sku quantity product { productType } }
      }
    }
  }
}"""

VARIANTS_QUERY = """
query($q: String!) {
  productVariants(first: 50, query: $q) {
    nodes { sku title product { title productType } }
  }
}"""


def shopify_client_token(store: str, client_id: str, client_secret: str) -> str:
    """Exchange a Dev Dashboard app's client ID + secret for an Admin API token.

    Apps made in the Dev Dashboard (the only kind Shopify lets you create now) don't
    show a permanent token; this "client credentials" exchange returns one that lasts
    24 hours, which covers a whole run.
    """
    store = store.removeprefix("https://").rstrip("/")
    r = requests.post(
        f"https://{store}/admin/oauth/access_token",
        data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret},
        timeout=60,
    )
    if r.status_code != 200:
        sys.exit(f"Shopify token request failed ({r.status_code}): {r.text[:300]}")
    d = r.json()
    scopes = set((d.get("scope") or "").split(","))
    missing = {"read_orders", "read_products"} - scopes
    if missing:
        log(f"WARNING: the Shopify app is missing {', '.join(sorted(missing))}; lookups may fail.")
    return d["access_token"]


class Shopify:
    def __init__(self, store: str, token: str, version: str):
        store = store.removeprefix("https://").rstrip("/")
        self.url = f"https://{store}/admin/api/{version}/graphql.json"
        self.s = requests.Session()
        self.s.headers.update({"X-Shopify-Access-Token": token, "Content-Type": "application/json"})
        self.lock = threading.Lock()

    def gql(self, query: str, variables: dict) -> dict:
        for attempt in range(6):
            r = self.s.post(self.url, json={"query": query, "variables": variables}, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            d = r.json()
            errs = d.get("errors")
            if errs and any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errs):
                time.sleep(2 ** attempt)
                continue
            if errs:
                raise RuntimeError(f"Shopify GraphQL error: {errs}")
            return d["data"]
        raise RuntimeError("Shopify: gave up after retries")

    def orders(self, numbers: list[str]) -> dict[str, dict | None]:
        """{'31708': {...order...} or None if not found}. Cached per order number."""
        out, todo = {}, []
        for n in numbers:
            f = CACHE / "shopify" / f"order_{n}.json"
            if f.exists():
                out[n] = json.loads(f.read_text())
            else:
                todo.append(n)
        for i in range(0, len(todo), 25):
            batch = todo[i:i + 25]
            q = " OR ".join(f"name:#{n}" for n in batch)
            data = self.gql(ORDERS_QUERY, {"q": q})
            found = {o["name"].lstrip("#"): o for o in data["orders"]["nodes"]}
            for n in batch:
                o = found.get(n)
                rec = None
                if o:
                    rec = {
                        "name": o["name"],
                        "created_at": o["createdAt"],
                        "items": [
                            {
                                "title": li["title"],
                                "variant": li.get("variantTitle") or "",
                                "sku": li.get("sku") or "",
                                "qty": li.get("quantity"),
                                "type": (li.get("product") or {}).get("productType") or "",
                            }
                            for li in o["lineItems"]["nodes"]
                        ],
                    }
                out[n] = rec
                f = CACHE / "shopify" / f"order_{n}.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                # Cache "not found" too, so a typo isn't re-queried every week.
                f.write_text(json.dumps(rec))
        return out

    def skus(self, skus: list[str]) -> dict[str, dict | None]:
        out, todo = {}, []
        for s in skus:
            f = CACHE / "shopify" / f"sku_{s}.json"
            if f.exists():
                out[s] = json.loads(f.read_text())
            else:
                todo.append(s)
        for i in range(0, len(todo), 25):
            batch = todo[i:i + 25]
            data = self.gql(VARIANTS_QUERY, {"q": " OR ".join(f"sku:{s}" for s in batch)})
            found = {v["sku"]: v for v in data["productVariants"]["nodes"] if v.get("sku")}
            for s in batch:
                v = found.get(s)
                rec = {"sku": s, "title": v["product"]["title"], "variant": v["title"],
                       "type": v["product"].get("productType") or ""} if v else None
                out[s] = rec
                f = CACHE / "shopify" / f"sku_{s}.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(rec))
        return out


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = f"""You sort customer-service tickets for Americanflat, a US company that \
sells picture frames, poster frames, shadow boxes, wall art, mirrors and shower curtains \
through its own Shopify store, Amazon and other marketplaces.

You get one Zendesk ticket: the subject and the whole thread. Lines marked [Customer] are \
the customer; [Agent/Bot] lines are Americanflat staff or the AI chat bot. Judge the ticket \
by what the customer needs, not by what the bot or agent said.

Return:
- contact_reason: the single best fit from the fixed list. The main reason the customer \
wrote in. If several apply, pick the one that drove the contact (a damaged frame the \
customer now wants refunded is "Damaged item"). A defect that was not caused by shipping \
also counts as "Damaged item". Back-in-stock, sizing, materials and "will this fit" \
questions are "Product question". Influencer, UGC, SEO, wholesale and job-seeker messages \
are "Wholesale, partnership or vendor pitch".
- damage_type: "none" unless the product arrived physically damaged or has a defect. Missing pieces, hardware, stands or parts are NOT damage: use "none" and the "Missing item or part" reason. Damage the customer caused themselves, and lost or returned-to-sender packages, are also "none".
- mood: the customer's tone at their last message. "satisfied" only for clear thanks or \
praise; "angry" for hostility, threats to dispute or review, or repeated unanswered contact.
- customer_quote: one short verbatim sentence from a [Customer] line that best shows the \
issue or feeling (under 200 characters, no email addresses, phone numbers or street \
addresses). Empty if the customer wrote nothing useful.
- product: the product the ticket is about, in plain words (e.g. "Hudson Picture Frame \
16x24 Natural Oak"). If ORDER ITEMS are listed, use the item the customer is talking about, \
or join them with "; " if it is about the whole order. Otherwise use what the customer wrote. \
Empty if unknown.
- product_sku: the SKU of that product if it appears in ORDER ITEMS or the ticket; else empty.
- is_spam: true for junk, scams, phishing, SEO/marketing cold pitches with no customer need, \
and automated notifications that need no reply.
- is_social_post: true when this is a public comment on one of our social media posts or \
ads (praise, emoji, tagging a friend) rather than a support request.
- chasing: true when the customer says they already reached out (call, voicemail, chat, \
email or form) and got no answer, couldn't get through, or are still waiting to hear back. \
False for a first contact, even an impatient one.
- summary: one plain sentence saying what the customer wants.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "contact_reason": {"type": "string", "enum": CONTACT_REASONS},
        "damage_type": {"type": "string", "enum": DAMAGE_TYPES},
        "mood": {"type": "string", "enum": MOODS},
        "customer_quote": {"type": "string"},
        "product": {"type": "string"},
        "product_sku": {"type": "string"},
        "is_spam": {"type": "boolean"},
        "is_social_post": {"type": "boolean"},
        "chasing": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": ["contact_reason", "damage_type", "mood", "customer_quote", "product",
                 "product_sku", "is_spam", "is_social_post", "chasing", "summary"],
    "additionalProperties": False,
}


def clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_TICKET_CHARS:
        return text, False
    half = MAX_TICKET_CHARS // 2
    return text[:half] + "\n\n[... middle of a very long thread left out ...]\n\n" + text[-half:], True


class Classifier:
    def __init__(self):
        import anthropic  # imported here so --no-llm works without the package

        self.anthropic = anthropic
        # Cloud sessions withhold a variable named ANTHROPIC_API_KEY (they use their own
        # Claude connection), so the report's key can also be saved as
        # CS_REPORT_ANTHROPIC_KEY. With neither set, the SDK falls back to an
        # `ant auth login` profile.
        key = env("CS_REPORT_ANTHROPIC_KEY", "ANTHROPIC_API_KEY")
        if key and not key.startswith("sk-ant-"):
            sys.exit("The Claude API key doesn't look like a key (real keys start with 'sk-ant-'). "
                     "Check the value saved as CS_REPORT_ANTHROPIC_KEY; it may still be placeholder text.")
        self.client = anthropic.Anthropic(api_key=key, max_retries=6) if key else anthropic.Anthropic(max_retries=6)

    def classify(self, text: str, items: list[dict]) -> dict:
        user = text
        if items:
            lines = "\n".join(
                f"- {i['title']} | {i['variant']} | SKU {i['sku'] or 'n/a'} | qty {i['qty']}" for i in items
            )
            user = f"ORDER ITEMS (from Shopify):\n{lines}\n\nTICKET:\n{text}"
        key = hashlib.sha256(f"{MODEL}|{PROMPT_VERSION}|{json.dumps(SCHEMA)}|{SYSTEM_PROMPT}|{user}".encode()).hexdigest()[:24]
        f = CACHE / "llm" / f"{key}.json"
        if f.exists():
            return json.loads(f.read_text())

        resp = self.client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if a safety classifier declines, the API retries on another model
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": user}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude declined this ticket")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError("Claude's answer was cut off (max_tokens)")
        raw = next(b.text for b in resp.content if b.type == "text")
        out = json.loads(raw)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out))
        return out


KEYWORDS = [  # --no-llm fallback only; first match wins
    ("Damaged item", r"damag|broken|broke|crack|shatter|scratch|dent|chip|defect"),
    ("Missing item or part", r"missing|didn.?t (?:get|receive)|never (?:got|received)|only (?:got|received)"),
    ("Wrong item received", r"wrong (?:item|size|color|frame|product)|not what i ordered"),
    ("Cancel or change order", r"cancel|change (?:my|the) (?:order|address)|shipping change"),
    ("Refund status", r"refund"),
    ("Return or exchange", r"return|exchange|send (?:it )?back"),
    ("Where is my order / tracking", r"where is my order|tracking|shipped|delivery|deliver|not arrived|status"),
    ("Discount, price or payment", r"discount|promo|code|coupon|price|charge|payment|invoice|quote"),
    ("Wholesale, partnership or vendor pitch", r"wholesale|collab|ugc|influencer|partnership|seo|application|resume"),
    ("Product question", r"size|fit|glass|acrylic|mat\b|stock|dimension|material|hang"),
]


CHASING_RE = (r"no (?:response|reply|answer)|haven.?t heard|not heard back|still waiting|tried (?:calling|to call|to reach)"
              r"|left (?:a )?(?:message|voicemail)|(?:second|third|several|multiple) (?:time|email|message)|following up|unreachable")


def keyword_classify(text: str) -> dict:
    low = text.lower()
    reason = next((r for r, rx in KEYWORDS if re.search(rx, low)), "Other")
    dmg = "none"
    if reason == "Damaged item":
        dmg = ("broken glass or acrylic" if re.search(r"glass|acrylic|plexi", low) else
               "cracked or broken frame" if re.search(r"crack|broke|corner|snap", low) else "other damage")
    return {"contact_reason": reason, "damage_type": dmg, "mood": "neutral", "customer_quote": "",
            "product": "", "product_sku": "", "is_spam": False, "is_social_post": False,
            "chasing": bool(re.search(CHASING_RE, low)), "summary": ""}


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
def week_bounds(start: str | None, weekends: bool = False) -> tuple[dt.date, dt.date]:
    """Monday through Friday by default (the CS team is closed on weekends);
    Monday through Sunday with weekends=True. The end date is exclusive."""
    if start:
        d = dt.date.fromisoformat(start)
    else:
        today = dt.date.today()
        d = today - dt.timedelta(days=today.weekday() + 7)  # last week's Monday
    if d.weekday() != 0:
        sys.exit(f"--week-start must be a Monday; {d} is a {d.strftime('%A')}")
    return d, d + dt.timedelta(days=7 if weekends else 5)


def build(args) -> None:
    load_dotenv(HERE / ".env")
    load_dotenv(HERE.parent / ".env")

    zd_email = env("ZENDESK_EMAIL")
    zd_token = env("ZENDESK_API_TOKEN", "ZENDESK_API")
    if not (zd_email and zd_token):
        sys.exit("Set ZENDESK_EMAIL and ZENDESK_API_TOKEN (or ZENDESK_API).")
    zd = Zendesk(env("ZENDESK_SUBDOMAIN", default="americanflat"), zd_email, zd_token)

    shop = None
    if not args.no_shopify:
        store, stoken = env("SHOPIFY_STORE"), env("SHOPIFY_ADMIN_TOKEN")
        cid, csecret = env("SHOPIFY_CLIENT_ID"), env("SHOPIFY_CLIENT_SECRET")
        if store and not stoken and cid and csecret:
            stoken = shopify_client_token(store, cid, csecret)
        if store and stoken:
            shop = Shopify(store, stoken, env("SHOPIFY_API_VERSION", default="2026-10"))
        else:
            log("WARNING: set SHOPIFY_STORE plus SHOPIFY_CLIENT_ID/SHOPIFY_CLIENT_SECRET "
                "(or SHOPIFY_ADMIN_TOKEN); skipping Shopify lookups.")

    clf = None if args.no_llm else Classifier()

    start, end = week_bounds(args.week_start, args.include_weekends)
    week = start.isoformat()
    log(f"Week {start} to {end - dt.timedelta(days=1)}")

    tickets = zd.tickets_created(start, end)
    total_in_week = len(tickets)
    log(f"Zendesk: {total_in_week} tickets")
    if args.limit:
        tickets = tickets[: args.limit]

    agents = zd.agent_ids()
    emails = zd.emails(sorted({t["requester_id"] for t in tickets if t.get("requester_id")}))

    rows = []
    for i, t in enumerate(tickets, 1):
        if i % 25 == 0:
            log(f"  threads {i}/{len(tickets)}")
        comments = zd.comments(t)
        text = thread_text(t, comments)
        ch = channel_of(t)
        rows.append({
            "ticket": t, "text": text, "channel": ch,
            "phone_kind": phone_kind(t, text) if ch == "phone" else "",
            "shopify_orders": find_shopify_orders(text),
            "amazon_orders": find_amazon_orders(text),
            "skus": find_skus(text),
            "merged_into": merged_into(text),
            "has_email": bool(emails.get(t.get("requester_id"))),
            "caller": caller_number(text) if ch == "phone" else "",
            **reply_timing(t, comments, agents),
        })

    # Shopify lookups
    orders, skumap = {}, {}
    if shop:
        all_orders = sorted({n for r in rows for n in r["shopify_orders"]})
        all_skus = sorted({s for r in rows for s in r["skus"]})
        log(f"Shopify: {len(all_orders)} order numbers, {len(all_skus)} SKUs")
        orders = shop.orders(all_orders)
        skumap = shop.skus(all_skus)

    for r in rows:
        valid_skus = [s for s in r["skus"] if skumap.get(s)] if shop else r["skus"]
        r["skus"] = valid_skus
        r["order_items"] = [it for n in r["shopify_orders"] if orders.get(n) for it in orders[n]["items"]]
        r["orders_found"] = [n for n in r["shopify_orders"] if orders.get(n)]

    # Claude
    def work(r):
        why = set_aside(r)
        if why:
            return {**keyword_classify(""), "contact_reason": "", "summary": why}
        body, clipped = clip(r["text"])
        r["clipped"] = clipped
        items = r["order_items"] or [
            {"title": skumap[s]["title"], "variant": skumap[s]["variant"], "sku": s, "qty": ""}
            for s in r["skus"] if skumap.get(s)
        ]
        if clf is None:
            return keyword_classify(body)
        return clf.classify(body, items)

    errors = 0
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(work, r): r for r in rows}
        for n, fut in enumerate(cf.as_completed(futs), 1):
            r = futs[fut]
            try:
                r["llm"] = fut.result()
            except Exception as e:  # keep going; the ticket is counted as unsorted
                errors += 1
                log(f"  ticket {r['ticket']['id']}: {type(e).__name__}: {e}")
                r["llm"] = None
            if n % 25 == 0:
                log(f"  sorted {n}/{len(rows)}")

    for r in rows:
        r["product"], r["product_sku"], r["product_source"] = resolve_product(r, skumap)

    summary = summarize(rows, week, start, end, total_in_week, args, bool(shop), clf is not None, errors)
    outdir = OUT / week
    outdir.mkdir(parents=True, exist_ok=True)
    write_csv(rows, outdir / "tickets.csv")
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2))
    prev = load_prev(start)
    (outdir / "report.md").write_text(render(summary, prev, rows))
    log(f"Wrote {outdir}/report.md, tickets.csv, summary.json")

    if env("BQ_TABLE"):
        write_bq(rows, week, env("BQ_TABLE"))


HUMAN_IN_TRANSCRIPT = re.compile(r"\) Americanflat\s*:")  # a person; the bot is "Americanflat — AI Support:"


# Customer-service hours: weekdays 9am-4pm Eastern, closed on these holidays.
# Reply times are counted in these hours only. Add next year's holidays here.
CS_TZ = "America/New_York"
CS_OPEN, CS_CLOSE = 9, 16  # 9am to 4pm
CS_DAY_HOURS = CS_CLOSE - CS_OPEN  # one business day = 7 business hours
CS_HOLIDAYS = {dt.date.fromisoformat(d) for d in (
    "2026-01-01", "2026-05-25", "2026-07-03", "2026-09-07", "2026-11-26", "2026-11-27",
    "2026-12-25", "2027-01-01", "2027-05-31", "2027-07-05", "2027-09-06", "2027-11-25",
    "2027-11-26", "2027-12-24", "2027-12-31",
)}


def business_hours(start: dt.datetime, end: dt.datetime) -> float:
    """Hours between two moments that fall inside customer-service hours."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(CS_TZ)
    start, end = start.astimezone(tz), end.astimezone(tz)
    if end <= start:
        return 0.0
    total, day = 0.0, start.date()
    while day <= end.date():
        if day.weekday() < 5 and day not in CS_HOLIDAYS:
            open_ = dt.datetime.combine(day, dt.time(CS_OPEN), tz)
            close = dt.datetime.combine(day, dt.time(CS_CLOSE), tz)
            lo, hi = max(start, open_), min(end, close)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += dt.timedelta(days=1)
    return total


def _ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def reply_timing(t: dict, comments: list[dict], agents: set[int]) -> dict:
    """Hours from ticket creation to the first public reply written by a person (not the
    AI bot, not an automatic email). Chat replies arrive inside transcripts posted by
    the system, so those are read for an "Americanflat:" line from a person."""
    first = None
    for c in comments:
        if not c.get("public", True):
            continue
        by_agent = c.get("author_id") in agents
        in_chat = (c.get("via") or {}).get("channel") == "chat_transcript" and \
            HUMAN_IN_TRANSCRIPT.search(html.unescape(c.get("body") or "").replace("\xa0", " "))
        if by_agent or in_chat:
            first = _ts(c["created_at"])
            break
    if first is None:
        return {"first_reply_hours": None, "first_reply_clock_hours": None}
    opened = _ts(t["created_at"])
    return {"first_reply_hours": round(business_hours(opened, first), 1),
            "first_reply_clock_hours": round((first - opened).total_seconds() / 3600, 1)}


def caller_number(text: str) -> str:
    """Last 10 digits of the caller's number on a phone ticket ("" if none)."""
    m = re.search(r"(?:Caller|Call from)\s*:\s*([+\d() .-]{10,})", text)
    digits = re.sub(r"\D", "", m.group(1)) if m else ""
    return digits[-10:] if len(digits) >= 10 else ""


def merged_into(text: str) -> str:
    """Zendesk writes "Merged into #47991" on a ticket it folds into another one.
    Its content lives on in that ticket, so counting both would double-count."""
    m = re.search(r"\bMerged into #(\d+)", text)
    return m.group(1) if m else ""


# Shopify's own "Order #35239 cancelled – Name" alert lands in Zendesk as a ticket.
# It is a notification to us, not a customer writing in (40 of them in Dec 7-13).
SHOPIFY_CANCEL_NOTICE = re.compile(r"^Order #\d+ cancelled\s*[–-]")


def set_aside(r: dict) -> str:
    """Why a ticket isn't sent to Claude or counted by reason ("" if it is)."""
    if r.get("merged_into"):
        return f"Merged into #{r['merged_into']}"
    if r["phone_kind"] == "missed (no voicemail)":
        return "Missed call, no voicemail"
    if SHOPIFY_CANCEL_NOTICE.match(r["ticket"].get("subject") or ""):
        return "Shopify cancel notice (automatic, not a customer)"
    return ""


EXACT_SOURCES = ("Shopify order", "SKU in ticket")  # product names that are exact catalog names


def resolve_product(r: dict, skumap: dict) -> tuple[str, str, str]:
    llm = r.get("llm") or {}
    if r["skus"]:
        s = r["skus"][0]
        info = skumap.get(s)
        name = f"{info['title']} {info['variant']}".strip() if info else (llm.get("product") or "")
        return name, s, "SKU in ticket"
    if r["order_items"]:
        if llm.get("product"):
            return llm["product"], llm.get("product_sku") or "", "Shopify order"
        its = r["order_items"]
        return "; ".join(f"{i['title']} {i['variant']}".strip() for i in its), (its[0]["sku"] if len(its) == 1 else ""), "Shopify order"
    if llm.get("product"):
        return llm["product"], llm.get("product_sku") or "", WORDS
    return "", "", ""


# ---------------------------------------------------------------------------
# Summary / outputs
# ---------------------------------------------------------------------------
def summarize(rows, week, start, end, total_in_week, args, shop_on, llm_on, errors) -> dict:
    n = len(rows)
    ch = Counter(r["channel"] for r in rows)
    phone = Counter(r["phone_kind"] for r in rows if r["channel"] == "phone")
    llm_rows = [r for r in rows if r.get("llm") and not set_aside(r)]
    merged = [r for r in rows if r.get("merged_into")]
    spam = [r for r in llm_rows if r["llm"]["is_spam"]]
    social = [r for r in llm_rows if r["llm"]["is_social_post"] and not r["llm"]["is_spam"]]
    real = [r for r in llm_rows if not r["llm"]["is_spam"] and not r["llm"]["is_social_post"]]
    reasons = Counter(r["llm"]["contact_reason"] for r in real)
    # Damage = tickets whose main reason is "Damaged item"; the type breaks those down.
    damage_rows = [r for r in real if r["llm"]["contact_reason"] == "Damaged item"]
    damage = Counter(r["llm"]["damage_type"] if r["llm"]["damage_type"] != "none" else "other damage"
                     for r in damage_rows)
    mood = Counter(r["llm"]["mood"] for r in real)
    with_order = [r for r in rows if r["shopify_orders"]]
    prod_src = Counter(r["product_source"] for r in real if r["product_source"])
    # Product lists use only exact names from Shopify (an order line or a SKU); what
    # customers write ("picture frame") is too vague to rank.
    def exact(r):
        return r["product"] and "; " not in r["product"] and r["product_source"] in EXACT_SOURCES
    damaged_products = Counter(r["product"] for r in damage_rows if exact(r))
    products = Counter(r["product"] for r in real if exact(r))
    return {
        "week_start": week,
        "week_end": (end - dt.timedelta(days=1)).isoformat(),
        "weekdays_only": (end - start).days == 5,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sorting": "claude" if llm_on else "keywords",
        "model": MODEL if llm_on else None,
        "tickets_in_week": total_in_week,
        "tickets_processed": n,
        "limited": bool(args.limit),
        "channels": {c: ch.get(c, 0) for c in CHANNELS},
        "phone": dict(phone),
        "spam": len(spam),
        "social_posts": len(social),
        "customer_contacts_sorted": len(real),
        "unsorted_errors": errors,
        "reasons": {k: reasons.get(k, 0) for k in CONTACT_REASONS},
        "damage_tickets": len(damage_rows),
        "merged": len(merged),
        "damage_types": {k: damage.get(k, 0) for k in DAMAGE_TYPES if k != "none"},
        "mood": {k: mood.get(k, 0) for k in MOODS},
        "orders": {
            "tickets_with_shopify_order": len(with_order),
            "shopify_orders_cited": len({o for r in rows for o in r["shopify_orders"]}),
            "shopify_orders_found": len({o for r in rows for o in r["orders_found"]}) if shop_on else None,
            "tickets_with_amazon_order": sum(1 for r in rows if r["amazon_orders"]),
            "tickets_with_sku": sum(1 for r in rows if r["skus"]),
        },
        "shopify_lookups": shop_on,
        "product_sources": dict(prod_src),
        "products_identified": sum(prod_src.values()),
        "top_products": products.most_common(10),
        "top_damaged_products": damaged_products.most_common(10),
        "reach": reachability(rows, real),
    }


def _median(xs):
    xs = sorted(xs)
    return round(xs[len(xs) // 2], 1) if xs else None


def reachability(rows, real) -> dict:
    """Can customers reach us? Reply times by channel, chats we can't answer once the
    customer leaves, repeat callers, and customers chasing an earlier contact."""
    def not_junk(r):
        l = r.get("llm") or {}
        return not set_aside(r) and not l.get("is_spam") and not l.get("is_social_post")

    written = [r for r in rows if r["channel"] in ("email", "contact form") and not_junk(r)]
    w_hours = [r["first_reply_hours"] for r in written if r["first_reply_hours"] is not None]
    chats = [r for r in rows if r["channel"] == "chat" and not_junk(r)]
    c_hours = [r["first_reply_hours"] for r in chats if r["first_reply_hours"] is not None]
    # One missed call can open two tickets seconds apart (Zendesk's own and Quo's), so
    # tickets from the same number within 10 minutes count as one call.
    calls, last = Counter(), {}
    for r in sorted((r for r in rows if r["channel"] == "phone" and r["caller"]
                     and r["phone_kind"] in ("missed (no voicemail)", "voicemail")),
                    key=lambda r: r["ticket"]["created_at"]):
        t = _ts(r["ticket"]["created_at"])
        if r["caller"] not in last or (t - last[r["caller"]]).total_seconds() > 600:
            calls[r["caller"]] += 1
        last[r["caller"]] = t
    return {
        "written": len(written),
        "written_replied": len(w_hours),
        "written_median_hours": _median(w_hours),
        "written_within_1_day": sum(h <= CS_DAY_HOURS for h in w_hours),
        "written_within_2_days": sum(h <= 2 * CS_DAY_HOURS for h in w_hours),
        "chats": len(chats),
        "chats_no_email": sum(not r["has_email"] for r in chats),
        "chats_person_replied": len(c_hours),
        "chats_median_hours": _median(c_hours),
        "chats_within_1h": sum(h <= 1 for h in c_hours),
        # replied by a person more than an hour in, to someone we have no email for:
        # the reply waits in a chat window they have most likely closed
        "chats_reply_likely_unseen": sum(1 for r in chats if not r["has_email"]
                                         and r["first_reply_clock_hours"] is not None and r["first_reply_clock_hours"] > 1),
        "unanswered_calls": sum(calls.values()),
        "unanswered_callers": len(calls),
        "callers_2plus": sum(1 for v in calls.values() if v >= 2),
        "most_calls_one_caller": max(calls.values(), default=0),
        "chasing": sum(1 for r in real if r["llm"].get("chasing")),
    }


def write_csv(rows, path: Path) -> None:
    cols = ["ticket_id", "created_at", "channel", "phone_kind", "set_aside", "subject", "contact_reason",
            "damage_type", "mood", "is_spam", "is_social_post", "product", "product_sku",
            "product_source", "shopify_orders", "shopify_orders_found", "amazon_orders", "skus",
            "customer_quote", "summary", "first_reply_hours", "first_reply_clock_hours", "has_email", "chasing",
            "thread_clipped", "requester_id", "url"]
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            t, l = r["ticket"], r.get("llm") or {}
            w.writerow({
                "ticket_id": t["id"], "created_at": t.get("created_at"), "channel": r["channel"],
                "phone_kind": r["phone_kind"], "set_aside": set_aside(r), "subject": t.get("subject"),
                "contact_reason": l.get("contact_reason", "ERROR" if r.get("llm") is None else ""),
                "damage_type": l.get("damage_type", ""), "mood": l.get("mood", ""),
                "is_spam": l.get("is_spam", ""), "is_social_post": l.get("is_social_post", ""),
                "product": r["product"], "product_sku": r["product_sku"], "product_source": r["product_source"],
                "shopify_orders": " ".join(r["shopify_orders"]), "shopify_orders_found": " ".join(r["orders_found"]),
                "amazon_orders": " ".join(r["amazon_orders"]), "skus": " ".join(r["skus"]),
                "customer_quote": l.get("customer_quote", ""), "summary": l.get("summary", ""),
                "first_reply_hours": "" if r["first_reply_hours"] is None else r["first_reply_hours"],
                "first_reply_clock_hours": "" if r["first_reply_clock_hours"] is None else r["first_reply_clock_hours"],
                "has_email": r["has_email"], "chasing": l.get("chasing", ""),
                "thread_clipped": r.get("clipped", False),
                "requester_id": t.get("requester_id") or "",
                "url": f"https://{env('ZENDESK_SUBDOMAIN', default='americanflat')}.zendesk.com/agent/tickets/{t['id']}",
            })


def load_prev(start: dt.date) -> dict | None:
    f = OUT / (start - dt.timedelta(days=7)).isoformat() / "summary.json"
    if f.exists():
        d = json.loads(f.read_text())
        if not d.get("limited"):
            return d
    return None


def pct(a, b) -> str:
    return f"{100 * a / b:.0f}%" if b else "–"


def delta(cur, prev) -> str:
    if prev is None:
        return ""
    d = cur - prev
    return f"{'+' if d > 0 else ''}{d}" if d else "0"


def render(s: dict, prev: dict | None, rows: list[dict]) -> str:
    P = prev or {}
    wk = f"{dt.date.fromisoformat(s['week_start']):%b %-d} – {dt.date.fromisoformat(s['week_end']):%b %-d, %Y}"
    L = [f"# Customer service weekly report — {wk}", ""]
    if s.get("weekdays_only"):
        L += ["_Monday–Friday only; weekend tickets are left out because the team is closed._", ""]
    if s["limited"]:
        L += [f"> **Test run:** only {s['tickets_processed']} of {s['tickets_in_week']} tickets processed.", ""]
    if s["sorting"] != "claude":
        L += ["> Sorted by keyword rules (`--no-llm`), not Claude. Mood, quotes, spam and social flags are blank.", ""]

    real = s["customer_contacts_sorted"]
    ph = s["phone"]
    L += ["## At a glance", ""]
    L += [f"- **{s['tickets_in_week']} tickets** created" + (f" ({delta(s['tickets_in_week'], P.get('tickets_in_week'))} vs last week)" if prev else "")]
    L += [f"- **{real} customer contacts** sorted by reason, after setting aside {s['spam']} spam, "
          f"{s['social_posts']} social-post comments, {ph.get('missed (no voicemail)', 0)} missed calls with no voicemail "
          f"and {s.get('merged', 0)} tickets merged into another ticket"]
    L += [f"- **{s['damage_tickets']} damage tickets** ({pct(s['damage_tickets'], real)} of contacts)"]
    top = sorted(s["reasons"].items(), key=lambda kv: -kv[1])[:3]
    L += ["- Top reasons: " + ", ".join(f"{k} ({v})" for k, v in top if v), ""]

    L += ["## Channels", "", "| Channel | Tickets | vs last week |", "|---|---:|---:|"]
    for c in CHANNELS:
        v = s["channels"].get(c, 0)
        if v or (P.get("channels") or {}).get(c):
            L += [f"| {c} | {v} | {delta(v, (P.get('channels') or {}).get(c)) if prev else ''} |"]
    L += ["", f"Phone: {sum(ph.values())} tickets — {ph.get('voicemail', 0)} voicemails (transcripts read), "
               f"{ph.get('missed (no voicemail)', 0)} missed calls with no voicemail, {ph.get('call', 0)} other calls.", ""]

    R = s.get("reach") or {}
    if R:
        PR = P.get("reach") or {}
        def vs(k):
            return f" ({delta(R[k], PR[k])} vs last week)" if prev and PR.get(k) is not None else ""
        hrs = lambda h: "–" if h is None else (f"{h:.0f} business hours" if h >= 2 else f"{h * 60:.0f} business minutes")
        L += ["## Can customers reach us?", "",
              "First reply means the first answer written by a person, not the AI bot or an automatic email. "
              f"Times count business hours only: weekdays {CS_OPEN}am to {CS_CLOSE - 12}pm ET, not weekends or holidays. "
              f"One business day is {CS_DAY_HOURS} hours.", "",
              f"- **Email and contact form:** {R['written']} contacts. {R['written_replied']} have a reply so far; "
              f"median first reply {hrs(R['written_median_hours'])}, "
              f"{R['written_within_1_day']} answered within 1 business day ({pct(R['written_within_1_day'], R['written'])}) and "
              f"{R['written_within_2_days']} within 2 ({pct(R['written_within_2_days'], R['written'])})"
              f"{vs('written_within_1_day')}.",
              f"- **Chat:** {R['chats']} chats. A person replied on {R['chats_person_replied']} "
              f"(the rest got only the AI bot); median wait for that person {hrs(R['chats_median_hours'])}, "
              f"{R['chats_within_1h']} within a business hour.",
              f"- **Chat replies customers likely never saw:** {R['chats_reply_likely_unseen']}{vs('chats_reply_likely_unseen')}. "
              f"{R['chats_no_email']} of {R['chats']} chat customers left no email, so a reply that comes after they "
              "close the chat window can't reach them.",
              f"- **Phone:** {R['unanswered_calls']} calls went unanswered (missed or voicemail) from "
              f"{R['unanswered_callers']} people; {R['callers_2plus']} of them called two or more times"
              + (f" (one called {R['most_calls_one_caller']} times)" if R['most_calls_one_caller'] >= 3 else "")
              + f"{vs('callers_2plus')}.",
              ]
        if s["sorting"] == "claude":
            L += [f"- **Chasing us:** {R['chasing']} customers ({pct(R['chasing'], real)}) say they already tried to "
                  f"reach us and didn't hear back{vs('chasing')}."]
        L += ["", "Callbacks are made from Quo and aren't visible in Zendesk yet, so this doesn't show how fast "
                  "missed calls were returned.", ""]

    L += ["## Contact reasons", "", "| Reason | Tickets | Share | vs last week |", "|---|---:|---:|---:|"]
    for k, v in sorted(s["reasons"].items(), key=lambda kv: -kv[1]):
        L += [f"| {k} | {v} | {pct(v, real)} | {delta(v, (P.get('reasons') or {}).get(k)) if prev else ''} |"]
    L += [""]

    L += ["## Damage", "", f"{s['damage_tickets']} tickets were mainly about a product that arrived damaged or defective. "
          "Missing parts are counted under \"Missing item or part\" instead.", "",
          "| Damage type | Tickets | vs last week |", "|---|---:|---:|"]
    for k, v in sorted(s["damage_types"].items(), key=lambda kv: -kv[1]):
        if v:
            L += [f"| {k} | {v} | {delta(v, (P.get('damage_types') or {}).get(k)) if prev else ''} |"]
    if s["top_damaged_products"]:
        L += ["", "Products in damage tickets (exact names from Shopify orders or SKUs):", ""]
        L += [f"- {p} ({c})" for p, c in s["top_damaged_products"]]
    L += [""]

    if s["top_products"]:
        L += ["## Products contacted about most", "",
              "Exact names from Shopify orders or SKUs; tickets that only describe the product aren't ranked.", ""]
        L += [f"- {p} ({c})" for p, c in s["top_products"]]
        L += [""]

    if s["sorting"] == "claude":
        m = s["mood"]
        L += ["## Customer mood", "",
              f"Read from the customer's tone (Zendesk satisfaction surveys are not being sent).", "",
              f"- Satisfied: {m['satisfied']} · Neutral: {m['neutral']} · Frustrated: {m['frustrated']} · Angry: {m['angry']}",
              f"- Unhappy (frustrated + angry): {m['frustrated'] + m['angry']} of {real} ({pct(m['frustrated'] + m['angry'], real)})"
              + (f", {delta(m['frustrated'] + m['angry'], (P.get('mood') or {}).get('frustrated', 0) + (P.get('mood') or {}).get('angry', 0))} vs last week" if prev else ""),
              ""]
        quotes = [r for r in rows if r.get("llm") and r["llm"].get("customer_quote")
                  and not r["llm"]["is_spam"] and not r["llm"]["is_social_post"]]
        order = {"angry": 0, "frustrated": 1, "neutral": 2, "satisfied": 3}
        quotes.sort(key=lambda r: (order.get(r["llm"]["mood"], 9), r["llm"]["contact_reason"]))
        picked, seen = [], Counter()
        for r in quotes:  # at most two per reason, unhappy first
            if seen[r["llm"]["contact_reason"]] < 2:
                picked.append(r)
                seen[r["llm"]["contact_reason"]] += 1
            if len(picked) >= 8:
                break
        sat = [r for r in quotes if r["llm"]["mood"] == "satisfied"][:2]
        if picked or sat:
            L += ["## In customers' words", ""]
            for r in picked + [x for x in sat if x not in picked]:
                L += [f"- “{r['llm']['customer_quote']}” — {r['llm']['contact_reason']}, {r['llm']['mood']} "
                      f"([#{r['ticket']['id']}](https://americanflat.zendesk.com/agent/tickets/{r['ticket']['id']}))"]
            L += [""]

    o = s["orders"]
    src = s["product_sources"]
    L += ["## Data coverage", ""]
    found = (f"{o['shopify_orders_found']} of {o['shopify_orders_cited']} Shopify order numbers found in Shopify"
             if s["shopify_lookups"] else "Shopify lookups were OFF this run")
    L += [f"{s['tickets_processed']} tickets read with full threads; {real} sorted by "
          f"{'Claude' if s['sorting'] == 'claude' else 'keywords'}"
          + (f", {s['unsorted_errors']} failed to sort" if s["unsorted_errors"] else "") + ". "
          f"{o['tickets_with_shopify_order']} tickets cite a Shopify order ({found}), "
          f"{o['tickets_with_amazon_order']} an Amazon order, {o['tickets_with_sku']} a SKU. "
          f"Product identified for {s['products_identified']} of {real} contacts "
          f"(Shopify order {src.get('Shopify order', 0)}, SKU {src.get('SKU in ticket', 0)}, "
          f"customer's words {src.get(WORDS, 0)}).", ""]

    L += ["## Known gaps", "",
          "- Answered phone calls aren't included: only voicemail transcripts. Quo call transcripts from BigQuery are the next step.",
          "- For Amazon orders, the product comes from what the customer wrote; Amazon order lookups aren't connected.",
          "- Zendesk satisfaction surveys are \"unoffered\" on every ticket, so mood is Claude's reading of tone.",
          ""]
    return "\n".join(L)


def write_bq(rows, week: str, table: str) -> None:
    try:
        from google.cloud import bigquery
    except ImportError:
        log("BQ_TABLE is set but google-cloud-bigquery isn't installed; skipping BigQuery.")
        return
    client = bigquery.Client()
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    data = []
    for r in rows:
        t, l = r["ticket"], r.get("llm") or {}
        data.append({
            "week_start": week, "ticket_id": t["id"], "created_at": t.get("created_at"),
            "channel": r["channel"], "phone_kind": r["phone_kind"] or None,
            "contact_reason": l.get("contact_reason") or None, "damage_type": l.get("damage_type"),
            "mood": l.get("mood"), "is_spam": l.get("is_spam"), "is_social_post": l.get("is_social_post"),
            "product": r["product"] or None, "product_sku": r["product_sku"] or None,
            "product_source": r["product_source"] or None,
            "shopify_orders": r["shopify_orders"], "amazon_orders": r["amazon_orders"],
            "customer_quote": l.get("customer_quote") or None, "summary": l.get("summary") or None,
            "loaded_at": now,
        })
    errs = client.insert_rows_json(table, data)
    if errs:
        log(f"BigQuery insert errors (first 3): {errs[:3]}")
    else:
        log(f"BigQuery: appended {len(data)} rows to {table}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--week-start", help="Monday of the week to report (default: last full week)")
    ap.add_argument("--limit", type=int, help="only process the first N tickets (for a test run)")
    ap.add_argument("--no-llm", action="store_true", help="sort with keyword rules instead of Claude")
    ap.add_argument("--no-shopify", action="store_true", help="skip Shopify lookups")
    ap.add_argument("--workers", type=int, default=8, help="parallel Claude calls (default 8)")
    ap.add_argument("--include-weekends", action="store_true",
                    help="count Saturday and Sunday tickets too (default: Monday-Friday only)")
    build(ap.parse_args())


if __name__ == "__main__":
    main()
