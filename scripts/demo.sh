#!/usr/bin/env bash
# Serve Daybook against a throwaway database, so you can try it without
# touching your real diary at ~/.daybook. Seeds a few days on first run.
set -euo pipefail

# Run from the repo root regardless of where this script was invoked from.
cd "$(dirname "$0")/.."

export DAYBOOK_HOME="${DAYBOOK_HOME:-/tmp/daybook-demo}"
export DAYBOOK_DB="$DAYBOOK_HOME/demo.db"
mkdir -p "$DAYBOOK_HOME"

day() { uv run --quiet day "$@"; }

SEEDED="$DAYBOOK_HOME/.seeded"
if [ ! -f "$SEEDED" ]; then
  echo "seeding demo data into $DAYBOOK_DB"

  T=$(date +%Y-%m-%d)
  Y=$(date -v-1d +%Y-%m-%d 2>/dev/null || date -d "yesterday" +%Y-%m-%d)
  D2=$(date -v-2d +%Y-%m-%d 2>/dev/null || date -d "2 days ago" +%Y-%m-%d)

  day log "Fixed the rule versioning bug in courtroom. The judge resolved rules against the latest version instead of the one pinned in the verdict. Root cause was a default argument evaluated once at import." \
    -t work -m 95 --day "$T" --at 09:40 -s project=courtroom -s status=done
  day log "Bitbucket comment threading in prr. Inline comments post fine but replies land as new top-level threads. The API wants an anchor id I am not carrying through." \
    -t work -m 50 --day "$T" --at 11:30 -s project=prr -s status=blocked
  day log "Settled the noolagam retriever interface at retrieve(query, k) returning scored chunks. Vendor specifics stay behind the adapter." \
    -t work -m 70 --day "$T" --at 16:20 -s project=noolagam -s status=wip
  day log "Morning run, 5.2 km. Legs felt heavy for the first kilometre, then settled." \
    -t health -m 34 --day "$T" --at 08:15 -s kind=run
  day log "Benchmarked a 4-hop neighbourhood on 80k nodes. Cypher through AGE came in around 40 ms, the recursive CTE around 110 ms." \
    -t learning -m 65 --day "$T" --at 14:05 -s topic=context-graphs -s review=3d
  day log "Walked Amma through the kinship chain output. She corrected four Tamil terms on the spot." \
    -t personal --day "$T" --at 20:45 -s mood=great -s tag=family

  day log "Made court explain print the rule chain behind a verdict." \
    -t work -m 80 --day "$Y" --at 09:10 -s project=courtroom -s status=done
  day log "Chunk boundaries were cutting mid-sentence and poisoning embeddings. Switched to sentence-aware splitting." \
    -t work -m 110 --day "$Y" --at 13:00 -s project=context-graph -s status=done
  day log "Gym, lower body. Kept two reps in reserve on every set." \
    -t health -m 55 --day "$Y" --at 18:30 -s kind=gym
  day log "ef_construction buys recall at build time, ef_search trades latency for recall at query time." \
    -t learning -m 40 --day "$Y" --at 21:15 -s topic=postgres -s review=1d

  day log "Scoped the review-agent work into three slices so none spans a release boundary." \
    -t work -m 60 --day "$D2" --at 08:50 -s project=platform -s status=done
  day log "Long call with Appa. Mostly cricket, some talk about the move." \
    -t personal --day "$D2" --at 19:00 -s mood=good -s tag=family

  # Written last, so an interrupted seed retries instead of serving a half-filled diary.
  touch "$SEEDED"
fi

exec uv run --quiet day serve --port "${DAYBOOK_PORT:-8420}"
