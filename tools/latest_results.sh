#!/bin/bash
# Prints {"updated_at":..., "bots":[...]} from the newest successful Paper trading test run.
set -e
REPO=selcukenes777-droid/trading-bot
R=$(gh api "repos/$REPO/actions/workflows/paper-test.yml/runs?status=success&per_page=1" --jq '.workflow_runs[0].id')
J=$(gh api "repos/$REPO/actions/runs/$R/jobs" --jq '.jobs[0].id')
gh api "repos/$REPO/actions/jobs/$J/logs" | grep -o 'PAPERTEST_JSON .*' | sed 's/^PAPERTEST_JSON //' | python3 -c '
import sys, json, datetime
latest = {}
for l in sys.stdin:
    if l.strip():
        b = json.loads(l); latest[b["name"]] = b  # a run checks several times: keep the last
bots = list(latest.values())
print(json.dumps({"updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "run_id": '"$R"', "bots": bots}))'
