# flight-optimizer

A [Claude Code](https://claude.com/claude-code) **skill** that finds the cheapest
way to book a trip across **cash and points**, using your own credit-card rewards.

It drives your real Chrome (via Claude in Chrome) to search fares, normalizes
every option to a single comparable number (effective dollars), and recommends
the cheapest combination. It weighs cash against points per leg and across
flexible dates ("back the 12th or 13th").

## How it works

| Surface | Provides |
|---|---|
| **Google Flights** | Fast discovery of the cheapest cash fares across all airports in a metro and every acceptable date, plus one-way splits. |
| **Capital One Travel** | Cash fares for all airlines (incl. Delta). It's also where you book for Venture X earning, so the portal price is the cash number that matters. |
| **seats.aero** (MCP) | Award availability by airline program, per leg, date and cabin — no browser needed. Priced in program miles; the ranker converts them to your bank points via `transfer_partners`. |
| **point.me** (fallback) | Award prices already converted to bank points; used when seats.aero can't answer. |

Transfer ratios live in `config.json` `transfer_partners`, so the ranker — not
the model — does the conversion from airline miles to your bank points.

The split of labor:
- **The browser** (Claude in Chrome, your signed-in Chrome) is the hands.
- **`scripts/ranker.py`** is the brain. It converts every option to effective
  dollars (`cash + taxes + points × your-valuation`), reports the cents-per-point
  you'd get, ranks each date combination separately, and compares one whole-trip
  booking against the best mix of one-ways.

## Install

Clone into your Claude Code skills directory:

```bash
git clone https://github.com/hchittanuru3/flight-optimizer.git \
  ~/.claude/skills/flight-optimizer
```

Then invoke it in Claude Code:

```
/flight-optimizer cheapest round trip NYC to Dallas, out Mar 5, back Mar 12 or 13
```

### Requirements

- [Claude Code](https://claude.com/claude-code)
- [Claude in Chrome](https://claude.com/chrome) connected to Claude Code
  (`/chrome`), with Chrome signed in to Capital One Travel
- The seats.aero MCP server (official, remote):
  `claude mcp add --transport http seats-aero https://seats.aero/mcp`, then
  `/mcp` to sign in. Works without an account for flights ≤60 days out; a
  seats.aero Pro login unlocks the full year.
- Python 3 (standard library only — no pip installs)

## Configure

```bash
cp config.example.json config.json   # config.json is gitignored; it holds your personal data
```

`config.json` is the **only** thing the ranker knows about you:

- **`currencies` / `valuations_cpp`** — which points you hold and what each is
  worth to you (cents per point). The single biggest lever on the recommendation.
- **`cards`** — earn rates per booking channel; the ranker pays with your best
  card for each option and subtracts the points earned back.
- **`flight_earn`** — miles for flying a cash ticket (e.g. Delta 5–11/$ by tier).
- **`status_earn`** — elite credit such as Delta MQDs (report-only unless you
  give an MQD a value).
- **`balances`** — optional; lets the skill say which points to burn.

> The example values are a starting point. point.me owns transfer ratios and
> bonuses — never put those here.

## Run the ranker directly

The browser step produces a `gathered.json` (see
[`references/gathered_schema.md`](references/gathered_schema.md)). Rank it:

```bash
python scripts/ranker.py --input gathered.json --config config.json --explain
```

`references/gathered.example.json` and `references/gathered.flex-example.json`
(flexible dates, bag fees) are worked examples you can run today.

## Files

- `SKILL.md` — the skill definition Claude follows
- `scripts/ranker.py` — cash-vs-points ranker (deterministic, stdlib only)
- `references/gathered_schema.md` — the scrape → ranker data contract
- `references/gathered.example.json`, `references/gathered.flex-example.json` — worked examples
- `config.example.json` — template for your (gitignored) `config.json`: currencies,
  valuations, cards, earn rates

## License

MIT — see [LICENSE](LICENSE).
