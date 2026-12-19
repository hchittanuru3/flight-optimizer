#!/usr/bin/env python3
"""
ranker.py - Weigh money vs points across surfaces (Google Flights, Capital One
Travel, point.me, airline sites) and recommend the cheapest way to book a trip,
including across flexible dates.

Deliberately dumb and deterministic. All the hard award logic (transfer ratios,
bonuses, balances) is done upstream by point.me / the airline sites. This script
only does three things:

  1. Convert every option to a single comparable number: effective dollar cost
     = cash_paid + taxes + (points * your_valuation_for_that_currency).
  2. For each option also report the redemption value you're getting (cents per
     point), measured against the cheapest cash fare for the same scope.
  3. Pick the cheapest way to cover the whole trip, comparing a single
     whole-trip booking against a mix of best-per-leg one-ways.
  4. When options carry `dates`, rank each date combination separately (cpp is
     measured against cash on the SAME dates) and print a date-flex table.

Usage:
    python ranker.py --input gathered.json --config ../config.json
    python ranker.py --input gathered.json            # uses ./config.json or skill default

Input schema: see references/gathered_schema.md
"""

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

DEFAULT_CONFIG = {
    # Currencies you actually hold. Options priced in a currency not in this list
    # are dropped (you can't book them).
    "currencies": ["venture_x", "amex_mr", "delta_skymiles"],

    # YOUR personal value of each point, in cents. This is the opportunity cost
    # used to turn points into dollars so they can be compared to cash. Edit these
    # to taste -- they are the single biggest lever on the recommendation.
    "valuations_cpp": {
        "venture_x": 1.85,
        "amex_mr": 2.0,
        "delta_skymiles": 1.25,
    },

    # Cash-equivalent redemptions: currencies that can pay for ANY cash fare at a
    # fixed rate (Capital One Travel portal and the purchase eraser are both 1.0).
    # The ranker auto-generates a "pay the cash fare with these points" option for
    # the cheapest cash fare in each scope, so you always see that fallback.
    "cash_equivalent_cpp": {
        "venture_x": 1.0,
    },

    # If a points option delivers less than this cents-per-point of value, it's
    # flagged as a poor redemption (you'd usually rather keep the points / pay cash).
    "min_acceptable_cpp": 1.3,

    # Cards you pay with. For each option the ranker picks the card that earns the
    # most on the cash actually paid (fare + extras, or an award's taxes), keyed by
    # booking channel = the option's `source` ("capital_one", "delta", ...).
    # "default" covers any other channel. Empty = no card earn.
    "cards": {},

    # Miles earned by FLYING a revenue (cash or portal) ticket, keyed by the
    # option's `airline`. Award tickets earn nothing. Earned on the base fare, which
    # is cash_usd x base_fare_share (taxes don't earn).
    "flight_earn": {},
    "base_fare_share": 0.88,

    # Elite-status credit (e.g. Delta MQDs). Keyed by airline for flying:
    #   {"delta": {"unit": "MQD", "per_usd_base": 1, "value_cents": 0}}
    # Card spend toward status goes in a card's "status": {"unit": "MQD", "per_usd": 0.05}.
    # value_cents = what one unit is worth to you (0 = just report it, don't rank on it).
    "status_earn": {},
}


def load_config(path: Optional[str]) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if path and os.path.exists(path):
        with open(path) as f:
            user = json.load(f)
        for k, v in user.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

