#!/usr/bin/env python3
"""Feasibility of independent CT monitoring for a small operator (objective O5).

Combines three inputs, all committed to the repository:

  1. Ecosystem growth: Cloudflare Radar's 7-day average growth rate for every
     CT log that can accept certificates issued on the pull date
     (runs/growth-*/radar-logs.tsv, written by scripts/radar-growth.py).
     Entries per day = 24 x sum over logs of entries/hour.
  2. Bytes per entry for each read path, from E0 (runs/e0-*.json):
     overall and the per-block minimum/maximum (the sample's sensitivity to
     the precertificate share).
  3. Client CPU per million entries for each read path, from C1
     (runs/analysis/results.json, LAN medians; LAN avoids network-emulation
     work being charged to the client process).

and compares the daily totals with an explicit operator budget:

  * Cloud: one 2 vCPU / 4 GB droplet (the C1 client size). Inbound transfer
    is not billed, so the limits are CPU and sustained link rate.
  * Home: the spare part of a 1.2 TB/month residential data cap after median
    household use of 491 GB/month (sources in the report).

  python3 analysis/feasibility.py --growth runs/growth-<date> \\
      --e0 runs/e0-20261121.json --c1 runs/analysis/results.json --out runs/analysis

Writes <out>/feasibility.md and <out>/feasibility.json. Standard library only.
"""
import argparse, csv, datetime as dt, json, os, sys

ARMS = ["tiles", "legacy-gzip", "legacy-identity"]

BUDGET = {
    "cloud_vcpus": 2,                       # C1 client droplet size
    "home_cap_gb_month": 1200,              # residential cap
    "home_median_use_gb_month": 491,        # median household use
}


