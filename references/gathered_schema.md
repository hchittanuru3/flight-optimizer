# gathered.json schema

This is the contract between the scrape step (`/browse`) and `ranker.py`. The
browse step's whole job is to fill this in from the three surfaces, then hand it
to the ranker. Keep it flat and literal — no transfer math here; point.me and the
airline sites already did that.

```jsonc
{
  "trip": {
    "type": "roundtrip",            // roundtrip | oneway | multicity
    "legs": [
      { "from": "JFK", "to": "TPA", "date_range": "2026-08-14..2026-08-16" },
      { "from": "TPA", "to": "JFK", "date_range": "2026-08-20..2026-08-22" }
    ]
  },

  "options": [
    {
      "source": "point_me",        // capital_one | delta | point_me
      "scope": "trip",             // "trip" = one booking covers all legs; "leg:0","leg:1" = single leg
      "cabin": "economy",
      "cash_usd": null,            // cash fare in USD, or null for award-only
      "points": 25000,            // BANK points required (the number point.me shows), or null for cash-only
      "points_currency": "amex_mr",// venture_x | amex_mr | delta_skymiles
      "taxes_usd": 11.20,          // cash taxes/fees on an award (0 if none)
      "detail": "AF/KLM via Flying Blue, 1 stop"
    },
    {
      "source": "delta",
      "scope": "leg:0",
      "cabin": "economy",
      "cash_usd": 142.00,          // a plain cash fare
      "points": null,
      "points_currency": null,
      "taxes_usd": 0,
      "detail": "DL nonstop"
    }
  ]
}
```

## Rules the scrape step follows

- **Capital One Travel** → record the **cash fare** as a cash option
  (`points: null`). Do NOT compute portal points — the ranker auto-generates the
  "pay with Venture X @1cpp" option from the cheapest cash fare.
- **delta.com** → record both the **cash fare** (cash option) and, if shown, the
  **SkyMiles award** as a points option with `points_currency: "delta_skymiles"`
  and `taxes_usd` for the fees.
- **point.me** → each result is already a bank-points price after ratios/bonuses.
  Record `points` + `points_currency` (the currency point.me says to use) +
  `taxes_usd`. point.me also shows the cash price of the same seat; you can record
  that as a separate cash option too (helps the cpp math).
- **Multi-city / roundtrip**: produce BOTH `scope:"trip"` options (the whole
  itinerary priced together) AND `scope:"leg:N"` options (each leg priced as a
  one-way), so the ranker can compare a single booking vs. a mix of one-ways.
- One JSON object per distinct option. More options = better ranking. Don't
  pre-filter to "the best one" — that's the ranker's job.