@dataclass
class Option:
    source: str                       # google_flights | capital_one | point_me | airline code
    scope: str                        # "trip" or "leg:N"
    dates: str = ""                   # "2027-03-05/2027-03-12" (trip) or "2027-03-12" (leg)
    cabin: str = ""
    cash_usd: Optional[float] = None  # full cash fare (None if award-only)
    points: Optional[int] = None      # bank points required (None if cash-only)
    points_currency: Optional[str] = None
    taxes_usd: float = 0.0            # cash taxes/fees on an award
    extras_usd: float = 0.0           # fees you'll actually pay on top (bags, seats on basic/bare fares)
    detail: str = ""                  # airline / stops / notes
    airline: str = ""                 # operating/marketing carrier, for flight earn ("delta")
    program: str = ""                 # award priced in this airline program's miles (seats.aero), e.g. "aeroplan"
    channel: str = ""                 # where it's paid for, for card earn (defaults to source)
    synthetic: bool = False           # generated by the ranker, not scraped
    covered_cash_usd: Optional[float] = None  # synthetic: the cash fare these points pay for

    # computed
    earn_usd: float = 0.0             # value of points earned back (card + flying)
    earn_desc: str = ""
    effective_usd: float = field(default=math.inf)
    cpp: Optional[float] = None       # value extracted, vs cheapest cash for scope
    flags: list = field(default_factory=list)

    def label(self) -> str:
        if self.is_cash():
            ex = f" + ${self.extras_usd:,.0f} extras" if self.extras_usd else ""
            return f"Cash ${self.cash_usd:,.0f}{ex} via {self.source}"
        cur = (self.points_currency or "?").replace("_", " ")
        tax = f" + ${self.taxes_usd:,.0f}" if self.taxes_usd else ""
        tag = ""  # synthetic options already say "via eraser/portal"
        return f"{self.points:,} {cur}{tax} via {self.source}{tag}"

    def label_dated(self) -> str:
        return f"[{self.dates}] {self.label()}" if self.dates else self.label()

    def is_cash(self) -> bool:
        return self.points is None and self.cash_usd is not None

    def is_points(self) -> bool:
        return self.points is not None


def parse_options(raw: list) -> list:
    out = []
    for o in raw:
        out.append(Option(
            source=o.get("source", "?"),
            scope=o.get("scope", "trip"),
            dates=str(o.get("dates", "") or ""),
            cabin=o.get("cabin", ""),
            cash_usd=o.get("cash_usd"),
            points=o.get("points"),
            points_currency=o.get("points_currency"),
            taxes_usd=o.get("taxes_usd", 0.0) or 0.0,
            extras_usd=o.get("extras_usd", 0.0) or 0.0,
            detail=o.get("detail", ""),
            airline=(o.get("airline") or "").lower(),
            program=(o.get("program") or "").lower(),
        ))
    return out


def expand_programs(options: list, cfg: dict) -> list:
    """seats.aero prices awards in the airline program's own miles. Turn each such
    option into one option per currency that can pay it, using
    cfg['transfer_partners'][program] = {currency: program_miles_per_bank_point}.
    Options already priced in a held currency (points_currency set) pass through."""
    partners = cfg.get("transfer_partners") or {}
    out = []
    for o in options:
        if not (o.program and o.points is not None and not o.points_currency):
            out.append(o)
            continue
        routes = {k: v for k, v in (partners.get(o.program) or {}).items() if not k.startswith("_")}
        for cur, ratio in routes.items():
            if cur not in cfg["currencies"] or not ratio:
                continue
            bank_pts = math.ceil(o.points / ratio)
            via = "" if ratio == 1 else f" @ {ratio:g}:1"
            out.append(Option(
                source=o.source, scope=o.scope, dates=o.dates, cabin=o.cabin,
                cash_usd=None, points=bank_pts, points_currency=cur,
                taxes_usd=o.taxes_usd, extras_usd=o.extras_usd, airline=o.airline,
                program=o.program,
                detail=f"{o.points:,} {o.program} miles via {cur}{via}"
                       + (f" — {o.detail}" if o.detail else ""),
            ))
    return out


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

def gross_cost(opt: Option, cfg: dict) -> float:
    """Cost before anything earned back."""
    if opt.is_cash():
        return float(opt.cash_usd) + opt.extras_usd
    val = cfg["valuations_cpp"].get(opt.points_currency)
    if val is None:
        return math.inf  # can't value a currency you don't hold / haven't priced
    return opt.taxes_usd + opt.extras_usd + opt.points * val / 100.0


