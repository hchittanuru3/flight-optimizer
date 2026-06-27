---
name: flight-optimizer
description: >-
  Find the best way to book a trip across cash and points using the user's own
  cards (Capital One Venture X, Delta Amex) by scraping Capital One Travel (for
  cash, all airlines incl. Delta) and point.me (for award/points prices, all
  programs incl. Delta SkyMiles), then weighing money vs points on every leg and
  recommending the cheapest combination. Use this whenever the user wants to
  book or price a flight, asks "what's the best way to fly X to Y", mentions
  using points/miles for a trip, asks cash-vs-points for a route, or gives rough
  dates and destinations and wants options — even if they don't say "optimize".
  Requires the gstack /browse skill for scraping.
---

# Flight Optimizer

Pick the cheapest way to book a trip across **two** booking surfaces, weighing
cash against points on a per-leg basis. point.me already handles transfer ratios,
bonuses, and which currency to use, so this skill does NOT do transfer math — it
gathers prices and normalizes them to a single comparable number.

**Two surfaces cover everything — do NOT scrape delta.com:**
- **Capital One Travel** = the cash side, all airlines including Delta. It's also
  where the user books cash (Venture X earning), so the portal price is the cash
  number that matters.
- **point.me** = the points side, all programs including Delta SkyMiles (direct)
  and the best transfer route (e.g. Amex MR → Delta). point.me also shows each
  flight's cash price as a secondary cash data point.

delta.com adds nothing these two don't already cover, and it's the surface that
hard-blocks headless (Akamai) and needs its own login. Skip it. (Optional manual
fallback only: if the user wants to confirm a Delta SkyMiles price or a
Delta-only promo, check delta.com by hand in the headed window.)

**Roles:** `/browse` (gstack) is the hands that scrape. `scripts/ranker.py` is the
brain that decides. Keep them separate — never do the money-vs-points arithmetic
by eyeballing screenshots; always run it through the ranker.

## Inputs to collect from the user

1. **Origin(s) and destination(s)** and whether it's roundtrip, one-way, or
   multi-city.
2. **Rough dates** — a window is fine (e.g. "mid-August, ~5 nights"). Convert to a
   `date_range` per leg.
3. **Cabin** (default economy).
4. **Passengers** (default 1).

Don't over-ask. A window and a route is enough to start.

## The routine

### Step 0 — Authenticate with a HEADED browser (do not rely on cookie import)
Both surfaces fight headless scraping. Use the visible GStack Browser and let the
**user log in by hand** — this is the only reliable path:

```
$B connect          # launches headed GStack Browser (real Chromium, stealth, port 34567)
$B status           # confirm "Mode: headed" / cdp
```
(`$B` resolves to `~/.claude/skills/gstack/browse/dist/browse`. Equivalent
skill: `/connect-chrome`.)

Then tell the user to log into both sites **in that window**:
```
$B goto https://www.point.me/login      # user logs in to point.me
$B goto https://travel.capitalone.com   # user signs in to Capital One
```
STOP and wait for the user to confirm they're logged in before scraping. Every
later `$B` command drives this same authenticated, real-fingerprint session.

**Why headed, not cookie import (learned the hard way):**
- **point.me** auth is a token in `localStorage` (JWT), NOT a cookie. Cookie
  import can never log you in; the exported "point.me cookies" are all analytics
  (`_ga`, `cf_clearance`, hubspot…). You must log in live in the window.
- **Capital One Travel** *will* authenticate from imported cookies and render
  fares headless — a usable fast path for the cash side (see fallback below).
- **delta.com** (not scraped by default) sits behind Akamai: headless gets
  `Access Denied` even with valid cookies. This is the main reason we get Delta
  prices from Capital One + point.me instead.

**Cookie-import fallback (Capital One / cash only):** if you skip the headed
browser, `/setup-browser-cookies` works **only for Chromium browsers** (Chrome,
Arc, Brave, Edge, Comet). For **Firefox-family browsers (Zen, Firefox,
LibreWolf)** the importer finds nothing — but their `cookies.sqlite` is a plain,
unencrypted SQLite file you can read directly. Use the bundled helper:
```
python scripts/firefox_cookies.py --domain capitalone.com --host travel.capitalone.com --out ck.json
$B goto https://travel.capitalone.com && $B cookie-import ck.json
```
It auto-detects the Zen/Firefox profile and handles the gotchas below. Manual
gotchas if you roll your own:
- The importer aborts on the FIRST cookie whose domain doesn't match the current
  page — `$B goto` the target site first and pre-filter to cookies valid for
  that exact host (drop odd subdomains like `signin.`, `fbstape.`).
- Zen stores `expiry` in **milliseconds**; Playwright wants **seconds** (`-1`
  for session). Normalize `expiry > 1e11 → //1000`, clamp `<=0 → -1`.
- Even when imported, this only helps Capital One. Delta/point.me still fail
  (see above) — use the headed browser for those.

### Step 1 — Search Capital One Travel  (Venture X)
In the connected window, search travel.capitalone.com for the route + dates.
Drive the form, don't deep-link: the `?origin=&destination=` URL bounces to the
search home. Click "Where from?" → type city → pick the "(N Airports)" option;
same for "Where to?"; open the Outbound calendar and click the day buttons by
their aria-label (e.g. `July 14, 2026`); Done → Search. Results land on
`/flights/shop/`. Fares render as round-trip totals; scrape the price + airline
+ stops per card.
- Record the **cash fare** as a cash option (`points: null`). Do not compute portal
  points; the ranker generates the "pay with Venture X @1cpp" option itself.
