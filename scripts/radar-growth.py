#!/usr/bin/env python3
"""Fetch CT log growth rates from Cloudflare Radar (input to analysis/feasibility.py).

For every log Cloudflare's CT monitor tracks, Radar publishes a 7-day average
growth rate ("avgThroughput", entries per hour). This script:

  1. lists all logs:            GET /radar/ct/logs
  2. keeps the *active* ones:   state USABLE or QUALIFIED, and a temporal
     interval that can hold a certificate issued on the pull date
     (endExclusive > pull date and startInclusive <= pull date + max validity)
  3. reads each active log:     GET /radar/ct/logs/{slug}
  4. optionally (--loglist) checks the active set against Chrome's log list,
     so any active Chrome log that Radar does not track is reported.

Output (directory given by --out, default runs/growth-<UTC date>):

  radar-logs.tsv   one row per active log: slug, operator, api, state,
                   start_inclusive, end_exclusive, avg_entries_per_hour,
                   submitted_cert_count, last_update
  radar-meta.json  pull time, filter, API base, counts, Chrome cross-check

Only aggregate per-log statistics are stored; no certificates or log entries.

Needs a Cloudflare API token with Radar read access (free account; the
"Read Cloudflare Radar data" token template works):

  export CLOUDFLARE_API_TOKEN=...
  python3 scripts/radar-growth.py --loglist
  python3 analysis/feasibility.py --growth runs/growth-<date> ...

Standard library only.
"""
import argparse, csv, datetime as dt, json, os, re, sys, time, urllib.error, urllib.request

API = "https://api.cloudflare.com/client/v4"
CHROME_LOG_LIST = "https://www.gstatic.com/ct/log_list/v3/log_list.json"
ACTIVE_STATES = {"USABLE", "QUALIFIED"}
# CA/Browser Forum ballot SC-081: maximum TLS certificate validity is 200 days
# for certificates issued from 2026-03-15 (100 days from 2027-03-15).
DEFAULT_MAX_VALIDITY_DAYS = 200

FIELDS = ["slug", "operator", "api", "state", "start_inclusive", "end_exclusive",
          "avg_entries_per_hour", "submitted_cert_count", "last_update"]


TIMEOUT = 90  # seconds per request; overridden by --timeout
UA = "ct-ingest-csc-786/radar-growth"


def get_json(url, token=None):
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                               "User-Agent": UA})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            body = e.read()[:300].decode(errors="replace")
            raise RuntimeError(f"HTTP {e.code} for {url}: {body}"
                               + (" (check that CLOUDFLARE_API_TOKEN has Radar read access)"
                                  if token and e.code in (401, 403) else ""))
        except (TimeoutError, ConnectionError) as e:   # e.g. server accepted but never answered
            if attempt < 3:
                print(f"  {type(e).__name__} on {url}; retrying ({attempt + 1}/3)", file=sys.stderr)
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"no response from {url} after 4 tries ({type(e).__name__}: {e})")
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"cannot reach {url}: {e.reason}"
                               + (" (macOS python.org Python: run 'Install Certificates.command')"
                                  if "CERTIFICATE" in str(e.reason).upper() else ""))


def ts(s):
    """Parse an RFC 3339 timestamp into an aware datetime (works on Python 3.8+)."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?$", s.strip())
    if not m:
        raise ValueError(f"unrecognized timestamp {s!r}")
    base, frac, tz = m.groups()
    tz = "+00:00" if tz in (None, "Z") else (tz if ":" in tz else tz[:3] + ":" + tz[3:])
    return dt.datetime.fromisoformat(f"{base}.{(frac or '0')[:6].ljust(6, '0')}{tz}")


def list_logs(base, token, page=10):
    """List all logs. Radar answers some pages with HTTP 500, so a failing page is
    re-read one log at a time and any single offset that still fails is skipped
    (returned in `skipped`; --loglist then looks those logs up another way)."""
    def fetch(offset, limit):
        r = get_json(f"{base}/radar/ct/logs?format=JSON&limit={limit}&offset={offset}", token)
        return r["result"]["certificateLogs"]

    logs, skipped, offset = [], [], 0
    while True:
        try:
            batch = fetch(offset, page)
        except RuntimeError as e:
            if page == 1:
                raise
            print(f"  page at offset {offset} failed ({str(e)[:60]}...); reading it one log at a time",
                  file=sys.stderr)
            batch = []
            for i in range(offset, offset + page):
                try:
                    one = fetch(i, 1)
                except RuntimeError:
                    skipped.append(i)
                    print(f"  offset {i}: skipped (Radar error)", file=sys.stderr)
                    continue
                if not one:
                    break
                batch += one
            logs += batch
            if len(batch) + sum(1 for i in skipped if offset <= i < offset + page) < page:
                return logs, skipped
            offset += page
            continue
        print(f"  listed {offset + len(batch)} logs", file=sys.stderr)
        logs += batch
        if len(batch) < page:
            return logs, skipped
        offset += page


def slug_guess(description):
    """Radar slugs look like the log's short name in lower case ('Google 'Argon2026h2' log' -> argon2026h2)."""
    names = re.findall(r"[A-Za-z]+\d{4}[A-Za-z0-9]*", description or "")
    return names[-1].lower() if names else None


