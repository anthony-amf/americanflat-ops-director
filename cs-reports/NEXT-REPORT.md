# CS weekly presentation: changes for the next report

Decided by Anthony, 2026-12-07.

- **First reply time, working days only.** Count reply time without weekends
  and holidays. Label it "typical first reply, working days only". For the Nov
  23–29 week this would have read 18.5h instead of 28h (24h with weekends
  removed but no holidays), and 34 of 101 replies over a day instead of 82.
  Zendesk has no business-hours schedule set up, so its "business" reply time
  equals the clock time. Either compute it from the ticket timestamps, or have
  a schedule added in Zendesk's settings.
- **Owners on the three fixes:** Amazon missing hardware → Product Dev; missed
  calls → Anthony; chatbot → Anthony. No due dates. Next week's page shows
  which of these got done.

Both are now built in: `tools/prep_inputs.py` computes working-days reply
times, and the owners are in `2026-11-23/inputs.json`. The weekly run follows
`RUNBOOK.md` and uses `tools/make_presentation.py` (the newer builder;
`tools/build_deck.py` is the first version, kept as it was).

## How the Nov 23–29 version was built (first version)

`tools/build_deck.py <cs-weekly-report out dir> <inputs.json> <out.html>`, then
`node tools/render.js <html> <pdf> <png prefix>`. `tools/inputs-2026-11-23.json`
shows the hand-supplied numbers: the Shopify order counts (rolling two-week
window), Zendesk reply figures, the product-question and "Other" breakdowns.
Units sold per SKU are pulled fresh from `shopify.order_line_items`.

## Reply time in open hours (Anthony, 2026-12-11)

Reply times now count only the team's open hours: Mon–Fri, 9–5 Eastern,
holidays left out. The page shows the median as **working days** (8 open hours
= 1 working day), and "waited over a working day" means more than 8 open hours.
`tools/prep_inputs.py` sets this (`OPEN`, `CLOSE`). The earlier "working days
only" figure still counted overnight hours, so a ticket answered the next
afternoon showed as ~28h. Nov 30–Dec 4: 1.2 working days, 84 of 117 over one.

Update, same day: Anthony wants it shown **in hours**, not working days. The
page shows the median in open hours (e.g. "9.6h open hours to first reply")
and "waited over 8 open hours" (one full working day).

## Reply time is email only (Anthony, 2026-12-11)

The "How fast we answered" boxes show **email and contact-form** replies only,
in open hours, with last week measured the same way (`zendesk.email` from
`prep_inputs.py`, pulled straight from Zendesk for both weeks). Chat is left
off the page on purpose: one person handles email and one handles chat, and
chat is being changed so the bot answers simple questions (where is my order,
refund status) and complex ones go to email. Don't add a chat reply time back
until Anthony asks. For the record, Nov 30-Dec 4 chat (only chats a person
replied to) was 32 open hours, up from 10.3.

Update, same day: Anthony chose **email clock time** for the box
(`text.reply_basis: "clock"` in inputs.json): every hour counted, nights and
weekends included, against last week's email clock time. Nov 30-Dec 4: 25.7h,
down from 27.6h (99 emails); 81 waited over a day. The open-hours figure
(9.0h vs 8.0h) is still computed in `zendesk.email` if he wants it back.
Keep `reply_basis: "clock"` in each new week's inputs.json.

## Emails solved within 2 days (Anthony, 2026-12-11)

From Andrea Rodriguez's suggestion ("closed before the SLA"). Zendesk has no
SLA or business-hours schedule this account can read, so the report sets its
own target: **email fully solved within 48 hours of arriving**, out of every
email we answered (`zendesk.email.solved_2d` / `replied`, last week the same
way). It replaced the "emails waited over a day" box. Nov 30-Dec 4: 46% (46 of
99), down from 51% last week; 25 answered emails still unsolved on Dec 11.

## Reply time back to business hours (Anthony, 2026-12-18)

"We only run CX during business hours." The reply-time box now shows **open
hours** (9–5 Eastern, Mon–Fri, holidays left out): set
`text.reply_basis: "open"` in each new week's inputs.json. This replaces the
Dec 11 clock-time choice. Dec 7–11: 12.4h, up from 9.0h (clock time would have
read 43.7h, because Thursday's 46 and Friday's 32 emails waited over the
weekend). "Emails solved within 2 days" still counts 48 clock hours.

## Reply target and the waiting tile (Anthony, 2026-12-24)

Goal: **answer everything within 2 business days of arriving during the holiday
season, and within 1 business day after it.** Season: Mon Dec 7, 2026 – Fri
Jan 15, 2027 (`SEASONS` in `prep_inputs.py`; add later seasons to inputs.json
as `holiday_seasons`). The target follows the day a ticket arrived.

- New tile **"answered on target"** (`zendesk.email.on_target`): emails whose
  first reply came within their target, out of every answered email plus the
  unanswered ones already past target. It replaced the "damage reports, all
  stores" tile (that total is still in the footer and on page 2).
- The red tile is now **"past the reply target"**: New or Open tickets the
  customer started, with no reply, older than their target. Pending/On-Hold
  and tickets we opened ourselves are left out (they never get a first-reply
  time). Newer unanswered ones are shown beside it, with the time it was
  measured, so a mid-day run doesn't read as the team being behind.
- Dec 14–23: 53% on target (149 of 282), 62% the week before; 1 ticket past
  target as of Dec 24, 10:43 AM ET, 16 newer.
- When a report spans more than one calendar week, the on-target tile shows each week
  (`on_target_by_week`), e.g. Dec 14–20: 39% → Dec 21–23: 96%, so the backlog week
  and the recovery don't blur into one number (Anthony, 2026-12-24).
- The Dec 25 scheduled run was skipped at Anthony's request; it resumes Jan 1.

## Dec 21–28 report and "last week → this week" tiles (Anthony, 2026-12-29)

Built on Tue Dec 29 for Dec 21–28 (Mon–Fri, closed Dec 24–25: 6 business days,
weekend tickets left out as usual). Sorted in two pieces (week of Dec 21, then
Dec 28 with `CS_END`) and merged; base orders = base(Dec 21) + 1/5 of base(Dec 28).
Script: `2026-12-21-to-28/prep_1221_to_28-v2.py`; final inputs `inputs-v5.json`
(quote 3 swapped to #49691, a missed delivery promise, at Anthony's request).

Both rate tiles ("solved within 2 days", "answered on target") now always show
**last week → this report**, plus each extra calendar week if a report spans
weeks; a trailing week with a single weekday folds into the week before.
Dec 21–28: solved 17% → 42%, on target 37% → 96%, 0 past target.
