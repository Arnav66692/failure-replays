# Keep the tag when looking up interval rules

A 35-day **standard** request should select the one-month standard rule. Native ASOF missed it on DuckDB 1.5.6 and 2.0.1. Comparing only elapsed durations chose a 34-day **express** rule. The [temporary SQL macros](keys.sql) selected the correct ID and returned its original tagged value.

[35-day demo](demo.sql) · [Independent Python check](oracle.py) · [1.5.6 results](v1.5.6.json) · [2.0.1 results](v2.0.1.json) · [Research and limits](RESEARCH.md)

## Run the demo

From this directory, with Python 3.12 and either pinned DuckDB wheel installed, run `python -B oracle.py`. The check uses a single thread in an in-memory database with external access disabled. All data is synthetic. With a matching DuckDB CLI you can also run `cat keys.sql demo.sql | duckdb` in a fresh session. The expected result is one row.

| Native ID | ID after dropping tag | Corrected ID | Tag | Original interval |
|---|---|---:|---|---|
| NULL | 30 | 10 | standard | 1 month |

To test both releases, use the following from this directory. Installation needs access to the public wheels or a populated uv cache. The demo and tests run offline. Each [16-test suite](test_nested.py) checks its corresponding saved result.

```sh
set -e
scratch="$(mktemp -d)"
for v in 1.5.6 2.0.1; do
  uv venv --python 3.12 "$scratch/$v"
  py="$scratch/$v/bin/python"
  uv pip install --python "$py" --only-binary :all: "duckdb==$v"
  "$py" -B oracle.py
  "$py" -B -m unittest -v
  "$py" -B oracle.py --json > "$scratch/v$v.json"
  cmp "v$v.json" "$scratch/v$v.json"
done
```

## What changed on each release

| Check | Native | SQL workaround |
|---|---:|---:|
| Wrong or missing predecessors for non-null durations | 36 / 94 | 0 / 94 |
| Misplaced row IDs when sorting 33 tagged intervals | 18 / 33 | 0 / 33 |
| Minimum and maximum of one month and 40 days | 40 days, 1 month | 1 month, 40 days |

The same 18 misplaced IDs occurred with the tagged value nested inside a one-field STRUCT, a singleton LIST or a one-element ARRAY. These four shapes reuse the same rows. The workaround returned all 97 requests, including 92 matches and five correct absences. It also matched the reference for all 130 input keys. The native comparison used the same tag partitions and the same winners for equal-duration ties.

## Apply the query locally

Load [keys.sql](keys.sql) in a fresh session. Both tables need a unique, non-null integer `id` and a stored column `v UNION(standard INTERVAL, express INTERVAL)` in that declaration order. The demo uses primary keys. The macros assume that contract.

```sql
SELECT id, match_id, union_tag(matched)::VARCHAR AS kind,
       matched::VARCHAR AS original_interval
FROM predecessors('requests', 'thresholds') ORDER BY id;
SELECT id, union_tag(v)::VARCHAR, v::VARCHAR
FROM thresholds ORDER BY span_key(v) NULLS LAST, id;
```

- `predecessors` chooses the greatest eligible duration at or below the request **within its tag**. The smallest rule ID breaks equal-duration ties. It returns one row per request with `match_id` and the original `matched` UNION. Missing requests stay unmatched. Missing rules are ineligible.
- `span_key` orders by declared tag then by exact comparison microseconds. A tagged NULL retains its tag and sorts last within it. An outer NULL stays NULL. Keep the original value for output, calendar arithmetic and equality questions.
- For a Python report, project both the tag and interval text in SQL as above. In both tested clients, fetching the bare value converts one month to a 30-day `timedelta` and loses the active tag.
- Use stored, deterministic inputs. Materialize volatile expressions before calling the macros. The helper uses temporary objects, materialization, window ranking and ASOF. Its runtime and memory cost at production scale are unmeasured.

This local workaround is specific to the two-tag interval schema. It does not implement arbitrary UNIONs, every nested layout, string collation or time-zone comparison. No DuckDB source was changed. No upstream submission or correspondence was prepared. AI assistants helped with research, implementation, writing and review.
