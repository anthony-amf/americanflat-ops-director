# Invoice processing — 2026-12-09

23 invoices loaded since the last portal refresh (11/25), dated 11/30–12/07,
$182,179.21 USD + €8,971.31 EUR as loaded. Checked from a cloud session
(the invoice database is read-only from here, so nothing below has been
stamped yet; statuses in the database are unchanged).

## Results

| Invoice | Type | Warehouse | Amount | Result |
|---|---|---|---|---|
| 763218 | SP/LTL | Fontana | $16,875.47 | Shipping check done 12/04 by the Mac: 1,613/1,613 orders shipped, no pick overcharge |
| 763249 | SP/LTL | NJ | $17,920.79 | Shipping check 12/04: 2,550/2,550 shipped, no pick overcharge |
| 763427 | SP/LTL | SC | $4,525.90 | Line check 12/04: 5/5 lines match support data and card; shipping 1,303/1,303 |
| 763525 | SP/LTL | Fontana | $6,760.03 | Shipping check 12/04: 1,841/1,841 shipped, no pick overcharge |
| 763526 | SP/LTL | Fontana | $4,816.67 | Shipping check 12/04: 695/695 shipped, no pick overcharge |
| 763602 | SP/LTL | NJ | $17,880.39 | Shipping check 12/04: 3,793/3,793 shipped, no pick overcharge |
| 763717 | SP/LTL | Fontana | $21,556.82 | Shipping check 12/04: 1,705/1,705 shipped, no pick overcharge |
| 763284 | Storage | NJ | $18,449.34 | CBM check 12/08: 0.94 CBM per rack pallet, meets the 0.87 standard |
| 763524 | Storage | Fontana | $22,269.54 | CBM check 12/08: 1.03 CBM per rack pallet, meets the standard |
| 763829 | Storage | NJ | $20,727.84 | CBM check 12/08: 0.98 CBM per rack pallet, meets the standard |
| 763237 | Storage | SC | $3,199.25 | **OK** — 955 pallets (peak day 11/23) × $3.35 MSA rate = $3,199.25 |
| 763254 | Receiving | Fontana | $3,396.86 | **Rates and math OK** — 2,063 ctns × $0.9173, 43 sorts × $31.2981, 3 containers × $52.8831. Sortation question below ($156.49) |
| 763377 | Receiving | NJ | $10,808.27 | **OK** — 10,627 ctns × $0.9467, 6 sorts × $29.946, 12 containers × $47.334 |
| 763678 | Receiving | Fontana | $6,765.50 | **Rates and math OK** — 4,187 ctns, 85 sorts, 5 containers. Sortation question below ($62.60–$93.89) |
| 763679 | Receiving | Fontana | $2,351.34 | **OK** — 1,175 ctns, 39 sorts (39 distinct SKUs), 1 container |
| 763224 | VAS | Fontana | $14.96 | **OK** — 0.25 hr × $59.8278 Fontana hourly (cancel/back to stock) |
| 763626 | VAS | NJ | $334.69 | **OK** — 6.25 hr × $53.55 NJ hourly (inspection) |
| 763627 | VAS | NJ | $227.59 | **OK** — 4.25 hr × $53.55 |
| 763628 | VAS | NJ | $711.48 | **OK** — 1,694 Amazon carton labels × $0.42 (same MSA label rate accepted 8/6 on 756498) |
| 763652 | VAS | NJ | $2,586.48 | **OK** — 48.3 hr × $53.55 strapping cartons together, November (same monthly charge as Apr–Oct) |
| FTI0006962 (3 rows) | NL | Moerdijk | €8,971.31 loaded | **Database is short €4,076.85** — see below |

## Issues

**1. Netherlands November invoice only partly loaded (third month running).**
FTI0006962 totals **€13,048.16** (no VAT, export service). Only Inbound
€1,251.15, Outbound €1,266.76 and Storage €6,453.40 are in the database.
Missing: Consumables €551.28, VAL (extra labor) €623.93 and Other/Admin
€2,901.64 (4 weeks × €725.41, correct rate). October (FTI0006878) is
missing the same three rows (€3,823.35, confirmed against Yusen's sheet),
and September (FTI0006759) has only Storage and Outbound — no admin row,
which every month carries. The load step is dropping
every NL line except Inbound/Outbound/Storage.

**2. Fontana sortation counts repeated SKUs twice (question for Yusen, not a dispute yet).**
Sortation is billed per SKU per container, but Fontana counts a SKU again
when it appears on two lines in the same container:
- 763254: GCXU6275970 bills 16 SKUs for 15 distinct, ONEU0554689 8 for 7,
  WHSU5861667 19 for 16 → 5 extra × $31.2981 = **$156.49**
- 763678: WHSU5406508 bills 18 for 16 (LX1620WHTNOMAT on three lines) →
  **$62.60**; plus WHSU6059039-1, a 2-carton follow-up receipt of
  WB2436BKPC already sorted in WHSU6059039 the same week, charged another
  $31.30
NJ (763377) does not do this. Worth asking Yusen whether a repeated line is
a separate sortation.

**3. The Mac's automatic pass is undoing finished checks.** The 12/09
automatic run re-stamped every invoice with the old header-only check. Six
SP/LTL invoices whose 12/04 shipping check concluded "valid" (763218,
763249, 763525, 763526, 763602, 763717) now read *needs detail*, and the
storage notes still quote the pre-June rates ($5.90 / $5.98 / $5.09). This
is the outdated validator copy flagged on 11/02; installing skill v1.5.0
(`skill-updates/v1.5.0/INSTALL.md`) should stop it.

## To record (from the Mac)

Nothing here is marked paid. Statuses to stamp once the validator is current:
763237, 763377, 763679, 763224, 763626, 763627, 763628, 763652 → valid;
763254 and 763678 → valid on rates, with the sortation question noted; the
six SP/LTL invoices above → back to valid per their 12/04 shipping checks.
