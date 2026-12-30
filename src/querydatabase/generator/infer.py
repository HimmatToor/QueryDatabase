"""CPU inference with llama.cpp: greedy decoding constrained to the output JSON schema.

Only Python objects leave this module (parsed by `output.parse`); model text is never run.
Predictions are appended per query (resumable) with latency and peak memory.
"""

import resource
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from querydatabase.analyzer.plan import parse_plan
from querydatabase.contracts import QueryFeatures
from querydatabase.datagen.label import append_record, read_records
from querydatabase.generator import output, prompt

MAX_NEW_TOKENS = 256
CONTEXT = 4096


def peak_rss_mb() -> float:
    """Peak resident memory of this process (macOS reports bytes, Linux kilobytes)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1 << 20) if sys.platform == "darwin" else peak / (1 << 10)


class Generator:
    def __init__(self, model_path: Path, seed: int, threads: int | None = None) -> None:
        from llama_cpp import Llama

        self.llm = Llama(
            model_path=str(model_path),
            n_ctx=CONTEXT,
            n_gpu_layers=0,  # CPU only (SPEC section 2)
            # Without this, llama.cpp sends large prompt batches to the Metal backend even
            # with no GPU layers; on this Intel Iris GPU those results were wrong.
            op_offload=False,
            offload_kqv=False,
            n_threads=threads,
            seed=seed,
            verbose=False,
        )

    def generate(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        started = time.perf_counter()
        response: Any = self.llm.create_chat_completion(
            messages=messages,  # type: ignore[arg-type]
            temperature=0.0,
            max_tokens=MAX_NEW_TOKENS,
            response_format={"type": "json_object", "schema": output.JSON_SCHEMA},
        )
        return {
            "text": response["choices"][0]["message"]["content"] or "",
            "finish_reason": response["choices"][0]["finish_reason"],
            "seconds": time.perf_counter() - started,
            "prompt_tokens": response["usage"]["prompt_tokens"],
            "completion_tokens": response["usage"]["completion_tokens"],
        }


def predict(
    generator: Generator,
    records: Sequence[dict[str, Any]],
    tables: dict[str, Any],
    out: Path,
) -> Iterator[dict[str, Any]]:
    """Predictions for records not yet in `out`; yields each new line."""
    done = {r["query_id"] for r in read_records(out)}
    for r in records:
        if r["query_id"] in done:
            continue
        schema_tables = tables[r["schema"]]
        messages = prompt.messages(
            r["sql"],
            QueryFeatures.model_validate(r["features"]),
            schema_tables,
            parse_plan(r["plan"]),
        )
        result = generator.generate(messages)
        parsed = output.parse(result["text"], r["schema"], schema_tables)
        line = {
            "query_id": r["query_id"],
            "schema": r["schema"],
            **result,
            "valid": parsed.valid,
            "error": parsed.error,
            "candidates": [c.model_dump(mode="json") for c in parsed.candidates],
            "peak_rss_mb": peak_rss_mb(),
        }
        append_record(out, line)
        yield line
