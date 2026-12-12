"""The oracle defines success. These tests also pin current divergences for review."""

import json
import unittest
from decimal import Decimal
from itertools import permutations
from unittest.mock import patch

from controls import loss_controls, partial_repair, reinsert_custom
from fixtures import CHAT, MESSAGES, RESPONSES
from guard import Blocked, checked_json, decode, project, same
from matrix import unchanged
from replay import ROOT, evaluate, fingerprint
from review_openai import probe
from sdk_adapter import observe, parse


class EvidenceTests(unittest.TestCase):
    def test_issue_specimen_on_both_pins(self):
        with self.assertLogs("openai.lib.parsing", level="WARNING"):
            results = dict(probe())
        self.assertEqual(set(results), {"abc", "acb", "bac", "bca", "cab", "cba"})
        self.assertEqual(set(results.values()), {(False, False, False)})

    def test_all_orderings_and_restoration(self):
        # Each transient deletion must block. A restored *plain* Chat model must pass.
        expected = json.loads((ROOT / "oracle.json").read_bytes())["sandwich"]
        source = json.loads(CHAT["sandwich"])
        msg = source["choices"][0]["message"]
        calls = msg["tool_calls"]
        for order in permutations(range(3)):
            with self.subTest(order=order):
                msg["tool_calls"] = [calls[i] for i in order]
                raw = json.dumps(source).encode()
                model = parse("chat", raw)
                self.assertEqual(observe("chat", model)["calls"], [expected["calls"][i] for i in order])
                typed = model.choices[0].message.tool_calls
                for i in range(3):
                    removed = typed.pop(i)
                    with self.assertRaises(Blocked):
                        checked_json("chat", raw, model)
                    typed.insert(i, removed)
                    self.assertEqual(
                        checked_json("chat", raw, model), model.model_dump_json(by_alias=True)
                    )

    def test_independent_oracle_rejects_a_shared_mistake(self):
        bad = json.loads((ROOT / "oracle.json").read_bytes())["sandwich"]
        bad["calls"][1]["payload"] = "wrong"
        with self.assertRaisesRegex(AssertionError, "wire disagrees"):
            evaluate("chat", "sandwich", CHAT["sandwich"], bad)

    def test_injected_controls_and_weaker_baseline(self):
        rows = loss_controls()
        self.assertEqual(len(rows), 17)
        self.assertEqual(sum(r["ordered_ids_match"] for r in rows.values()), 10)
        self.assertTrue(all(r["guard"] != "pass" for r in rows.values()))

    def test_partial_repair_still_loses_payload_on_these_pins(self):
        with self.assertLogs("openai.lib.parsing", level="WARNING"):
            control = partial_repair()
        self.assertTrue(control["typed_matches_source"])
        for key in ("model_dump_middle", "model_dump_json_middle"):
            self.assertEqual(control[key], {"type": "custom", "id": "b"})
        self.assertIn("model_dump / missing custom", control["guard"])

    def test_invalid_dump_is_reported_without_aborting_the_matrix(self):
        with self.assertLogs("openai.lib.parsing", level="WARNING"):
            _, parsed = reinsert_custom()
        expected = json.loads((ROOT / "oracle.json").read_bytes())["sandwich"]
        with patch("replay.parse", return_value=parsed):
            row = evaluate("chat.parse", "sandwich", CHAT["sandwich"], expected)
        self.assertEqual(row["mismatch"], ["dump", "json"])
        self.assertIn("missing custom", row["invalid"]["json"])

    def test_json_only_loss(self):
        raw = CHAT["sandwich"]
        model = parse("chat", raw)
        with (
            patch.object(type(model), "model_dump_json", return_value=CHAT["repeat"].decode()),
            self.assertRaisesRegex(Blocked, "model_dump_json"),
        ):
            checked_json("chat", raw, model)

    def test_collision_even_when_ids_and_dumps_match_each_other(self):
        exact = parse("messages", MESSAGES["exact"])
        rounded = parse("messages", MESSAGES["rounded"])
        self.assertNotEqual(MESSAGES["exact"], MESSAGES["rounded"])
        self.assertEqual(exact.model_dump_json(), rounded.model_dump_json())
        checked_json("messages", MESSAGES["exact"], exact)
        with self.assertRaises(Blocked):
            checked_json("messages", MESSAGES["rounded"], rounded)
        integer = parse("messages", MESSAGES["integer"])
        self.assertEqual(integer.content[0].input["amount"], 9007199254740993)
        checked_json("messages", MESSAGES["integer"], integer)


