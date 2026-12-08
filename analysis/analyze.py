#!/usr/bin/env python3
"""Turns the raw E0 and C1 results into the tables and figures in the report.
Standard library only (matplotlib for figures).

  python3 analysis/analyze.py --e0 runs/e0-20261121.json --c1 runs/c1-20261121-0520 --out runs/analysis

Writes <out>/results.md (every table), <out>/results.json (the same numbers),
and the figures, including c1-summary.png (report Figure 2).

How the C1 statistics work, in plain terms:
  * Pairs. In each "unit" the same block is read through every arm under the
    same network and cache conditions, so arms are compared pair by pair.
  * Paired ratio. For each pair: tiles' cost / legacy-gzip's cost. Below 1
    means tiles was cheaper. We report the median of the 10 ratios per cell.
  * Bootstrap 95% CI. Draw 10 ratios at random (with replacement) from the 10
    we measured, take their median, repeat 10,000 times; the middle 95% of
    those medians is the interval. It shows how much the median could move
    if we had gotten a slightly different set of trials.
  * Wilcoxon signed-rank test. Asks whether the ratios fall consistently on
    one side of 1, more than chance would allow. With 10 pairs, all 10 on the
    same side gives the smallest possible p-value, 0.002.
"""
import argparse, glob, json, math, os, random, statistics
from collections import defaultdict

BOOT = 10_000
RNG_SEED = 786

# ---------------------------------------------------------------- statistics

def wilcoxon_exact(x):
    """Two-sided exact Wilcoxon signed-rank p-value for H0: median(x) = 0.
    Zeros dropped; ties get average ranks (exact enumeration over doubled
    ranks keeps it exact for tied data). Returns (W+, n, p)."""
    x = [v for v in x if v != 0]
    n = len(x)
    if n == 0:
        return (0.0, 0, 1.0)
    order = sorted(range(n), key=lambda i: abs(x[i]))
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(x[order[j + 1]]) == abs(x[order[i]]):
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j + 2) / 2
        i = j + 1
    r2 = [int(round(2 * r)) for r in ranks]          # integer doubled ranks
    wplus2 = sum(r2[i] for i in range(n) if x[i] > 0)
    total = sum(r2)
    counts = defaultdict(int)
    counts[0] = 1
    for r in r2:                                      # distribution of sum of random subset
        nxt = defaultdict(int)
        for s, c in counts.items():
            nxt[s] += c
            nxt[s + r] += c
        counts = nxt
    allc = 2 ** n
    mean2 = total / 2
    dev = abs(wplus2 - mean2)
    tail = sum(c for s, c in counts.items() if abs(s - mean2) >= dev - 1e-9)
    return (wplus2 / 2, n, min(1.0, tail / allc))


def boot_median_ci(xs, seed=RNG_SEED, b=BOOT):
    if len(xs) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    meds = sorted(statistics.median(rng.choices(xs, k=len(xs))) for _ in range(b))
    return (meds[int(0.025 * b)], meds[int(0.975 * b) - 1])


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p
    f = math.floor(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)

# ---------------------------------------------------------------- E0