def compute_earn(opt: Option, cfg: dict):
    """Value (USD) of points earned back by booking this option, and a description.
    Card earn: best card for the channel (opt.source) on the cash charged.
    Flight earn: miles for flying a revenue ticket on opt.airline."""
    vals = cfg["valuations_cpp"]
    parts, total = [], 0.0

    if opt.synthetic:            # portal/eraser: the card is charged the full fare, then erased
        charged = (opt.covered_cash_usd or 0.0) + opt.extras_usd
        revenue_fare = opt.covered_cash_usd
    elif opt.is_cash():
        charged = float(opt.cash_usd) + opt.extras_usd
        revenue_fare = float(opt.cash_usd)
    else:                        # award: only the taxes/fees hit a card, and awards don't earn miles
        charged = opt.taxes_usd + opt.extras_usd
        revenue_fare = None

    best = None
    for name, card in (cfg.get("cards") or {}).items():
        cur = card.get("earns")
        if cur not in vals:
            continue
        # eraser/portal redemptions require charging the card whose points you're using
        if opt.synthetic and cur != opt.points_currency:
            continue
        rates = card.get("rates", {})
        rate = rates.get(opt.channel or opt.source, rates.get("default", 0))
        v = charged * rate * vals[cur] / 100.0
        if best is None or v > best[0]:
            best = (v, name, rate, cur)
    if best and best[0] > 0:
        v, name, rate, cur = best
        total += v
        parts.append(f"{name} {rate:g}x = {charged * rate:,.0f} {cur.replace('_', ' ')}")

    base = revenue_fare * cfg.get("base_fare_share", 0.88) if revenue_fare else 0.0
    fe = (cfg.get("flight_earn") or {}).get(opt.airline)
    if fe and base and fe.get("currency") in vals:
        miles = base * fe.get("miles_per_usd", 0)
        total += miles * vals[fe["currency"]] / 100.0
        parts.append(f"flying {miles:,.0f} {fe['currency'].replace('_', ' ')}")

    # Elite status credit: from flying a revenue ticket, plus the chosen card's spend.
    status = defaultdict(float)
    se = (cfg.get("status_earn") or {}).get(opt.airline)
    if se and base:
        status[se.get("unit", "status")] += base * se.get("per_usd_base", 0)
    if best:
        cs = (cfg.get("cards") or {}).get(best[1], {}).get("status")
        if cs:
            status[cs.get("unit", "status")] += charged * cs.get("per_usd", 0)
    unit_value = {s.get("unit", "status"): s.get("value_cents", 0)
                  for s in (cfg.get("status_earn") or {}).values()}
    for unit, amt in status.items():
        if amt < 1:
            continue
        total += amt * unit_value.get(unit, 0) / 100.0
        parts.append(f"{amt:,.0f} {unit}")

    return total, " + ".join(parts)


def effective_cost(opt: Option, cfg: dict) -> float:
    g = gross_cost(opt, cfg)
    if g == math.inf:
        return g
    opt.earn_usd, opt.earn_desc = compute_earn(opt, cfg)
    return g - opt.earn_usd


def cheapest_cash(options: list) -> Optional[Option]:
    cash = [o for o in options if o.is_cash()]
    return min(cash, key=lambda o: o.cash_usd + o.extras_usd) if cash else None


def add_synthetic_cash_equivalents(options: list, cfg: dict) -> list:
    """For the cheapest cash fare in this scope, add 'pay with points at fixed
    rate' options (Capital One portal / eraser)."""
    cc = cheapest_cash(options)
    if not cc:
        return options
    extra = []
    for cur, cpp in cfg.get("cash_equivalent_cpp", {}).items():
        if cur not in cfg["currencies"]:
            continue
        pts = round(cc.cash_usd / (cpp / 100.0))
        extra.append(Option(
            source="eraser/portal",
            scope=cc.scope, dates=cc.dates, cabin=cc.cabin, points=pts, points_currency=cur,
            taxes_usd=0.0, extras_usd=cc.extras_usd,
            detail=f"cover the {cc.source} ${cc.cash_usd:,.0f} fare with {cur} @ {cpp:.2f}cpp"
                   + (f" — {cc.detail}" if cc.detail else ""),
            airline=cc.airline, channel=cc.channel or cc.source,
            synthetic=True, covered_cash_usd=float(cc.cash_usd),
        ))
    return options + extra


def score_scope(options: list, cfg: dict) -> list:
    """Score and sort all options within one scope (a trip or a single leg).
    Options on different dates are scored in separate groups so the cpp anchor
    is always the cheapest cash fare on the same dates."""
    groups = defaultdict(list)
    for o in options:
        groups[o.dates].append(o)
    scored = []
    for grp in groups.values():
        scored.extend(_score_group(grp, cfg))
    scored.sort(key=lambda o: o.effective_usd)
    return scored


