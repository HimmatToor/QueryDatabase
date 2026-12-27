"""Pass-level noise profile, fitted from a committed A/A results file.

The profile is data, not a tuned constant: `querydatabase noise-profile` derives it
from an A/A run, and every benchmark records which profile it used.
"""

import json
from pathlib import Path
from typing import Any

from querydatabase.benchmark.runner import MEASURED_RUNS
from querydatabase.benchmark.stats import fit_pass_noise

DEFAULT_PATH = Path("results/noise_profile.json")


def from_aa_results(path: Path) -> dict[str, Any]:
    """Fit the noise model to the two baseline passes around every A/A trial."""
    results = json.loads(path.read_text())
    pairs = []
    environments = set()
    for query in results["queries"]:
        for m in query["measurements"]:
            baseline = m["baseline_ms"]
            if m.get("baseline_basis", "pooled") == "pooled" and len(baseline) == 2 * MEASURED_RUNS:
                pairs.append((baseline[:MEASURED_RUNS], baseline[MEASURED_RUNS:]))
                environments.add(m["environment_id"])
    absolute_ms, relative = fit_pass_noise(pairs)
    return {
        "model": "sigma_log = sqrt((absolute_ms / t)^2 + relative^2)",
        "absolute_ms": absolute_ms,
        "relative": relative,
        "pass_pairs": len(pairs),
        "source": str(path),
        "source_environment_ids": sorted(environments),
    }


def load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.exists() else None