def e0_section(path):
    d = json.load(open(path))
    t = d["total"]
    n = t["entries"]
    A = t["legacy_json_bytes"]
    Ag = t["legacy_gzip_served_bytes"]
    A6 = t["legacy_gzip_local6_bytes"]
    B = t["legacy_raw_bytes"]
    B6 = t["legacy_binary_gzip6_bytes"]
    C = t["tile_decoded_bytes"] + t["issuer_der_bytes"]
    Cg = t["tile_served_bytes"] + t["issuer_served_bytes"]
    per = lambda x: x / n
    rows = [
        ("A",  "Legacy JSON, uncompressed", A),
        ("A'", "Legacy JSON, gzip as served by the log", Ag),
        ("A6", "Legacy JSON, gzip -6 applied locally", A6),
        ("B",  "Legacy binary (no base64, no JSON)", B),
        ("B6", "Legacy binary, gzip -6 per 1,000 entries", B6),
        ("C",  "Tiles decompressed + each issuer once", C),
        ("C'", "Tiles as served (gzip) + issuers as served", Cg),
    ]
    md = [f"## E0: encoding analysis ({n:,} entries, {t['x509']:,} x509 / {t['precert']:,} precert)\n",
          "| Rep. | Representation | Total MB | Bytes/entry | vs. A' | Relative to tiles as served (C') |",
          "|---|---|---:|---:|---:|---:|"]
    for k, name, v in rows:
        md.append(f"| {k} | {name} | {v/1e6:,.1f} | {per(v):,.0f} | {v/Ag:.3f} | {v/Cg:.2f}× |")
    chain_legacy = t["legacy_extra_chain_bytes"]
    chain_tiles = t["tile_fingerprint_bytes"] + t["issuer_der_bytes"]
    dec = [
        ("Base64 overhead (A − B, part)", t["legacy_base64_overhead_bytes"]),
        ("JSON framing (A − B, part)", t["legacy_json_framing_bytes"]),
        ("Legacy chain bytes (full DER per entry)", chain_legacy),
        ("Tiles chain bytes (fingerprints + issuers once per block)", chain_tiles),
        ("Leaf/TimestampedEntry bytes, legacy", t["legacy_leaf_input_bytes"]),
        ("TimestampedEntry bytes, tiles", t["tile_timestamped_entry_bytes"]),
    ]
    md += ["", "| Component | MB | Bytes/entry | Share of A |", "|---|---:|---:|---:|"]
    for name, v in dec:
        md.append(f"| {name} | {v/1e6:,.1f} | {per(v):,.0f} | {v/A:.1%} |")
    factors = {
        "total_uncompressed_legacy_over_tiles_served (A/C')": A / Cg,
        "operational_legacy_gzip_over_tiles_served (A'/C')": Ag / Cg,
        "encoding_effect_uncompressed (A/C)": A / C,
        "  of_which_base64_and_json (A/B)": A / B,
        "  of_which_chain_dedup_and_layout (B/C)": B / C,
        "compression_effect_legacy (A/A')": A / Ag,
        "compression_effect_tiles (C/C')": C / Cg,
        "gzip_on_legacy_binary_vs_tiles_served (B6/C')": B6 / Cg,
        "chain_repetition_factor (legacy chain / tiles chain)": chain_legacy / chain_tiles,
    }
    md += ["", "| Factor | Ratio |", "|---|---:|"]
    for k, v in factors.items():
        md.append(f"| {k.strip()} | {v:.2f}× |")
    enc = {"legacy (gzip requested)": t["legacy_gzip_content_encodings"],
           "tiles": t["tile_content_encodings"], "tile gzip layers": t["tile_gzip_layers"]}
    md += ["", "Response encodings actually received: " + "; ".join(f"{k}: {v}" for k, v in enc.items())]
    # Per block: how the operational gap varies with the precertificate share.
    md += ["", "### E0 per block\n",
           "| Block | Entries | Precertificates | Legacy gzip / tiles (A'/C') | Legacy uncompressed / tiles (A/C') | Issuers |",
           "|---:|---:|---:|---:|---:|---:|"]
    per_block = []
    for b in d.get("blocks", []):
        z = b["sizes"]
        cg = z["tile_served_bytes"] + z["issuer_served_bytes"]
        row = {"block": b["block"], "entries": z["entries"], "precert_share": z["precert"] / z["entries"],
               "gzip_over_tiles": z["legacy_gzip_served_bytes"] / cg, "identity_over_tiles": z["legacy_json_bytes"] / cg,
               "issuers": z["issuers"]}
        per_block.append(row)
        md.append(f"| {row['block']} | {row['entries']:,} | {row['precert_share']:.1%} | {row['gzip_over_tiles']:.2f}× | "
                  f"{row['identity_over_tiles']:.2f}× | {row['issuers']} |")
    if per_block:
        lo = min(r["gzip_over_tiles"] for r in per_block); hi = max(r["gzip_over_tiles"] for r in per_block)
        md.append(f"\nRange of A'/C' across blocks: {lo:.2f}× to {hi:.2f}× "
                  f"(as tiles ÷ legacy-gzip: {1/hi:.2f} to {1/lo:.2f}).")
    return "\n".join(md), {"rows": {k: v for k, _, v in rows}, "factors": factors, "entries": n,
                           "encodings": enc, "per_block": per_block}

