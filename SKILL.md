---
name: flight-optimizer
description: >-
  Find the cheapest way to book a trip across cash and points using the user's
  own cards (Capital One Venture X, Amex MR, Delta SkyMiles). Drives the user's
  real Chrome via Claude in Chrome to sweep Google Flights (cheapest cash across
  dates and airports), confirm on Capital One Travel (where cash gets booked),
  and price awards on point.me, then ranks every option, including flexible
  date combinations and split one-ways, by effective dollars. Use whenever the
  user wants to book or price a flight, asks "cheapest flights to X", "what's
  the best way to fly X to Y", mentions points/miles for a trip, asks
  cash-vs-points, or gives rough or flexible dates ("back the 12th or 13th").
---

# Flight Optimizer

Find the cheapest way to cover a trip, weighing cash against points per leg and
across every acceptable date. point.me already handles transfer ratios and
bonuses, so this skill does NOT do transfer math: it gathers prices, normalizes
them to one comparable number, and lets `scripts/ranker.py` decide.

**Roles:** Claude in Chrome is the hands. `scripts/ranker.py` is the brain.
Never do money-vs-points arithmetic by eyeballing pages; always run the ranker.

## Inputs (ask only for what's missing)

1. **Origin and destination.** Expand metros to all their airports and search
   them together: NYC = JFK/LGA/EWR, Dallas = DFW/DAL, Chicago = ORD/MDW,
   Bay Area = SFO/OAK/SJC, DC = DCA/IAD/BWI, LA = LAX/BUR/LGB/SNA/ONT,
   Houston = IAH/HOU. Record the actual airports in each option's `detail`.
2. **Dates.** Accept flexibility ("back the 12th or 13th"). Every acceptable
   date (combination) gets searched and tagged with `dates`. The ranker picks
   the cheapest.
3. **Cabin** (default economy) and **passengers** (default 1 adult).
4. **Bags.** If unknown, assume one carry-on and no checked bag, and say so.
   This decides whether basic/bare fares really are cheapest (see `extras_usd`).

A route and a window are enough to start. Don't over-ask.

## The routine

### Step 0: Browser (Claude in Chrome)
Load the `anthropic-skills:chrome-browser` skill and follow it. Load the
`mcp__claude-in-chrome__*` tools in one ToolSearch call (tabs_context_mcp,
tabs_create_mcp, navigate, get_page_text, find, read_page, computer,
form_input, tabs_close_mcp), call `tabs_context_mcp`, and work in new tabs.
The user's Chrome is already signed in to Capital One and point.me, so there is
no login step. If a page shows a login wall, ask the user to sign in there and
wait.

If the Claude in Chrome tools are missing or not connected, stop and tell the
user to enable it (run `/chrome` in Claude Code, or start with
`claude --chrome`, with the extension installed and Chrome open). Don't
substitute other scraping. Offer the manual-paste fallback (below) instead.

Prefer `get_page_text` / `find` for reading fares. Use screenshots only to
locate controls. Close the tabs you opened when done.

### Step 1: Google Flights sweep (cheapest cash, fast)
Google Flights is the fastest way to find the cheapest cash fares across
airports and dates. Use it for discovery, not booking.

- Fill the form on google.com/travel/flights (`q=` deep links land on the
  home page). Pick the city entry (e.g. "Dallas, Texas"), not one airport, so
  every airport in the metro is searched. Then open **Date grid** for a whole
  window of out/back prices in one view; click a cell + OK to load that pair.
  Grid prices are often bare fares with long layovers, so open the pair before
  trusting the number. For one-ways, the calendar itself shows a price per day.
- Read the result list. For each of the cheapest ~5 itineraries, record price,
  airline, airports, stops, times and **fare brand** (Basic Economy / Main).
  Open "Date grid" or "Price graph" to confirm no adjacent acceptable date is
  cheaper.
- Also search **each leg as a one-way** (`scope:"leg:N"`). Split one-ways
  (often on different airlines) frequently beat a round trip on domestic routes.
- Southwest: if no WN fares show, check southwest.com directly. DAL is
  Southwest's hub, so this matters for Dallas.
- Record as `source:"google_flights"`, with `extras_usd` for bags/seats that the
  fare doesn't include and the user needs (Spirit/Frontier bare fares, basic
  economy with no carry-on on some carriers).