def growth(dirpath):
    """Per-log growth rates from radar-logs.tsv; logs without a rate are returned as missing."""
    with open(os.path.join(dirpath, "radar-logs.tsv")) as f:
        rows_in = list(csv.DictReader(f, delimiter="\t"))
    rows, missing = [], []
    for r in rows_in:
        if r["avg_entries_per_hour"] in ("", None):
            missing.append(r["slug"])
            continue
        rows.append({"log": r["slug"], "api": r["api"], "operator": r["operator"],
                     "per_hour": float(r["avg_entries_per_hour"])})
    meta_path = os.path.join(dirpath, "radar-meta.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    return rows, missing, meta


def per_entry_bytes(e0):
    t = e0["total"]
    n = t["entries"]
    overall = {
        "tiles": t["tile_served_bytes"] / n,                     # steady state: issuers already cached
        "tiles_with_issuers": (t["tile_served_bytes"] + t["issuer_served_bytes"]) / n,
        "legacy-gzip": t["legacy_gzip_served_bytes"] / n,
        "legacy-identity": t["legacy_json_bytes"] / n,
    }
    blocks = []
    for b in e0["blocks"]:
        z = b["sizes"]; m = z["entries"]
        blocks.append({"tiles": z["tile_served_bytes"] / m,
                       "legacy-gzip": z["legacy_gzip_served_bytes"] / m,
                       "legacy-identity": z["legacy_json_bytes"] / m})
    rng = {a: (min(x[a] for x in blocks), max(x[a] for x in blocks)) for a in ARMS}
    return overall, rng


def figure(res, spare, per_day, path):
    """Report figure: daily download per read path vs. the home budget."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("WARNING: matplotlib not installed; feasibility.png was NOT written "
              "(pip install matplotlib, then rerun)", file=sys.stderr)
        return
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"], "font.size": 8})
    col = {"tiles": "#E07A2E", "legacy-gzip": "#2F5FA8", "legacy-identity": "#8C96A6"}
    order = ["legacy-identity", "legacy-gzip", "tiles"]
    fig, ax = plt.subplots(figsize=(3.4, 1.7))
    for y, arm in enumerate(order):
        r = res[arm]
        lo, hi = r["gb_per_day_range"]
        ax.barh(y, r["gb_per_day"], height=0.6, color=col[arm], edgecolor="white", linewidth=0.8)
        ax.plot([lo, hi], [y, y], color="#14213D", lw=1.0)
        for xv in (lo, hi):
            ax.plot([xv, xv], [y - 0.12, y + 0.12], color="#14213D", lw=1.0)
        ax.text(hi * 1.02 + 5, y, f"{r['gb_per_day']:,.0f} GB/day",
                va="center", fontsize=7.5)
    ax.axvline(spare, color="#B0521A", lw=1.0, ls="--")
    ax.text(spare * 1.05, 2.45, f"home budget {spare:.0f} GB/day", color="#B0521A", fontsize=7, va="bottom")
    ax.set_yticks(range(len(order)))
    ax.set_yticklabels(order)
    ax.set_xlabel(f"Download per day for all active logs ({per_day/1e6:,.0f} M entries/day)")
    xmax = max(res[a]["gb_per_day_range"][1] for a in order)
    ax.set_xlim(0, xmax * 1.35)
    ax.set_ylim(-0.5, 2.9)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="x", lw=0.4, color="#DDDDDD")
    ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--growth", required=True)
    ap.add_argument("--e0", required=True)
    ap.add_argument("--c1", required=True, help="runs/analysis/results.json from analyze.py")
    ap.add_argument("--out", default="runs/analysis")
    a = ap.parse_args()

    logs, missing, meta = growth(a.growth)
    per_day = sum(r["per_hour"] for r in logs) * 24
    e0 = json.load(open(a.e0))
    bpe, bpe_rng = per_entry_bytes(e0)
    c1 = json.load(open(a.c1))
    cpu = {arm: c1["c1"]["cpu_per_million"][f"lan|{arm}"]["client"] for arm in ARMS}

    cap_spare_gb_day = (BUDGET["home_cap_gb_month"] - BUDGET["home_median_use_gb_month"]) / 30.0
    res = {}
    for arm in ARMS:
        gb = per_day * bpe[arm] / 1e9
        lo, hi = (per_day * x / 1e9 for x in bpe_rng[arm])
        mbit = gb * 8e3 / 86400
        cpu_s = per_day / 1e6 * cpu[arm]
        res[arm] = {
            "bytes_per_entry": bpe[arm], "bytes_per_entry_range": bpe_rng[arm],
            "gb_per_day": gb, "gb_per_day_range": [lo, hi],
            "tb_per_month": gb * 30 / 1000,
            "avg_mbit_s": mbit,
            "client_cpu_s_per_million": cpu[arm],
            "client_cpu_hours_per_day": cpu_s / 3600,
            "avg_cores": cpu_s / 86400,
            "share_of_cloud_vcpus": cpu_s / 86400 / BUDGET["cloud_vcpus"],
            "share_of_home_spare_cap": gb / cap_spare_gb_day,
        }

    md = ["# Feasibility of independent CT monitoring (O5)\n",
          f"Growth source: Cloudflare Radar, 7-day average entries/hour per log, "
          f"pulled {meta.get('pulled_at_utc', 'unknown')}.",
          f"Active logs with a growth rate: {len(logs)}"
          + (f"; without one: {', '.join(missing)}" if missing else "") + ".",
          *([f"Active logs in Chrome's list not tracked by Radar: "
             f"{', '.join(meta['chrome_log_list']['active_in_chrome_not_in_radar']) or 'none'}."]
            if "chrome_log_list" in meta else []),
          f"**Entries appended per day across these logs: {per_day/1e6:,.1f} million**\n",
          "| Log | API | Entries/hour |", "|---|---|---:|"]
    for r in sorted(logs, key=lambda r: -r["per_hour"]):
        md.append(f"| {r['log']} | {r['api']} | {r['per_hour']:,.0f} |")
    md += ["", f"Budget: cloud = {BUDGET['cloud_vcpus']} vCPU, inbound transfer unbilled; "
           f"home = {BUDGET['home_cap_gb_month']} GB/month cap − {BUDGET['home_median_use_gb_month']} GB/month "
           f"median use = {cap_spare_gb_day:.1f} GB/day spare.\n",
           "| Read path | Bytes/entry (block range) | GB/day (range) | TB/month | Avg Mbit/s | Client CPU h/day | Avg cores (share of 2 vCPU) | Share of home spare cap |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for arm in ARMS:
        r = res[arm]
        md.append(f"| {arm} | {r['bytes_per_entry']:,.0f} ({r['bytes_per_entry_range'][0]:,.0f}–{r['bytes_per_entry_range'][1]:,.0f}) | "
                  f"{r['gb_per_day']:,.0f} ({r['gb_per_day_range'][0]:,.0f}–{r['gb_per_day_range'][1]:,.0f}) | "
                  f"{r['tb_per_month']:.2f} | {r['avg_mbit_s']:.1f} | {r['client_cpu_hours_per_day']:.2f} | "
                  f"{r['avg_cores']:.3f} ({r['share_of_cloud_vcpus']:.1%}) | {r['share_of_home_spare_cap']:.1f}× |")
    os.makedirs(a.out, exist_ok=True)
    figure(res, cap_spare_gb_day, per_day, os.path.join(a.out, "feasibility.png"))
    open(os.path.join(a.out, "feasibility.md"), "w").write("\n".join(md) + "\n")
    json.dump({"entries_per_day": per_day, "growth_source": meta, "logs": logs, "missing": missing, "budget": BUDGET,
               "home_spare_gb_day": cap_spare_gb_day, "results": res},
              open(os.path.join(a.out, "feasibility.json"), "w"), indent=2)
    print("\n".join(md))


if __name__ == "__main__":
    main()