def _score_group(options: list, cfg: dict) -> list:
    options = add_synthetic_cash_equivalents(options, cfg)

    # drop points options in a currency we don't hold
    scored = [o for o in options
              if not (o.is_points() and o.points_currency not in cfg["currencies"])]
    for o in scored:
        o.effective_usd = effective_cost(o, cfg)

    # cpp anchor: the best cash option on these dates, net of what it earns back.
    # An award "saves" that net cost, minus its own taxes/extras, plus its own earn.
    cash_net = [o.effective_usd for o in scored if o.is_cash()]
    cash_anchor = min(cash_net) if cash_net else None
    for o in scored:
        if o.is_points() and cash_anchor is not None and o.points:
            o.cpp = (cash_anchor - o.taxes_usd - o.extras_usd + o.earn_usd) / o.points * 100.0
            if o.cpp < cfg["min_acceptable_cpp"] and not o.synthetic:
                o.flags.append(f"low value ({o.cpp:.2f}cpp)")
    return scored


# --------------------------------------------------------------------------- #
# Trip assembly
# --------------------------------------------------------------------------- #

def n_legs(trip: dict) -> int:
    return len(trip.get("legs", [])) or 1


def best_whole_trip(options: list, cfg: dict):
    trip_opts = [o for o in options if o.scope == "trip"]
    if not trip_opts:
        return None, []
    scored = score_scope(trip_opts, cfg)
    if not scored or scored[0].effective_usd == math.inf:
        return None, scored
    return scored[0], scored


def best_per_leg(options: list, cfg: dict, legs: int):
    picks, tables, feasible = [], [], True
    for i in range(legs):
        leg_opts = [o for o in options if o.scope == f"leg:{i}"]
        scored = score_scope(leg_opts, cfg)
        tables.append((i, scored))
        if not scored or scored[0].effective_usd == math.inf:
            feasible = False
            picks.append(None)
        else:
            picks.append(scored[0])
    return (picks if feasible else None), tables


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #

def fmt_opt(o: Option) -> str:
    eff = "—" if o.effective_usd == math.inf else f"${o.effective_usd:,.0f}"
    cpp = f"  ({o.cpp:.2f}cpp)" if o.cpp is not None else ""
    flags = f"  ⚠ {', '.join(o.flags)}" if o.flags else ""
    cab = f" [{o.cabin}]" if o.cabin else ""
    det = f"  — {o.detail}" if o.detail else ""
    earn = (f"\n                   ↳ earns ${o.earn_usd:,.0f} back: {o.earn_desc}"
            if o.earn_desc and (o.earn_usd >= 1 or "MQD" in o.earn_desc) else "")
    return f"  eff {eff:>8}  | {o.label_dated()}{cab}{cpp}{flags}{det}{earn}"


def date_flex_lines(title: str, scored: list) -> list:
    """Best effective cost per distinct date (combo), cheapest first. Empty when
    every option shares one date (or none carry dates)."""
    best = {}
    for o in scored:
        if o.effective_usd == math.inf:
            continue
        if o.dates not in best or o.effective_usd < best[o.dates].effective_usd:
            best[o.dates] = o
    if len(best) < 2:
        return []
    out = [title]
    for d, o in sorted(best.items(), key=lambda kv: kv[1].effective_usd):
        out.append(f"    {d or '(no date)':<24} eff ${o.effective_usd:>8,.0f}  | {o.label()}"
                   + (f"  — {o.detail}" if o.detail else ""))
    return out


def validate(options: list, legs: int) -> list:
    warns = []
    valid_scopes = {"trip"} | {f"leg:{i}" for i in range(legs)}
    for i, o in enumerate(options):
        if o.scope not in valid_scopes:
            warns.append(f"option #{i} has scope {o.scope!r}; expected one of {sorted(valid_scopes)} (ignored)")
        if o.cash_usd is None and o.points is None:
            warns.append(f"option #{i} has neither cash_usd nor points (ignored)")
    return warns


