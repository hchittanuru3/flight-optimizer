#!/usr/bin/env python3
"""
firefox_cookies.py - Export cookies from a Firefox-family browser (Zen, Firefox,
LibreWolf, Waterfox) into Playwright JSON for `browse cookie-import`.

gstack's cookie-import-browser only supports Chromium browsers. Firefox-family
browsers keep cookies in a plain, unencrypted cookies.sqlite, so we read it
directly. This is the Capital One cash fast-path; Delta/point.me need the headed
browser (they fingerprint headless / use token auth). See SKILL.md Step 0.

Usage:
    # export cookies valid for a specific page host, ready to side-load
    python firefox_cookies.py --domain capitalone.com --host travel.capitalone.com --out ck.json

    # then, with browse on that host:
    #   $B goto https://travel.capitalone.com
    #   $B cookie-import ck.json

Notes baked in from experience:
  - The importer ABORTS on the first cookie whose domain doesn't match the
    current page, so --host pre-filters to cookies valid for that exact host.
  - Zen stores `expiry` in MILLISECONDS; Playwright wants seconds (-1 session).
  - sameSite None without secure is rejected; we downgrade it to Lax.
"""

import argparse
import glob
import json
import os
import shutil
import sqlite3
import sys
import tempfile

PROFILE_GLOBS = [
    "~/Library/Application Support/zen/Profiles/*/cookies.sqlite",
    "~/Library/Application Support/Firefox/Profiles/*/cookies.sqlite",
    "~/Library/Application Support/librewolf/Profiles/*/cookies.sqlite",
    "~/Library/Application Support/Waterfox/Profiles/*/cookies.sqlite",
    "~/.mozilla/firefox/*/cookies.sqlite",            # Linux
    "~/.zen/*/cookies.sqlite",                         # Linux Zen
]

SAMESITE = {0: "None", 1: "Lax", 2: "Strict"}


def find_db(explicit):
    if explicit:
        return os.path.expanduser(explicit)
    hits = []
    for pat in PROFILE_GLOBS:
        hits.extend(glob.glob(os.path.expanduser(pat)))
    if not hits:
        sys.exit("No Firefox-family cookies.sqlite found. Pass --db <path>.")
    # newest profile wins
    return max(hits, key=os.path.getmtime)


def norm_expiry(e):
    try:
        e = int(e)
    except (TypeError, ValueError):
        return -1
    if e <= 0:
        return -1
    if e > 1e11:          # milliseconds -> seconds
        e //= 1000
    return min(e, 4102444800)   # cap ~year 2100


def host_matches(cookie_domain, host):
    d = cookie_domain.lstrip(".")
    return host == d or host.endswith("." + d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", required=True,
                    help="registrable domain to export, e.g. capitalone.com")
    ap.add_argument("--host", default=None,
                    help="page host you'll import on (filters to valid cookies), "
                         "e.g. travel.capitalone.com. Defaults to www.<domain>.")
    ap.add_argument("--db", default=None, help="path to cookies.sqlite (auto-detected)")
    ap.add_argument("--out", default=None, help="output JSON (default: stdout)")
    args = ap.parse_args()

    host = args.host or ("www." + args.domain)
    db = find_db(args.db)

    # copy first: the DB is locked while the browser runs
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False).name
    shutil.copy(db, tmp)
    con = sqlite3.connect(tmp)
    rows = con.execute(
        "SELECT name,value,host,path,expiry,isSecure,isHttpOnly,sameSite FROM moz_cookies"
    ).fetchall()

    out = []
    for name, value, chost, path, expiry, sec, http, ss in rows:
        h = chost.lstrip(".")
        if not (h == args.domain or h.endswith("." + args.domain)):
            continue
        if not host_matches(chost, host):
            continue
        secure = bool(sec)
        samesite = SAMESITE.get(ss, "Lax")
        if samesite == "None" and not secure:
            samesite = "Lax"
        out.append({
            "name": name, "value": value, "domain": chost, "path": path or "/",
            "httpOnly": bool(http), "secure": secure, "sameSite": samesite,
            "expires": norm_expiry(expiry),
        })

    os.unlink(tmp)
    blob = json.dumps(out, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(blob)
        print(f"wrote {len(out)} cookies for {host} -> {args.out}", file=sys.stderr)
    else:
        print(blob)


if __name__ == "__main__":
    main()