- For multi-city: search BOTH the full multi-city itinerary (`scope:"trip"`) AND
  each leg as a one-way (`scope:"leg:N"`).

### Step 2 — Delta is covered; do NOT scrape delta.com
There is no delta.com step. Delta **cash** comes from Step 1 (Capital One Travel
lists Delta fares like any other airline), and Delta **SkyMiles** awards come from
Step 3 (point.me prices `delta_skymiles` directly, and often a cheaper Amex MR →
Delta transfer). Scraping delta.com would only duplicate this while fighting
Akamai. Record Delta cash with `source:"capital_one"` and Delta points with
`source:"point_me"`.

### Step 3 — Search point.me  (transfer-partner awards across Venture X + Amex)
With `/browse`, run the point.me search. Heads up: point.me is slow (~1–2 min per
search server-side) — keep the date window tight and don't sweep dozens of dates.
**The point.me account may be SHARED — its balances are NOT the user's.** Open
the "Points programs" dropdown and filter to ONLY the card programs in
`config.json` `currencies` (uncheck the rest), so the displayed transfer price is
in a currency the user can actually book. The filter resets on every new search,
so re-apply it per leg. point.me's headline price is the cheapest across ALL
programs (e.g. Bilt) — ignore it unless that program is in the config.
- Each result is already a bank-points price after ratios/bonuses. Record `points`,
  `points_currency` (the currency point.me says to use — venture_x or amex_mr),
  and `taxes_usd`.
- Record point.me's shown cash price as a separate cash option too (sharpens the
  cents-per-point math).
- For multi-city/roundtrip: capture both whole-trip awards and one-way awards.

### Step 4 — Assemble gathered.json
Write everything into one file matching `references/gathered_schema.md`. One JSON
object per distinct option. Capture generously — do NOT pre-pick a winner, that's
the ranker's job. Set `scope` correctly: `"trip"` for a single booking covering
all legs, `"leg:N"` for individual one-ways.

### Step 5 — Rank
```
python scripts/ranker.py --input gathered.json --config config.json --out result.json
```
Add `--explain` to print the full effective-cost math for the recommended
option(s) — the point-value calculation, taxes, the cents-per-point check against
your floor, and the dollar margin over the next-best alternative. Use it whenever
the user asks "why this one?" or wants to sanity-check the pick.
The ranker converts every option to **effective dollars** (cash + taxes +
points × your per-currency valuation from `config.json`), reports the cents-per-point
you'd be getting, compares a single whole-trip booking against the best mix of
one-ways, and prints a recommendation.

### Step 6 — Present
Show the user the recommendation plus the top 2–3 alternatives, and call out:
- which surface + currency to book through, per leg;
- total cash out of pocket and total points by currency;
- the cents-per-point achieved, and any "low value" flags (a redemption below the
  `min_acceptable_cpp` floor usually means just pay cash / use the portal);
- if splitting into one-ways beats a single booking (or vice versa), say so.

## Config
`config.json` is the only thing the ranker knows about the user: which currencies
they hold and their **personal point valuations** (cents per point). These
valuations are the biggest lever on the result — if the user disagrees with a
recommendation, the first thing to check/tune is `valuations_cpp`. point.me owns
ratios and bonuses; never put those here.

## Notes & failure modes
- **Two surfaces only.** Capital One Travel (cash) + point.me (points). Don't
  scrape delta.com — Delta cash is in Capital One, Delta SkyMiles is in point.me.
- **Headless is blocked.** point.me → token-auth login wall (and delta.com →
  Akamai `Access Denied`). Use the headed browser (Step 0). Capital One is the
  one surface that works headless with cookies.
- **Cash provenance:** the authoritative cash fare is the **Capital One Travel
  portal** price (that's where the user books). point.me's per-card "cash price"
  is a useful secondary anchor for the cpp math, but don't present it AS the
  Capital One price, and don't reuse a stale CapOne scrape from an earlier run —
  re-search Capital One in the current session for every trip.
- **point.me latency** dominates; narrow the search before scraping.
- **Domestic/cheap economy** legs usually rank as cash (points come in under the
  cpp floor). That's correct behavior, not a bug. On a ~$300 domestic RT, paying
  with Venture X at the portal's 1cpp is ~$555 effective at a 1.85cpp valuation —
  the ranker correctly flags it and picks cash.
- **Always book Capital One cash fares through the portal** so the user earns
  Venture X miles and can apply any travel credit shown on the account.
- **If you can only price some surfaces, say so explicitly.** Rank what you have,
  but call out that the points side (Delta SkyMiles / point.me awards) is
  unverified rather than confirmed-absent. Never fabricate fares to fill gaps.
- **Manual-paste fallback.** If browsing is fully blocked, ask the user to search
  the surfaces themselves and paste prices; assemble `gathered.json` from that
  and run the ranker. The cross-surface math is the real value-add.
- **Firefox/Zen cookie extraction** for the Capital One cash path: see Step 0
  (read `cookies.sqlite` directly; normalize ms→s expiry; pre-filter by host).
- Files: `references/gathered_schema.md` (the scrape→ranker contract),
  `references/gathered.example.json` (a worked example to copy the shape from).