def is_active(log, now, max_validity):
    if (log.get("state") or "").upper() not in ACTIVE_STATES:   # some logs have state null
        return False
    start, end = log.get("startInclusive"), log.get("endExclusive")
    if not start or not end:          # no temporal interval: accepts any expiry
        return True
    return ts(end) > now and ts(start) <= now + max_validity


def norm_url(u):
    u = (u or "").strip().lower()
    for p in ("https://", "http://"):
        if u.startswith(p):
            u = u[len(p):]
    return u.rstrip("/")


def chrome_active(now, max_validity, url=CHROME_LOG_LIST):
    """Active logs in Chrome's list, as {normalized url: description}."""
    ll = get_json(url)
    out = {}
    for op in ll["operators"]:
        for kind in ("logs", "tiled_logs"):
            for lg in op.get(kind, []):
                state = next(iter(lg.get("state", {})), "")
                if state.upper() not in ACTIVE_STATES:
                    continue
                ti = lg.get("temporal_interval")
                if ti and not (ts(ti["end_exclusive"]) > now and ts(ti["start_inclusive"]) <= now + max_validity):
                    continue
                urls = [lg.get(k) for k in ("url", "submission_url", "monitoring_url") if lg.get(k)]
                out[tuple(norm_url(u) for u in urls)] = lg.get("description", urls[0])
    return ll.get("version"), ll.get("log_list_timestamp"), out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="output directory (default runs/growth-<UTC date>)")
    ap.add_argument("--max-validity-days", type=int, default=DEFAULT_MAX_VALIDITY_DAYS)
    ap.add_argument("--loglist", action="store_true",
                    help="cross-check the active set against Chrome's log list")
    ap.add_argument("--timeout", type=int, default=TIMEOUT, help="seconds per request (default %(default)s)")
    ap.add_argument("--page-size", type=int, default=10, help="logs per list request (default %(default)s)")
    ap.add_argument("--api-base", default=API, help=argparse.SUPPRESS)  # for testing
    ap.add_argument("--loglist-url", default=CHROME_LOG_LIST, help=argparse.SUPPRESS)
    a = ap.parse_args()

    globals()["TIMEOUT"] = a.timeout
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        sys.exit("Set CLOUDFLARE_API_TOKEN (a Cloudflare API token with Radar read access).")

    now = dt.datetime.now(dt.timezone.utc)
    maxv = dt.timedelta(days=a.max_validity_days)
    out = a.out or f"runs/growth-{now:%Y%m%d}"

    try:
        all_logs, skipped = list_logs(a.api_base, token, a.page_size)
    except RuntimeError as e:
        sys.exit(str(e))
    active = sorted((l for l in all_logs if is_active(l, now, maxv)), key=lambda l: l.get("slug") or "")
    print(f"Radar lists {len(all_logs)} logs; {len(active)} active on {now:%Y-%m-%d}.", file=sys.stderr)

    def detail(slug):
        d = get_json(f"{a.api_base}/radar/ct/logs/{slug}?format=JSON", token)["result"]["certificateLog"]
        time.sleep(0.2)
        return {
            "slug": d["slug"], "operator": d.get("operator") or "", "api": d.get("api") or "",
            "state": d.get("state") or "", "start_inclusive": d.get("startInclusive") or "",
            "end_exclusive": d.get("endExclusive") or "",
            "avg_entries_per_hour": "" if d.get("avgThroughput") is None else d["avgThroughput"],
            "submitted_cert_count": d.get("submittedCertCount") or "",
            "last_update": d.get("lastUpdate") or "",
            "_url": d.get("url") or "",
        }

    rows = []
    for l in active:
        try:
            r = detail(l["slug"])
        except RuntimeError as e:
            sys.exit(str(e))
        r["_url"] = r["_url"] or l.get("url", "")
        rows.append(r)

    meta = {
        "source": "Cloudflare Radar CT API (avgThroughput = 7-day average entries/hour)",
        "api_base": a.api_base,
        "pulled_at_utc": now.isoformat(timespec="seconds"),
        "filter": {"states": sorted(ACTIVE_STATES), "max_validity_days": a.max_validity_days,
                   "rule": "endExclusive > pull time and startInclusive <= pull time + max validity"},
        "radar_logs_listed": len(all_logs),
        "radar_list_offsets_skipped": skipped,
        "active_logs": len(rows),
        "missing_growth_rate": [r["slug"] for r in rows if r["avg_entries_per_hour"] in ("", None)],
    }

    if a.loglist:
        try:
            version, stamp, chrome = chrome_active(now, maxv, a.loglist_url)
            radar_urls = {norm_url(r["_url"]) for r in rows}
            recovered = []
            for urls, desc in chrome.items():
                if radar_urls & set(urls):
                    continue
                guess = slug_guess(desc)
                if not guess or guess in {r["slug"] for r in rows}:
                    continue
                try:
                    r = detail(guess)
                except RuntimeError:
                    continue
                if is_active({"state": r["state"], "startInclusive": r["start_inclusive"],
                              "endExclusive": r["end_exclusive"]}, now, maxv):
                    rows.append(r)
                    recovered.append(r["slug"])
                    radar_urls.add(norm_url(r["_url"]))
                    radar_urls.update(u for u in urls)  # matched via slug
            rows.sort(key=lambda r: r["slug"])
            if recovered:
                print(f"Recovered from Chrome's list by slug: {', '.join(recovered)}", file=sys.stderr)
            meta["active_logs"] = len(rows)
            meta["recovered_via_chrome_list"] = recovered
            meta["missing_growth_rate"] = [r["slug"] for r in rows if r["avg_entries_per_hour"] in ("", None)]
            not_in_radar = sorted(desc for urls, desc in chrome.items() if not radar_urls & set(urls))
            chrome_urls = set().union(*chrome.keys()) if chrome else set()
            not_in_chrome = sorted(r["slug"] for r in rows if norm_url(r["_url"]) not in chrome_urls)
            meta["chrome_log_list"] = {"version": version, "timestamp": stamp,
                                       "active_logs": len(chrome),
                                       "active_in_chrome_not_in_radar": not_in_radar,
                                       "active_in_radar_not_matched_in_chrome": not_in_chrome}
            print(f"Chrome log list {version}: {len(chrome)} active; not tracked by Radar: "
                  f"{', '.join(not_in_radar) or 'none'}", file=sys.stderr)
            if not_in_chrome:
                print(f"Radar logs whose URL did not match Chrome's list (check by hand): "
                      f"{', '.join(not_in_chrome)}", file=sys.stderr)
        except Exception as e:  # the cross-check is optional: keep the Radar data
            meta["chrome_log_list"] = {"error": f"{type(e).__name__}: {e}"}
            print(f"Chrome log list cross-check failed: {type(e).__name__}: {e}", file=sys.stderr)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "radar-logs.tsv"), "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(out, "radar-meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    total = sum(float(r["avg_entries_per_hour"] or 0) for r in rows)
    print(f"Wrote {out}/radar-logs.tsv ({len(rows)} logs, {total * 24 / 1e6:,.1f} M entries/day).",
          file=sys.stderr)
    if skipped and not a.loglist:
        print(f"Radar's list failed at offsets {skipped}; rerun with --loglist to look those logs up "
              "through Chrome's log list.", file=sys.stderr)
    if meta["missing_growth_rate"]:
        print(f"No growth rate for: {', '.join(meta['missing_growth_rate'])}", file=sys.stderr)


if __name__ == "__main__":
    main()
