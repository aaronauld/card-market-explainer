"""Sample server metrics every few seconds while a load test runs. Runs on the EC2 host.

Writes CSV rows: unix time, source, metric, value.
- host: cpu_busy_pct and cpu_steal_pct for the whole machine, from /proc/stat deltas.
  On a burstable t4g, steal rising means the instance is being throttled.
- host: mem_used_mb from /proc/meminfo (MemTotal - MemAvailable).
- each container: cpu_pct and mem_mb from `docker stats` (cpu_pct is of one core,
  so 2 busy cores show as 200).
- postgres: connections (rows in pg_stat_activity).

Usage: python3 loadtest/sample_metrics.py OUT.csv [interval_seconds]
Stop it with Ctrl+C or kill.
"""
import csv
import json
import subprocess
import sys
import time


def read_cpu():
    fields = [int(x) for x in open("/proc/stat").readline().split()[1:]]
    # user nice system idle iowait irq softirq steal
    idle = fields[3] + fields[4]
    steal = fields[7]
    return sum(fields[:8]), idle, steal


def mem_used_mb():
    info = {}
    for line in open("/proc/meminfo"):
        key, value = line.split(":", 1)
        info[key] = int(value.split()[0])
    return (info["MemTotal"] - info["MemAvailable"]) / 1024


def to_mb(text):
    number = float(text.rstrip("KMGiB"))
    unit = text.lstrip("0123456789.")
    return number * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "B": 1 / 1024 / 1024}[unit]


def docker_stats():
    out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"],
                         capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        row = json.loads(line)
        if row["CPUPerc"] == "--":   # a container that is starting or stopping, e.g. k6
            continue
        yield row["Name"], float(row["CPUPerc"].rstrip("%")), to_mb(row["MemUsage"].split(" / ")[0])


def pg_connections(container):
    out = subprocess.run(
        ["docker", "exec", container, "sh", "-c",
         'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from pg_stat_activity"'],
        capture_output=True, text=True)
    return int(out.stdout.strip()) if out.returncode == 0 else -1


def main(path, interval=5.0):
    db = next(name for name, _, _ in docker_stats() if "db" in name)
    with open(path, "a", newline="") as f:
        writer = csv.writer(f)
        before = read_cpu()
        while True:
            time.sleep(interval)
            now = read_cpu()
            total = now[0] - before[0]
            busy = 100 * (total - (now[1] - before[1])) / total
            steal = 100 * (now[2] - before[2]) / total
            before = now
            t = round(time.time(), 1)
            writer.writerow([t, "host", "cpu_busy_pct", round(busy, 1)])
            writer.writerow([t, "host", "cpu_steal_pct", round(steal, 1)])
            writer.writerow([t, "host", "mem_used_mb", round(mem_used_mb(), 1)])
            for name, cpu, mem in docker_stats():
                writer.writerow([t, name, "cpu_pct", cpu])
                writer.writerow([t, name, "mem_mb", round(mem, 1)])
            writer.writerow([t, "postgres", "connections", pg_connections(db)])
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 5.0)
