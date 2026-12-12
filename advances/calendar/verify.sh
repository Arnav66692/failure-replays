#!/usr/bin/env bash
# Recreate the three revisions outside the working tree and compare them.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
rev=b169a929ac0bb13f675ed359eb94de996478b69d
old="$here/../../fixes/forecast/utilsforecast.patch"
if command -v sha256sum >/dev/null; then
  checksum=$(sha256sum "$old")
else
  checksum=$(shasum -a 256 "$old")
fi
if [[ ${checksum%% *} != 33596b8370642ca289dd70178e8a410fb1bde6870c4c022232672f7a6cf914ae ]]; then
  echo "Earlier patch is missing or changed" >&2
  exit 1
fi
cd "$work"
git init -q stock
git -C stock fetch -q --depth=1 https://github.com/Nixtla/utilsforecast.git "$rev"
git -C stock checkout -q --detach "$rev"
for phase in previous repaired; do
  mkdir "$phase"
  git -C stock archive HEAD | tar -x -C "$phase"
  patch="$here/calendar.patch"
  if [[ $phase == previous ]]; then patch="$old"; fi
  (cd "$phase" && git apply --check "$patch" && git apply "$patch")
done
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONTZPATH=""
unset PYTHONPATH PYTHONOPTIMIZE
# Small fixture frames spend more time starting large thread pools than doing work.
export POLARS_MAX_THREADS="${POLARS_MAX_THREADS:-2}"
for version in 1.31.0 2.2.0; do
  uv venv -q --python 3.12 "$version"
  py="$work/$version/bin/python"
  uv pip install -q --python "$py" -r "$here/requirements.txt" "polars==$version"
  for phase in stock previous repaired; do
    set --
    if [[ $phase == repaired ]]; then set -- --require-match; fi
    "$py" "$here/audit.py" "$phase" "$@" > "$version/$phase.json"
  done
  "$py" "$here/demo.py" "$version"
  set --
  if [[ $version == 2.2.0 ]]; then set -- -k 'polars_calendar or polars_hourly_dst'; fi
  (cd repaired && "$py" -m pytest -q -o addopts= tests/test_preprocessing.py "$@")
done
