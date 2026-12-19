# gathered.json schema

The contract between the browser step and `ranker.py`. The browser step fills
this in from the surfaces it searched, then hands it to the ranker. Keep it flat
and literal: no transfer math here, because point.me already did that.

```jsonc
{
  "trip": {
    "type": "roundtrip",            // roundtrip | oneway | multicity
    "legs": [
      { "from": "NYC", "to": "DFW", "date_range": "2027-03-05..2027-03-05" },
      { "from": "DFW", "to": "NYC", "date_range": "2027-03-12..2027-03-13" }
    ]
  },

  "options": [
    {
      "source": "google_flights",  // google_flights | capital_one | point_me | southwest | <airline>
      "scope": "trip",             // "trip" = one booking covers all legs; "leg:0", "leg:1" = one leg
      "dates": "2027-03-05/2027-03-13", // trip: "out/back"; leg: "YYYY-MM-DD". Omit only if dates are fixed.
      "cabin": "economy",
      "cash_usd": 356,             // cash fare in USD, or null for award-only
      "points": null,              // BANK points required (what point.me shows), or null for cash-only
      "points_currency": null,     // venture_x | amex_mr | delta_skymiles
      "taxes_usd": 0,              // cash taxes/fees on an award (0 if none)
      "extras_usd": 140,           // fees the user will actually pay on top: bags/seats the fare excludes
      "airline": "spirit",         // carrier, lowercase; drives flight miles + status credit (config flight_earn/status_earn)
      "detail": "Spirit EWR-DFW nonstop, bare fare (carry-on each way)"
    },
    {
      "source": "point_me",
      "scope": "leg:0",
      "dates": "2027-03-05",
      "cabin": "economy",
      "cash_usd": null,
      "points": 12500,
      "points_currency": "amex_mr",
      "taxes_usd": 5.60,
      "detail": "DL LGA-DFW via Flying Blue"
    }
  ]
}
```

## Rules the browser step follows

- **`source` is the booking channel** (where the money is paid: `capital_one`,
  `delta`, `southwest`...). Card earn rates key off it, so record airline-site
  fares under the airline's name, not `google_flights`. Always set `airline`.
- **Google Flights**: cash fares for discovery. Record the fare brand in
  `detail`. When the fare excludes something the user needs (carry-on on bare
  fares, checked bag), estimate it in `extras_usd`.
- **Capital One Travel**: cash fares the user can book with Venture X earning
  (`points: null`). Do NOT compute portal points. The ranker auto-generates the
  "cover with Venture X @1cpp" option from the cheapest cash fare per date group.
- **point.me**: each result is already a bank-points price after
  ratios/bonuses. Record `points`, `points_currency` and `taxes_usd`. You may
  also record point.me's shown cash price as a separate cash option.
- **Flexible dates**: one set of options per acceptable date (combination),
  each tagged with `dates`. The ranker scores each date group separately, so
  cents-per-point is measured against cash on the same dates, and prints a
  DATE FLEX table.
- **Roundtrip / multicity**: produce BOTH `scope:"trip"` options AND
  `scope:"leg:N"` one-way options, so the ranker can compare one booking against
  a mix of one-ways. Any leg-0 date combines with any leg-1 date.
- One JSON object per distinct option. More options make a better ranking.
  Don't pre-filter to "the best one"; that's the ranker's job.
