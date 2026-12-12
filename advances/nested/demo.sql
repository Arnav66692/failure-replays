-- Load keys.sql first. The tables are temporary and all values are synthetic.
CREATE TEMP TABLE thresholds(id INTEGER PRIMARY KEY, v UNION(standard INTERVAL, express INTERVAL));
CREATE TEMP TABLE requests(id INTEGER PRIMARY KEY, v UNION(standard INTERVAL, express INTERVAL));

INSERT INTO thresholds VALUES
    (10, union_value(standard := INTERVAL '1 month')),
    (20, union_value(standard := INTERVAL '40 days')),
    (30, union_value(express := INTERVAL '34 days'));
INSERT INTO requests VALUES (1, union_value(standard := INTERVAL '35 days'));

-- The control restricts the native comparison to a single active tag.
WITH native AS (
    SELECT t.id FROM requests r ASOF LEFT JOIN
       (SELECT * FROM thresholds WHERE union_tag(v) = 'standard') t ON r.v >= t.v
), stripped AS (
    SELECT t.id FROM requests r ASOF LEFT JOIN thresholds t
       ON span_key(r.v).ticks >= span_key(t.v).ticks
)
SELECT native.id AS native_id, stripped.id AS lost_tag_id, p.match_id AS corrected_id,
       union_tag(p.matched)::VARCHAR AS kind, p.matched::VARCHAR AS original_value
FROM native, stripped, predecessors('requests', 'thresholds') p;
