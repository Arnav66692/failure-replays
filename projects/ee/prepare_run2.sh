#!/bin/sh
# Fetch only the pinned Run 2 evidence into a fresh local directory.
set -eu
if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo 'Usage: sh prepare_run2.sh NEW_DIRECTORY' >&2
    exit 2
fi
out=$1
rev=be7ecd13b6ceaad6e5bb5d37be9670988a262e17
mkdir -- "$out"
git -C "$out" init -q
git -C "$out" remote add origin https://github.com/wafer-space/ws-run2.git
git -C "$out" fetch -q --no-tags --depth=1 --filter=blob:none origin "$rev"
test "$(git -C "$out" rev-parse FETCH_HEAD)" = "$rev"
git -C "$out" -c core.autocrlf=false restore --source="$rev" --worktree -- \
    data/manifest.csv reticle_analysis_map.csv projects.json \
    layout/G802-part-aa layout/G802-part-ab
