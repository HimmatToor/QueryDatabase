"""Fine-tuning data: one chat example per labelled query, in the generator's prompt format.

Train and validation only; the test split is refused by `eval.data`. Lengths are counted
with the base model's own tokenizer (pinned revision) in its ChatML format.
"""

import json
import statistics
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from querydatabase.analyzer.plan import parse_plan
from querydatabase.contracts import QueryFeatures
from querydatabase.datasets import raw
from querydatabase.generator import output, prompt

MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
MODEL_REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"
TOKENIZER_URL = f"https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REVISION}/tokenizer.json"
TOKENIZER_SHA256 = "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539"
MAX_TOKENS = 2560  # SPEC section 8 starting point for max sequence length


def example(record: dict[str, Any], tables: dict[str, Any]) -> dict[str, Any]:
    messages = prompt.messages(
        record["sql"],
        QueryFeatures.model_validate(record["features"]),
        tables,
        parse_plan(record["plan"]),
    )
    messages.append({"role": "assistant", "content": output.target(record["label"]["index"])})
    return {
        "query_id": record["query_id"],
        "schema": record["schema"],
        "split": record["split"],
        "messages": messages,
    }


def chatml(messages: Sequence[dict[str, str]]) -> str:
    """Qwen2.5's chat template for plain system, user and assistant turns."""
    return "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)


def token_counts(examples: Sequence[dict[str, Any]], raw_dir: Path) -> list[int]:
    from tokenizers import Tokenizer

    path = raw.fetch(TOKENIZER_URL, raw_dir / "qwen" / "tokenizer.json", TOKENIZER_SHA256)
    tokenizer = Tokenizer.from_file(str(path))
    texts = [chatml(e["messages"]) for e in examples]
    return [len(e.ids) for e in tokenizer.encode_batch(texts)]


def write(examples: Sequence[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for e in examples:
            f.write(json.dumps(e) + "\n")


def length_summary(counts: Sequence[int]) -> dict[str, Any]:
    ordered = sorted(counts)
    return {
        "examples": len(ordered),
        "median": statistics.median(ordered),
        "p95": ordered[int(0.95 * (len(ordered) - 1))],
        "max": ordered[-1],
        "over_max": sum(c > MAX_TOKENS for c in ordered),
        "max_tokens": MAX_TOKENS,
    }