def points_summary(opts) -> str:
    tally = {}
    cash = 0.0
    for o in opts:
        if o is None:
            continue
        if o.is_points():
            tally[o.points_currency] = tally.get(o.points_currency, 0) + (o.points or 0)
            cash += o.taxes_usd + o.extras_usd
        else:
            cash += (o.cash_usd or 0.0) + o.extras_usd
    parts = [f"{v:,} {k.replace('_',' ')}" for k, v in tally.items()]
    pts = " + ".join(parts) if parts else "no points"
    return f"{pts}; ${cash:,.0f} cash out of pocket"


def explain_pick(o: Option, scored_list: list, cfg: dict) -> list:
    """Full effective-cost math for one chosen option, plus the margin over the
    next best alternative in the same scope."""
    lines = []
    same_day_cash = [x.effective_usd for x in scored_list if x.dates == o.dates and x.is_cash()]
    anchor_cash = min(same_day_cash) if same_day_cash else None   # net of earn-back

    earn_line = (f"      − ${o.earn_usd:,.2f} earned back ({o.earn_desc})"
                 if o.earn_desc else None)
    if o.is_cash():
        lines.append(f"      cash fare ${o.cash_usd:,.2f}  (no points)")
        if o.extras_usd:
            lines.append(f"      + ${o.extras_usd:,.2f} extras (bags/seats)")
        if earn_line:
            lines.append(earn_line)
        lines.append(f"      = effective ${o.effective_usd:,.2f}")
    else:
        val = cfg["valuations_cpp"].get(o.points_currency)
        pv = o.points * val / 100.0
        lines.append(f"      {o.points:,} {o.points_currency.replace('_',' ')} "
                     f"× {val:.2f}cpp ÷ 100 = ${pv:,.2f} in point value")
        if o.taxes_usd:
            lines.append(f"      + ${o.taxes_usd:,.2f} taxes/fees")
        if earn_line:
            lines.append(earn_line)
        lines.append(f"      = effective ${o.effective_usd:,.2f}")
        if anchor_cash is not None and o.points:
            cpp = o.cpp if o.cpp is not None else (anchor_cash - o.taxes_usd) / o.points * 100.0
            floor = cfg["min_acceptable_cpp"]
            verdict = "above your floor" if cpp >= floor else "BELOW your floor — cash is likely better"
            lines.append(f"      value check: (${anchor_cash:,.0f} best net cash − ${o.taxes_usd:,.0f} tax"
                         f" + ${o.earn_usd:,.0f} earn) ÷ {o.points:,} = {cpp:.2f}cpp"
                         f"  (floor {floor:.2f}cpp → {verdict})")

    runner_up = next((x for x in scored_list
                      if x is not o and x.effective_usd != math.inf), None)
    if runner_up:
        margin = runner_up.effective_usd - o.effective_usd
        lines.append(f"      beat next best — {runner_up.label()} "
                     f"(${runner_up.effective_usd:,.2f}) — by ${margin:,.2f}")
    return lines