class GuardTests(unittest.TestCase):
    def test_plain_function_cannot_replace_parsed_function(self):
        raw = CHAT["repeat"]
        plain = parse("chat", raw).choices[0].message.tool_calls[0]
        for nested in (True, False):
            model = parse("chat.parse", raw)
            typed = model.choices[0].message.tool_calls
            if nested:
                typed[0].function = plain.function
            else:
                typed[0] = plain
            with self.subTest(nested=nested), self.assertRaisesRegex(Blocked, "typed"):
                checked_json("chat.parse", raw, model)

    def test_responses_optional_status_and_interleaved_message(self):
        body = json.loads(RESPONSES["dual-id"])
        del body["output"][0]["status"]
        msg = {
            "id": "other",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [],
        }
        body["output"].insert(1, msg)
        raw = json.dumps(body).encode()
        checked_json("responses", raw, parse("responses", raw))
        for msg["id"], msg["status"] in [("fc1", "completed"), ("other", "incomplete")]:
            raw = json.dumps(body).encode()
            with self.assertRaises(Blocked):
                checked_json("responses", raw, parse("responses", raw))

    def test_type_strictness(self):
        for left, right in [
            (True, 1),
            (False, 0),
            (1, 1.0),
            (0.0, -0.0),
            (["a", "b"], ["b", "a"]),
            (Decimal("0.10000000000000001"), 0.1),
        ]:
            with self.subTest(left=left, right=right):
                self.assertFalse(same(left, right))
                if not isinstance(left, Decimal):
                    self.assertFalse(unchanged(left, right))
                self.assertNotEqual(fingerprint(left), fingerprint(right))
        self.assertTrue(same({"a": Decimal("0.000000001"), "b": True}, {"b": True, "a": 1e-9}))

    def test_duplicate_ids_even_when_model_agrees(self):
        for path, source, old, new in [
            ("chat", CHAT["sandwich"], b'"id":"b"', b'"id":"a"'),
            ("responses", RESPONSES["dual-id"], b'"id":"ct2"', b'"id":"fc1"'),
            ("responses", RESPONSES["dual-id"], b'"call_id":"k"', b'"call_id":"j"'),
            ("messages", MESSAGES["server-client"], b'"id":"u"', b'"id":"srv"'),
        ]:
            raw = source.replace(old, new)
            with self.subTest(path=path, key=old), self.assertRaisesRegex(Blocked, "duplicate"):
                checked_json(path, raw, parse(path, raw))

    def test_ambiguous_wire_inputs(self):
        for raw in [
            b'{"id":"other",' + CHAT["repeat"][1:],
            b"[]",
            b"{",
            b"\xff",
            CHAT["repeat"].replace(b'"{}"', rb'"{\"k\":1,\"k\":2}"'),
            CHAT["repeat"].replace(b'"{}"', rb'"{\"k\":NaN}"'),
            CHAT["repeat"].replace(b'"{}"', rb'"{"'),
            CHAT["repeat"].replace(b'"function":', b'"custom":{},"function":'),
        ]:
            with self.subTest(raw=raw), self.assertRaises(Blocked):
                checked_json("chat", raw, parse("chat", CHAT["repeat"]))

    def test_unfinished_or_unsupported_turns(self):
        for path, raw in [
            ("chat", CHAT["repeat"].replace(b'"tool_calls",', b'"length",')),
            ("chat", CHAT["repeat"].replace(b'"index":0', b'"index":false')),
            ("responses", RESPONSES["dual-id"].replace(b'"completed"', b'"in_progress"')),
            (
                "responses",
                RESPONSES["dual-id"].replace(b'"id":"fc1"', b'"namespace":"other","id":"fc1"'),
            ),
            (
                "messages",
                MESSAGES["server-client"].replace(b'"tool_use_id":"srv"', b'"tool_use_id":"unknown"'),
            ),
            (
                "messages",
                MESSAGES["toolsets"].replace(b'"id":"v"', b'"caller":{"type":"direct"},"id":"v"'),
            ),
            (
                "messages",
                MESSAGES["toolsets"].replace(b'"stop_reason":"tool_use"', b'"stop_reason":"max_tokens"'),
            ),
        ]:
            with self.subTest(path=path, raw=raw), self.assertRaises(Blocked):
                checked_json(path, raw, parse(path, raw))

    def test_no_empty_or_unknown_turn(self):
        raw = CHAT["custom"].replace(b'"tool_calls":[', b'"tool_calls":null,"unused":[')
        with self.assertRaisesRegex(Blocked, "empty tool turn"):
            checked_json("chat", raw, parse("chat", raw))
        with self.assertRaises(Blocked):
            project("unknown", decode(raw))
