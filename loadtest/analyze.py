"""Turn one run's k6 summaries and sampled metrics into a markdown table.

Usage: python loadtest/analyze.py loadtest/results/baseline/explain [mocked_seconds]

Only requests started in each stage's steady window count (phase:hold in explain.js):
from 15 s after the ramp ends until the hold ends. Server metrics are averaged (and
maxed) over the same window. RPS = hold-phase requests / window length.
If mocked_seconds is given, overhead = latency - mocked_seconds (the fixed stub sleeps).
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

RAMP_S = 30
SETTLE_S = 15


def seconds(text):
    return float(text[:-1]) * (60 if text.endswith("m") else 1)


def load_windows(folder, hold_s):
    starts = {}
    for vus, kind, t in csv.reader(open(folder / "stages.csv")):
        if kind == "start":
            # k6 takes a moment to start; this window is therefore slightly early,
            # which only matters for the first sample or two of the window.
            starts[int(vus)] = float(t)
    return {vus: (t + RAMP_S + SETTLE_S, t + RAMP_S + hold_s) for vus, t in starts.items()}


def load_metrics(folder):
    rows = []
    for t, source, metric, value in csv.reader(open(folder / "metrics.csv")):
        rows.append((float(t), source, metric, float(value)))
    return rows


def window_stats(rows, start, end):
    values = defaultdict(list)
    for t, source, metric, value in rows:
        if start <= t <= end:
            values[(source, metric)].append(value)
    return {key: (sum(v) / len(v), max(v), len(v)) for key, v in values.items()}


def pick(stats, name_part, metric):
    for (source, m), value in stats.items():
        if name_part in source and m == metric:
            return value
    return None


def main(folder, mocked=None, hold="3m"):
    folder = Path(folder)
    hold_s = seconds(hold)
    windows = load_windows(folder, hold_s)
    rows = load_metrics(folder)
    window_len = hold_s - SETTLE_S

    header = ["VUs", "requests", "RPS", "p50 s", "p95 s", "p99 s", "max s", "errors %"]
    if mocked is not None:
        header += ["p95 overhead s"]
    header += ["API CPU % avg/max", "API mem MB max", "DB CPU % avg/max", "host CPU % avg/max",
               "steal % max", "k6 CPU % max", "PG conns max", "samples"]
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))

    for vus in sorted(windows):
        summary = json.load(open(folder / f"summary-{vus}.json"))["metrics"]
        duration = summary["http_req_duration{phase:hold}"]
        count = summary["http_reqs{phase:hold}"]["count"]
        failed = summary["http_req_failed{phase:hold}"]["value"]
        stats = window_stats(rows, *windows[vus])

        def avg_max(name, metric, digits=0):
            v = pick(stats, name, metric)
            return f"{v[0]:.{digits}f} / {v[1]:.{digits}f}" if v else "n/a"

        api_mem = pick(stats, "api-loadtest", "mem_mb")
        steal = pick(stats, "host", "cpu_steal_pct")
        conns = pick(stats, "postgres", "connections")
        k6 = pick(stats, f"k6-{vus}", "cpu_pct")
        samples = pick(stats, "host", "cpu_busy_pct")
        cells = [vus, count, f"{count / window_len:.2f}",
                 f"{duration['med'] / 1000:.2f}", f"{duration['p(95)'] / 1000:.2f}",
                 f"{duration['p(99)'] / 1000:.2f}", f"{duration['max'] / 1000:.2f}",
                 f"{failed * 100:.2f}"]
        if mocked is not None:
            cells.append(f"{duration['p(95)'] / 1000 - mocked:.2f}")
        cells += [avg_max("api-loadtest", "cpu_pct"),
                  f"{api_mem[1]:.0f}" if api_mem else "n/a",
                  avg_max("db", "cpu_pct"),
                  avg_max("host", "cpu_busy_pct"),
                  f"{steal[1]:.1f}" if steal else "n/a",
                  f"{k6[1]:.0f}" if k6 else "n/a",
                  f"{conns[1]:.0f}" if conns else "n/a",
                  samples[2] if samples else 0]
        print("| " + " | ".join(str(c) for c in cells) + " |")


if __name__ == "__main__":
    main(sys.argv[1],
         float(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] != "-" else None,
         sys.argv[3] if len(sys.argv) > 3 else "3m")