def run(trip: dict, options: list, cfg: dict, explain: bool = False) -> dict:
    legs = n_legs(trip)
    lines = []
    lines.append("=" * 72)
    route = " / ".join(f"{l.get('from','?')}→{l.get('to','?')}" for l in trip.get("legs", []))
    lines.append(f"TRIP: {trip.get('type','?')}  {route}")
    lines.append("=" * 72)

    for w in validate(options, legs):
        lines.append(f"  ! {w}")
    options = [o for o in options if o.cash_usd is not None or o.points is not None]
    options = expand_programs(options, cfg)

    whole, whole_table = best_whole_trip(options, cfg)
    per_leg, leg_tables = best_per_leg(options, cfg, legs)

    if whole_table:
        lines.append("\nWHOLE-TRIP OPTIONS (one booking covers everything):")
        for o in whole_table[:8]:
            lines.append(fmt_opt(o))

    if leg_tables:
        lines.append("\nPER-LEG OPTIONS (mix and match one-ways):")
        for i, scored in leg_tables:
            leg = trip["legs"][i] if i < len(trip.get("legs", [])) else {}
            lines.append(f" Leg {i}: {leg.get('from','?')}→{leg.get('to','?')}")
            for o in scored[:6]:
                lines.append(fmt_opt(o))

    flex = date_flex_lines("\nDATE FLEX — whole trip, best per date combo:", whole_table)
    for i, scored in leg_tables:
        leg = trip["legs"][i] if i < len(trip.get("legs", [])) else {}
        flex += date_flex_lines(f"\nDATE FLEX — leg {i} {leg.get('from','?')}→{leg.get('to','?')}, best per date:",
                                scored)
    lines.extend(flex)

    # decide
    whole_cost = whole.effective_usd if whole else math.inf
    leg_cost = sum(p.effective_usd for p in per_leg) if per_leg else math.inf

    lines.append("\n" + "-" * 72)
    lines.append("RECOMMENDATION")
    lines.append("-" * 72)

    result = {"trip": trip, "recommendation": None}

    if whole_cost == math.inf and leg_cost == math.inf:
        lines.append("No bookable options found (check the currencies in your config "
                     "and that the scrape returned prices).")
    elif leg_cost < whole_cost:
        lines.append(f"Book as separate one-ways  —  effective ${leg_cost:,.0f}")
        for i, p in enumerate(per_leg):
            leg = trip["legs"][i]
            lines.append(f"  Leg {i} {leg.get('from','?')}→{leg.get('to','?')}: {p.label_dated()}"
                         + (f"  ({p.cpp:.2f}cpp)" if p.cpp else ""))
            if explain:
                scored_for_leg = next((s for j, s in leg_tables if j == i), [])
                lines.extend(explain_pick(p, scored_for_leg, cfg))
        lines.append(f"  → {points_summary(per_leg)}")
        if whole_cost != math.inf:
            lines.append(f"  (a single whole-trip booking would cost ${whole_cost:,.0f} effective)")
        result["recommendation"] = {
            "strategy": "per_leg",
            "effective_usd": round(leg_cost),
            "legs": [p.label_dated() for p in per_leg],
            "summary": points_summary(per_leg),
        }
    else:
        lines.append(f"Book as one itinerary  —  effective ${whole_cost:,.0f}")
        lines.append(f"  {whole.label_dated()}" + (f"  ({whole.cpp:.2f}cpp)" if whole.cpp else ""))
        if explain:
            lines.extend(explain_pick(whole, whole_table, cfg))
        lines.append(f"  → {points_summary([whole])}")
        if leg_cost != math.inf:
            lines.append(f"  (splitting into one-ways would cost ${leg_cost:,.0f} effective)")
        result["recommendation"] = {
            "strategy": "whole_trip",
            "effective_usd": round(whole_cost),
            "option": whole.label_dated(),
            "summary": points_summary([whole]),
        }

    lines.append("\nNote: 'effective $' = cash + taxes + points×your-valuation − value of points "
                 "earned back (card + flying, and status if valued). Valuations, cards and earn "
                 "rates are set in config.json and drive this ranking — tune them.")

    report = "\n".join(lines)
    result["report"] = report
    return result


def main():
    ap = argparse.ArgumentParser(description="Weigh money vs points and recommend the best booking.")
    ap.add_argument("--input", required=True, help="gathered.json from the scrape step")
    ap.add_argument("--config", default=None, help="config.json (defaults to ./config.json, then config.example.json, then built-in)")
    ap.add_argument("--out", default=None, help="optional path to write result JSON")
    ap.add_argument("--explain", action="store_true",
                    help="show the full effective-cost math for the recommended option(s)")
    args = ap.parse_args()

    cfg_path = args.config
    if cfg_path is None:
        root = os.path.join(os.path.dirname(__file__), "..")
        for cand in ("config.json", os.path.join(root, "config.json"),
                     os.path.join(root, "config.example.json")):
            if os.path.exists(cand):
                cfg_path = cand
                break
    cfg = load_config(cfg_path)

    with open(args.input) as f:
        data = json.load(f)
    trip = data.get("trip", {"type": "roundtrip", "legs": []})
    options = parse_options(data.get("options", []))

    result = run(trip, options, cfg, explain=args.explain)
    print(result["report"])

    if args.out:
        with open(args.out, "w") as f:
            json.dump({k: v for k, v in result.items() if k != "report"}, f, indent=2)
        print(f"\n[wrote {args.out}]")


if __name__ == "__main__":
    main()
