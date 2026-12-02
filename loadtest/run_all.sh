#!/usr/bin/env bash
# Run all three load tests, restarting the API before each so that requests still
# queued from one test (k6 gives up after 60 s, the server does not) can't leak into the next.
# Runs on the EC2 host from ~/app.
#
# Usage: THREAD_LIMIT=512 loadtest/run_all.sh LABEL
set -euo pipefail

LABEL=$1
COMPOSE="docker compose -f docker-compose.yml -f loadtest/docker-compose.loadtest.yml"
LEVELS="10 25 50 100 250 500"

restart_api() {
  # up -d recreates the container if THREAD_LIMIT changed; restart clears its queue and memory.
  $COMPOSE up -d --build api-loadtest
  docker restart app-api-loadtest-1 > /dev/null
  until curl -sf http://127.0.0.1:8002/health > /dev/null; do sleep 1; done
  echo "api-loadtest THREAD_LIMIT=$(docker exec app-api-loadtest-1 printenv THREAD_LIMIT)"
}

restart_api
loadtest/run_stages.sh "$LABEL" explain 3m "$LEVELS"
restart_api
loadtest/run_stages.sh "$LABEL" unknown_card 1m "$LEVELS"
restart_api
loadtest/run_stages.sh "$LABEL" health 1m "$LEVELS"
echo ALLDONE