# ---------------------------------------------------------------- C1

METRICS = [
    ("wall_secs", "Wall time (s)", lambda s: s["wall_secs"]),
    ("wire_mb", "Bytes on wire (MB)", lambda s: s["wire_bytes"] / 1e6),
    ("requests", "Requests", lambda s: s["requests"]),
    ("client_cpu", "Client CPU (s)", lambda s: s["client"]["cpu_user_secs"] + s["client"]["cpu_sys_secs"]),
    ("client_rss_mb", "Client peak RSS (MB)", lambda s: s["client"]["max_rss_kib"] / 1024),
    ("server_cpu", "Server CPU (s)", lambda s: (s.get("server") or {}).get("cpu_secs")),
]


def load_c1(dirs):
    trials, metas = {}, []
    for d in dirs:
        mp = os.path.join(d, "meta.json")
        if os.path.exists(mp):
            metas.append(json.load(open(mp)))
        p = os.path.join(d, "trials.jsonl")
        if not os.path.exists(p):
            continue
        for line in open(p):
            line = line.strip()
            if line:
                s = json.loads(line)
                trials[(d, s.get("trial_id"))] = s       # last line wins (resumed runs)
    return list(trials.values()), metas


def c1_section(dirs):
    trials, metas = load_c1(dirs)
    excluded = defaultdict(int)
    good = []
    for s in trials:
        if not s.get("verified"):
            excluded["not verified"] += 1
        elif (s.get("server") or {}).get("restarted_during_trial"):
            excluded["server restarted during trial"] += 1
        else:
            good.append(s)
    retried = sum(1 for s in good if s.get("retries", 0) > 0)
    cells = defaultdict(list)
    for s in good:
        m = s["meta"]
        cells[(m["net"], m["cache"], s["arm"])].append(s)

    md = [f"## C1: repeated trials on identical data\n",
          f"Trials: {len(trials)} recorded, {len(good)} analyzed"
          + (f"; excluded: {dict(excluded)}" if excluded else "")
          + (f"; {retried} analyzed trials had ≥1 HTTP retry" if retried else "") + ".",
          ""]
    if metas:
        m = metas[0]
        md.append(f"Block: {good[0]['entries']:,} entries per trial (aligned subtree, root-verified). "
                  f"Concurrency {m['concurrency']}. WAN profile: {m['wan_profile']['delay_each_way']} each way, "
                  f"{m['wan_profile']['rate_each_way']} each way. Server: {m['server'].get('nproc')} vCPU, "
                  f"cache {m['server'].get('cache_mb')} MB. Client: {m['client'].get('nproc')} vCPU.\n" if good else "")

    # Per-cell descriptive table.
    md += ["### Per condition (median [IQR])\n",
           "| Net | Cache | Arm | n | Wall s | MB on wire | Requests | Client CPU s | Client RSS MB | Server CPU s | Steal % (server) |",
           "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    desc = {}
    order_arm = {"legacy-gzip": 0, "tiles": 1, "legacy-identity": 2}
    for key in sorted(cells, key=lambda k: (k[0], k[1], order_arm.get(k[2], 9))):
        ss = cells[key]
        row = {"n": len(ss)}
        cols = []
        for mk, _, f in METRICS:
            vals = [f(s) for s in ss if f(s) is not None]
            row[mk] = {"median": q(vals, .5), "q1": q(vals, .25), "q3": q(vals, .75)} if vals else None
            if mk in ("requests",):
                cols.append(f"{q(vals,.5):,.0f}" if vals else "–")
            else:
                cols.append(f"{q(vals,.5):,.2f} [{q(vals,.25):,.2f}–{q(vals,.75):,.2f}]" if vals else "–")
        steal = [s["server"]["steal_frac"] for s in ss if (s.get("server") or {}).get("steal_frac") is not None]
        row["server_steal_frac_median"] = q(steal, .5) if steal else None
        cols.append(f"{100*q(steal,.5):.1f}" if steal else "–")
        desc["/".join(key)] = row
        md.append(f"| {key[0]} | {key[1]} | {key[2]} | {len(ss)} | " + " | ".join(cols) + " |")

    # Paired ratios.
    units = defaultdict(dict)
    for s in good:
        m = s["meta"]
        units[(m["net"], m["cache"], m["unit"])][s["arm"]] = s
    paired = {}
    md += ["", "### Paired ratios (median of per-unit ratios, 95% bootstrap CI, exact Wilcoxon p)\n",
           "Ratio < 1 means the first arm costs less.\n",
           "| Comparison | Net | Cache | Metric | n | Median ratio | 95% CI | p |",
           "|---|---|---|---|---:|---:|---|---:|"]
    for (a, b, label) in [("tiles", "legacy-gzip", "tiles / legacy-gzip (primary)"),
                          ("legacy-identity", "legacy-gzip", "legacy-identity / legacy-gzip (diagnostic)")]:
        for net in sorted({k[0] for k in units}):
            for cache in sorted({k[1] for k in units}):
                us = [u for k, u in units.items() if k[0] == net and k[1] == cache and a in u and b in u]
                if not us:
                    continue
                for mk, mname, f in METRICS:
                    if mk == "client_rss_mb":
                        continue
                    rs = []
                    for u in us:
                        x, y = f(u[a]), f(u[b])
                        if x is not None and y is not None and x > 0 and y > 0:
                            rs.append(x / y)
                    if len(rs) < 2:
                        continue
                    med = statistics.median(rs)
                    lo, hi = boot_median_ci(rs)
                    _, n, p = wilcoxon_exact([math.log(r) for r in rs])
                    paired[f"{a}/{b}|{net}|{cache}|{mk}"] = {"n": n, "median": med, "ci": [lo, hi], "p": p}
                    md.append(f"| {label} | {net} | {cache} | {mname} | {len(rs)} | {med:.3f} | {lo:.3f}–{hi:.3f} | {p:.3g} |")

    # Network check (measured RTT) and throughput on the wire.
    md += ["", "### Network and throughput\n",
           "| Net | Arm | Median measured RTT (ms) | Median throughput on wire (Mbit/s) |", "|---|---|---:|---:|"]
    netinfo = {}
    for net in sorted({s["meta"]["net"] for s in good}):
        for arm in ["legacy-gzip", "tiles", "legacy-identity"]:
            ss = [s for s in good if s["meta"]["net"] == net and s["arm"] == arm]
            if not ss:
                continue
            rtt = [s["rtt_ms_measured"] for s in ss if s.get("rtt_ms_measured") is not None]
            mbit = [s["wire_bytes"] * 8 / s["wall_secs"] / 1e6 for s in ss]
            netinfo[f"{net}|{arm}"] = {"rtt_ms": q(rtt, .5) if rtt else None, "mbit_s": q(mbit, .5)}
            md.append(f"| {net} | {arm} | {q(rtt,.5):.2f} | {q(mbit,.5):.1f} |" if rtt else f"| {net} | {arm} | – | {q(mbit,.5):.1f} |")

    # Verified throughput (entries per second), both cache states pooled per network.
    md += ["", "### Verified throughput (entries/s; cold and warm pooled)\n",
           "| Net | Arm | Median | Min | Max |", "|---|---|---:|---:|---:|"]
    thr = {}
    for net in sorted({s["meta"]["net"] for s in good}):
        for arm in ["legacy-gzip", "tiles", "legacy-identity"]:
            xs = [s["entries_per_sec"] for s in good if s["meta"]["net"] == net and s["arm"] == arm]
            if xs:
                thr[f"{net}|{arm}"] = {"median": q(xs, .5), "min": min(xs), "max": max(xs)}
                md.append(f"| {net} | {arm} | {q(xs,.5):,.0f} | {min(xs):,.0f} | {max(xs):,.0f} |")

    # CPU per million entries (both cache states pooled per network).
    md += ["", "### CPU seconds per million entries (median; cold and warm pooled)\n",
           "| Net | Arm | Client CPU s / 1M entries | Server CPU s / 1M entries |", "|---|---|---:|---:|"]
    per_m = {}
    for net in sorted({s["meta"]["net"] for s in good}):
        for arm in ["legacy-gzip", "tiles", "legacy-identity"]:
            ss = [s for s in good if s["meta"]["net"] == net and s["arm"] == arm]
            if not ss:
                continue
            c = [(s["client"]["cpu_user_secs"] + s["client"]["cpu_sys_secs"]) / s["entries"] * 1e6 for s in ss]
            sv = [s["server"]["cpu_secs"] / s["entries"] * 1e6 for s in ss if (s.get("server") or {}).get("cpu_secs") is not None]
            per_m[f"{net}|{arm}"] = {"client": q(c, .5), "server": q(sv, .5) if sv else None}
            md.append(f"| {net} | {arm} | {q(c,.5):.1f} | " + (f"{q(sv,.5):.1f} |" if sv else "– |"))

    # Encodings actually received, per arm and request kind.
    enc = defaultdict(lambda: defaultdict(int))
    for s in good:
        for kind, v in s.get("by_kind", {}).items():
            for e, c in v.get("content_encoding_received", {}).items():
                enc[(s["arm"], s["accept_encoding_sent"], kind)][e] += c
    md += ["", "### Response encoding actually received\n", "| Arm | Accept-Encoding sent | Request kind | Content-Encoding received (count) |", "|---|---|---|---|"]
    for k in sorted(enc):
        md.append(f"| {k[0]} | {k[1]} | {k[2]} | " + ", ".join(f"{e}: {c:,}" for e, c in sorted(enc[k].items())) + " |")

    # Server crashes recorded by the runner (log OOM-killed or otherwise down).
    crashes = []
    for d in dirs:
        cp = os.path.join(d, "crashes.jsonl")
        if os.path.exists(cp):
            crashes += [json.loads(l) for l in open(cp) if l.strip()]
    if crashes:
        by = defaultdict(int)
        for c in crashes:
            arm = next((a for a in ("legacy-identity", "legacy-gzip", "tiles") if c["trial_id"].endswith(a)), "?")
            prev = str((c.get("recover") or {}).get("previous", "")) if isinstance(c.get("recover"), dict) else ""
            by[(arm, c["phase"], "oom=true" in prev)] += 1
        md += ["", f"### Log crashes during the campaign ({len(crashes)})\n",
               "| Arm | Phase | OOM-killed | Count |", "|---|---|---|---:|"]
        for (arm, ph, oom), n in sorted(by.items()):
            md.append(f"| {arm} | {ph} | {'yes' if oom else 'no/unknown'} | {n} |")

    return "\n".join(md), {"descriptive": desc, "paired": paired, "excluded": dict(excluded), "crashes": crashes,
                           "network": netinfo, "cpu_per_million": per_m, "throughput": thr,
                           "encodings": {"|".join(k): dict(v) for k, v in enc.items()}}, cells, units


def figures(cells, units, out):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []
    files = []
    colors = {"legacy-gzip": "#2F5FA8", "tiles": "#E07A2E", "legacy-identity": "#9AA4B2"}
    conds = sorted({(k[0], k[1]) for k in cells})
    arms = [a for a in ["legacy-gzip", "tiles", "legacy-identity"] if any(k[2] == a for k in cells)]
    for mk, mname, f in [m for m in METRICS if m[0] in ("wall_secs", "wire_mb", "client_cpu", "server_cpu")]:
        fig, ax = plt.subplots(figsize=(8, 4))
        w = 0.8 / max(1, len(arms))
        for i, a in enumerate(arms):
            data = [[f(s) for s in cells.get((n, c, a), []) if f(s) is not None] for n, c in conds]
            pos = [j + (i - (len(arms) - 1) / 2) * w for j in range(len(conds))]
            bp = ax.boxplot([d if d else [float("nan")] for d in data], positions=pos, widths=w * 0.9,
                            patch_artist=True, showfliers=True)
            for box in bp["boxes"]:
                box.set_facecolor(colors.get(a, "#888")); box.set_alpha(0.85)
            ax.plot([], [], color=colors.get(a, "#888"), lw=8, label=a)
        ax.set_xticks(range(len(conds)))
        ax.set_xticklabels([f"{n} / {c}" for n, c in conds])
        ax.set_ylabel(mname)
        ax.set_ylim(bottom=0)
        ax.legend(frameon=False, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
        fig.tight_layout()
        p = os.path.join(out, f"c1-{mk}.png")
        fig.savefig(p, dpi=200)
        plt.close(fig)
        files.append(p)
    return files


def e0_figure(e0_path, out):
    """Report figure: E0 bytes per entry for each representation."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    t = json.load(open(e0_path))["total"]
    n = t["entries"]
    rows = [  # (label, bytes/entry, api, compressed)
        ("A  RFC 6962 JSON", t["legacy_json_bytes"] / n, "legacy", False),
        ("B  RFC 6962 binary", t["legacy_raw_bytes"] / n, "legacy", False),
        ("C  Tiles + issuers", (t["tile_decoded_bytes"] + t["issuer_der_bytes"]) / n, "tiles", False),
        ("A′ RFC 6962 JSON, gzip", t["legacy_gzip_served_bytes"] / n, "legacy", True),
        ("B′ RFC 6962 binary, gzip", t["legacy_binary_gzip6_bytes"] / n, "legacy", True),
        ("C′ Tiles + issuers, gzip", (t["tile_served_bytes"] + t["issuer_served_bytes"]) / n, "tiles", True),
    ]
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"], "font.size": 8})
    col = {"legacy": "#2F5FA8", "tiles": "#E07A2E"}
    fig, ax = plt.subplots(figsize=(3.4, 2.1))
    y = list(range(len(rows)))[::-1]
    for yi, (lab, v, api, comp) in zip(y, rows):
        ax.barh(yi, v, height=0.62, color=col[api], hatch=None if comp else "////",
                edgecolor="white", linewidth=0.8)
        ax.text(v + 60, yi, f"{v:,.0f}", va="center", fontsize=7.5)
    ax.set_yticks(y)
    ax.set_yticklabels([r[0] for r in rows])
    ax.set_xlabel("Bytes per entry")
    ax.set_xlim(0, 6200)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="x", lw=0.4, color="#DDDDDD")
    ax.set_axisbelow(True)
    ax.axhline(2.5, color="#888888", lw=0.6, ls=":")
    ax.text(6150, 2.62, "uncompressed (hatched)", ha="right", va="bottom", fontsize=7, color="#555555")
    ax.text(6150, 2.38, "compressed (gzip)", ha="right", va="top", fontsize=7, color="#555555")
    fig.tight_layout()
    p = os.path.join(out, "e0-bytes.png")
    fig.savefig(p, dpi=300)
    plt.close(fig)
    return p


def summary_figure(cells, out, column=False):
    """Report figure: wall time, client CPU and server CPU, one box per arm
    per condition (each box = the 10 trials of that cell). column=True stacks
    the panels for a two-column paper (c1-summary-column.png)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Arial", "Liberation Sans", "DejaVu Sans"], "font.size": 8.5})
    conds = [("lan", "cold"), ("lan", "warm"), ("wan", "cold"), ("wan", "warm")]
    arms = ["legacy-gzip", "tiles", "legacy-identity"]
    col = {"legacy-gzip": "#2F5FA8", "tiles": "#E07A2E", "legacy-identity": "#B8BFCA"}
    mets = [("Wall time (s)", lambda t: t["wall_secs"]),
            ("Client CPU (s)", lambda t: t["client"]["cpu_user_secs"] + t["client"]["cpu_sys_secs"]),
            ("Server CPU (s)", lambda t: (t.get("server") or {}).get("cpu_secs"))]
    if column:
        plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"], "font.size": 8})
        fig, axs = plt.subplots(3, 1, figsize=(3.4, 4.6), sharex=True)
    else:
        fig, axs = plt.subplots(1, 3, figsize=(7.2, 2.5))
    w = 0.26
    for ax, (name, f) in zip(axs, mets):
        for i, a in enumerate(arms):
            data = [[f(t) for t in cells.get((n, c, a), []) if f(t) is not None] or [float("nan")] for n, c in conds]
            pos = [j + (i - 1) * w for j in range(len(conds))]
            bp = ax.boxplot(data, positions=pos, widths=w * 0.85, patch_artist=True,
                            medianprops={"color": "#14213D", "lw": 1.2}, flierprops={"markersize": 2.5},
                            whiskerprops={"lw": 0.8}, capprops={"lw": 0.8}, boxprops={"lw": 0.6})
            for b in bp["boxes"]:
                b.set_facecolor(col[a])
                if column:
                    b.set_edgecolor(col[a])
            if column:
                for m in bp["medians"]:
                    m.set_color("#14213D"); m.set_linewidth(0.7)
                for k in ("whiskers", "caps"):
                    for l in bp[k]:
                        l.set_color(col[a]); l.set_linewidth(1.0)
                for fl in bp["fliers"]:
                    fl.set_markeredgecolor(col[a])
        ax.set_xticks(range(len(conds)))
        ax.set_xticklabels([f"{n.upper()}\n{c}" for n, c in conds])
        if column:
            ax.set_ylabel(name, fontsize=8)
        else:
            ax.set_title(name, fontsize=9)
        ax.set_ylim(bottom=0)
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", lw=0.4, color="#DDDDDD")
        ax.set_axisbelow(True)
    h = [plt.Rectangle((0, 0), 1, 1, fc=col[a]) for a in arms]
    fig.legend(h, arms, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 1.0 if column else 1.02))
    fig.tight_layout(rect=(0, 0, 1, 0.96 if column else 0.93))
    p = os.path.join(out, "c1-summary-column.png" if column else "c1-summary.png")
    fig.savefig(p, dpi=300 if column else 250)
    plt.close(fig)
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--e0", help="E0 report JSON")
    ap.add_argument("--c1", nargs="*", default=[], help="C1 run directories (globs ok)")
    ap.add_argument("--out", default="runs/analysis")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    md, js = ["# Results\n"], {}
    if a.e0:
        t, j = e0_section(a.e0)
        md.append(t); js["e0"] = j
        e0_figure(a.e0, a.out)
    dirs = sorted({d for g in a.c1 for d in glob.glob(g) if os.path.isdir(d)})
    if dirs:
        t, j, cells, units = c1_section(dirs)
        md.append(t); js["c1"] = j
        figs = figures(cells, units, a.out)
        sf = summary_figure(cells, a.out)
        if sf:
            figs.append(sf)
        sfc = summary_figure(cells, a.out, column=True)
        if sfc:
            figs.append(sfc)
        if figs:
            md.append("\nFigures: " + ", ".join(os.path.basename(f) for f in figs))
    open(os.path.join(a.out, "results.md"), "w").write("\n\n".join(md) + "\n")
    json.dump(js, open(os.path.join(a.out, "results.json"), "w"), indent=2, default=str)
    print(f"wrote {a.out}/results.md")


if __name__ == "__main__":
    main()
