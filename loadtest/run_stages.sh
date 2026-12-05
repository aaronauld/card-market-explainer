#!/usr/bin/env bash
# Run one k6 stage per concurrency level and save each summary. Runs on the EC2 host,
# from the project root (~/app). k6 runs in Docker on the host network.
#
# Usage: loadtest/run_stages.sh LABEL ENDPOINT HOLD "10 25 50 100 250 500"
#   LABEL     results folder name, e.g. baseline or after
#   ENDPOINT  explain | unknown_card | health
#   HOLD      time held at each level, e.g. 3m
set -euo pipefail

LABEL=$1
ENDPOINT=$2
HOLD=$3
LEVELS=$4
RAMP=${RAMP:-30s}
BASE_URL=${BASE_URL:-http://127.0.0.1:8002}
K6_IMAGE=grafana/k6:1.0.0
COOLDOWN=30

OUT=loadtest/results/$LABEL/$ENDPOINT
mkdir -p "$OUT"
API_KEY=$(grep '^API_KEY=' .env | cut -d= -f2- | tr -d '\r')

python3 loadtest/sample_metrics.py "$OUT/metrics.csv" 5 &
SAMPLER=$!
trap 'kill $SAMPLER 2>/dev/null || true' EXIT

for VUS in $LEVELS; do
  echo "== $ENDPOINT at $VUS VUs (ramp $RAMP, hold $HOLD)"
  echo "$VUS,start,$(date +%s)" >> "$OUT/stages.csv"
  docker run --rm --name "k6-$VUS" --network host --user "$(id -u):$(id -g)" \
    -v "$PWD/loadtest:/scripts:ro" -v "$PWD/$OUT:/out" -w /scripts \
    -e BASE_URL="$BASE_URL" -e API_KEY="$API_KEY" -e ENDPOINT="$ENDPOINT" \
    -e VUS="$VUS" -e RAMP="$RAMP" -e HOLD="$HOLD" \
    "$K6_IMAGE" run --quiet --summary-export "/out/summary-$VUS.json" explain.js \
    > "$OUT/k6-$VUS.log" 2>&1 || echo "k6 exited non-zero at $VUS VUs (see k6-$VUS.log)"
  echo "$VUS,end,$(date +%s)" >> "$OUT/stages.csv"
  sleep $COOLDOWN
done
