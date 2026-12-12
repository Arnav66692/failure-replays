-- A comparison duration, not a calendar conversion.
CREATE OR REPLACE TEMP MACRO span_us(x) AS (
    (date_part('year', x)::HUGEINT * 12 + date_part('month', x)) * 2592000000000
    + date_part('day', x)::HUGEINT * 86400000000
    + date_part('hour', x)::HUGEINT * 3600000000
    + date_part('minute', x)::HUGEINT * 60000000
    + date_part('microsecond', x)
);

CREATE OR REPLACE TEMP MACRO span_key(u) AS (
    CASE
        WHEN typeof(u) <> typeof(NULL::UNION(standard INTERVAL, express INTERVAL))
            THEN error('expected UNION(standard INTERVAL, express INTERVAL)')
        WHEN u IS NULL THEN NULL
        ELSE struct_pack(
            -- Explicit types keep constant NULLs bindable in both releases.
            kind := enum_code(union_tag(u)::ENUM('standard', 'express')),
            ticks := span_us(coalesce(union_extract(u, 'standard'), union_extract(u, 'express'))::INTERVAL)
        )
    END
);

CREATE OR REPLACE TEMP MACRO predecessors(requests, rules) AS TABLE
    WITH probes AS MATERIALIZED (
        SELECT id, span_key(v) AS k FROM query_table(requests)
    ), candidates AS MATERIALIZED (
        SELECT id, v, span_key(v) AS k FROM query_table(rules)
    ), chosen AS (
        SELECT * FROM candidates WHERE k.ticks IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY k.kind, k.ticks ORDER BY id) = 1
    )
    SELECT p.id, r.id AS match_id, r.v AS matched
    FROM (SELECT * FROM probes WHERE k.ticks IS NOT NULL) p ASOF LEFT JOIN chosen r
      ON p.k.kind = r.k.kind AND p.k.ticks >= r.k.ticks
    -- Some 1.5.6 plans matched NULL probe durations to a real threshold.
    UNION ALL SELECT id, NULL, NULL FROM probes WHERE k.ticks IS NULL;