### Step 2: Capital One Travel (confirm and book cash here)
For the top 2-4 Google Flights candidates, price the same flights on
travel.capitalone.com. This is where the user books cash: Venture X earns 5x
on portal flights and the travel credit applies. Capital One's price-match
covers small gaps.
- Drive the form rather than deep-linking (`?origin=` URLs bounce to home):
  "Where from?", type the city, pick the "(N Airports)" option. Same for
  "Where to?". Pick dates by their aria-label (e.g. `December 21, 2026`), then
  Done and Search. Results land on `/flights/shop/` as round-trip totals.
- Record cash fares with `source:"capital_one"` (`points: null`). Don't compute
  portal points; the ranker adds the "cover with Venture X @1cpp" option itself.

### Step 3: point.me (awards)
Search point.me for the same route and dates. It is slow (~1-2 min per
search), so search only the date combos still in contention after Steps 1-2,
plus one-ways if splitting looks competitive.
**The point.me account may be SHARED, so its balances are not the user's.** In
the "Points programs" dropdown, filter to ONLY the programs in `config.json`
`currencies`, and re-apply it on every new search (it resets). Ignore the
headline price if it's from a program not in config (e.g. Bilt).
- Record `points`, `points_currency` (the currency point.me says to transfer
  from), and `taxes_usd`, with `source:"point_me"`.
- Delta SkyMiles awards come from here too. No need to visit delta.com.

### Step 4: Assemble gathered.json
One JSON object per distinct option, matching `references/gathered_schema.md`.
Write it to the scratchpad, not the repo. Every option carries `scope`
(`"trip"` or `"leg:N"`) and `dates` (`"YYYY-MM-DD/YYYY-MM-DD"` for trip,
`"YYYY-MM-DD"` for a leg). Capture generously and don't pre-pick a winner.
`references/gathered.flex-example.json` shows a flexible-date trip.

### Step 5: Rank
```
python3 scripts/ranker.py --input <scratchpad>/gathered.json --config config.json --explain
```
The ranker converts everything to effective dollars (cash + taxes + extras +
points x valuation, minus the value of points earned back: best card for the
booking channel, miles for flying the ticket, and elite-status credit such as
Delta MQDs if the user values it), scores each date combination separately (so cents-per-point
is measured against cash on the same dates), prints a **DATE FLEX** table, and
compares the best single booking against the best mix of one-ways.

### Step 6: Present
Lead with the recommendation: exact flights, dates, airports and where to book.
Then give 2-3 alternatives and call out:
- the date-flex result (e.g. "returning the 13th saves $67");
- whether split one-ways beat a round trip;
- cash out of pocket and points by currency;
- cpp achieved and any "low value" flags (below `min_acceptable_cpp` means pay
  cash);
- basic-economy or bare-fare catches (no seat choice, bags extra, no changes);
- for trips within ~2 weeks or over holidays, that fares move fast, so book soon.

## Config
`config.json` is personal and gitignored; if it's missing, copy
`config.example.json` to `config.json` and fill it in with the user.
It is all the ranker knows about the user: currencies held and
**personal valuations** (cents per point). If the user disagrees with a pick,
check `valuations_cpp` first. point.me owns ratios and bonuses; never put them
here. `cards` (earn per booking channel), `flight_earn` (miles per $ flown, by
airline) and `status_earn` (e.g. Delta MQDs; `value_cents: 0` = report only)
drive earn-back. `balances` records what the user holds. When a transfer
redemption clears `min_acceptable_cpp`, lead with it and name the transfer
(from which currency, to which program) — and never transfer before award
space is confirmed. When presenting, mention MQDs earned on Delta options; if the
user is chasing a Medallion tier, ask what an MQD is worth to them and set
`value_cents`.

## Notes & failure modes
- **Provenance.** Google Flights is for discovery. The bookable cash number is
  Capital One's (or the airline's). If Capital One is meaningfully higher, say so
  and let the user choose between the portal (5x, credit) and booking direct.
- **Never fabricate fares.** If a surface couldn't be searched, rank what you
  have and say which side (cash or points) is unverified.
- **Domestic economy usually ranks as cash.** Points rarely clear the cpp floor
  on cheap domestic fares. That's correct, not a bug.
- **Manual-paste fallback.** If the browser is unavailable, ask the user to
  paste prices from the surfaces, assemble `gathered.json`, and run the ranker.
- **Stay on task in the browser.** After 2-3 failed attempts at a control, stop
  and ask rather than retrying.
- Files: `references/gathered_schema.md` (scrape→ranker contract),
  `references/gathered.example.json` (basic), `references/gathered.flex-example.json`
  (flexible dates, extras).
