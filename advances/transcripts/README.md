# Where did the middle tool call go?

I gave the OpenAI Python SDK a synthetic Chat turn containing three calls, `a → b → c`. The ordinary Chat model kept all three. The parsing helper logged a warning and returned `a → c` on both versions I tried.

I wrote a [check](guard.py) that compares the original response with the typed object and both whole-message dumps. Across **30 offline comparisons**, it blocked all eight divergent turns and passed all 22 matches. Blocking means the caller gets none of that turn’s calls. The check cannot restore a lost call.

[Measurements](results.json) · [Prior work and sources](RESEARCH.md) · [Protocol](PLAN.md) · [Standalone OpenAI example](review_openai.py)

## Reproduce

From `advances/transcripts` with Python 3.12, create two environments. Only the OpenAI and Anthropic versions differ between the [old](requirements-old.txt) and [new](requirements-new.txt) pins.

```sh
export REPLAY_VENV_ROOT="$(mktemp -d)"
for pair in old new
do
  env_dir="$REPLAY_VENV_ROOT/.venv-$pair"
  python3.12 -m venv "$env_dir"
  "$env_dir/bin/python" -m pip install -r "requirements-$pair.txt"
done
python3.12 -B matrix.py --check
```

The [runner](matrix.py) checks the package versions and exact JSON snapshot, then runs 20 tests per environment with Python warnings treated as errors. Without `REPLAY_VENV_ROOT`, it looks for the two environments in this directory. Installation needs packages from a cache or registry. The replay uses synthetic messages and runs offline without API keys or tool execution.

## What changed in transit

Look for `chat.parse sandwich` and `messages rounded`. The latter retained the ID `n`, but the amount changed from `9007199254740993.0` to `9007199254740992.0`. I included that boundary to test applications that need exact decimal values. This is a consumer requirement, with no claim that Anthropic promises arbitrary precision.

| Python path | Matching turns on OpenAI 3.42.1 / Anthropic 2.18.0 | Matches on 3.67.0 / 2.20.0 | Calls present per pair |
|---|---:|---:|---:|
| ChatCompletion | 4/4 | 4/4 | 9/9 |
| ChatCompletion then parse_chat_completion | 1/4 | 1/4 | 5/9 |
| Response | 2/2 | 2/2 | 5/5 |
| Message | 4/5 | 4/5 | 7/7 |
| **Total** | **11/15** | **11/15** | **26/30** |

Both versions produced the same four divergences per pair. A comparison across versions alone would miss all of them. The 30 rows reuse 11 messages. They do not estimate a production failure rate.

I compared [wire fixtures](fixtures.py), [independent expectations](oracle.json), [typed fields](sdk_adapter.py), `model_dump` and `model_dump_json`. The [separate controls](controls.py) expose two weaker checks.

- Comparing ordered IDs missed 10 of 17 injected edits per pair. The full check caught all 17, including reordering, duplicates, payload edits and boolean-to-integer substitution.
- Reinserting the missing typed call restored its attributes. Both whole-message dumps still reduced it to its ID and type. All six orderings passed through the ordinary Chat model.

A separate Anthropic control for `ParsedMessage.parsed_output` changed from `None` to `False`, consistent with the [release notes](https://github.com/anthropics/anthropic-sdk-python/blob/aa42e66e3bee28e1786f4dc652973fd5d3689765/CHANGELOG.md#L67).

## Inspect failures directly

- `python3.12 -B matrix.py --json` prints every observation.
- `python3.12 -B matrix.py --strict` returns 1 on these pins because the newer pair has four divergences.
- `"$REPLAY_VENV_ROOT/.venv-new/bin/python" -B review_openai.py` returns 1. The parser fails the typed, dictionary and JSON checks for all six mixed-call orders.

## Use the check

```python
from fixtures import CHAT
from guard import checked_json
from sdk_adapter import parse

raw = CHAT["sandwich"]
model = parse("chat", raw)
verified = checked_json("chat", raw, model)
```

Keep the original bytes before decoding. Changing both path arguments to `"chat.parse"` raises `Blocked` on this fixture. Stop on any exception. This equality check covers call fields only. Authorization, execution, schema validation and storage are separate responsibilities.

## Limits

I supplied completed synthetic turns to the non-streaming parser. The [public wrapper](https://github.com/openai/openai-python/blob/483af36fe85320b20a20b4d59710e2787c0ca488/src/openai/lib/_parsing/_completions.py#L74-L93) rejects explicit custom tool definitions. I tested response handling directly, with no claim that a service will emit every combination.

The supported subset includes single-choice Chat, completed Responses with function and custom calls, and Messages with client tools or paired server web-search calls and results. Compare payload strings exactly and structured inputs by ordered arrays, unordered keys and type-sensitive numeric equality. The check excludes streaming, unrelated text and metadata, async requests and explicit caller metadata. See [regressions](test_transcripts.py) and [adapter tests](test_adapter.py).

Earlier contributors documented the parser issue and serialization problem in [OpenAI Python #4235](https://github.com/openai/openai-python/issues/4235). The [contribution guide](https://github.com/openai/openai-python/blob/483af36fe85320b20a20b4d59710e2787c0ca488/CONTRIBUTING.md#L3-L12) limits pull requests to collaborators. I used Codex for research, implementation and testing.
