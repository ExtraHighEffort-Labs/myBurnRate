"""Time synthetic in-process estimates. Run python -m bench.workload_planner in each checkout.

Each repetition starts with new evidence, then edits the plan and live readings
before revising one historical row. Compare output digests between checkouts,
or pass a baseline estimate function to main() for paired, alternating runs.
"""

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from spend_app import workload_forecast, workload_learning


def history(now):
    def rows(multiplier):
        samples = []
        for i in range(60):
            start = now.timestamp() - (60 - i) * 7200
            units = 2 + (11 * i) % 16
            end = start + units * 300
            rate = (3 + (17 * i) % 7) * multiplier
            mix = [1000 + i, 200 + i, 50, 500, i]
            samples.append(
                [start, end, rate, "high", units, end + 900, f"s{i}", "", {"mix": mix}]
            )
        return samples

    item = {
        "provider": "grok",
        "model": "flat",
        "samples": rows(5000),
        "rates": {"weekly": rows(1), "five-hour": rows(2)},
    }
    return {
        "generatedAt": now.isoformat(),
        "scope": "all-computers",
        "choices": [item],
        "windows": [
            {
                "provider": "grok",
                "limit": limit,
                "left": 80,
                "fresh": True,
                "reset": (now + timedelta(hours=hours)).isoformat(),
            }
            for limit, hours in (("weekly", 24), ("five-hour", 4))
        ],
    }


def main(baseline=None):
    for module in (workload_forecast, workload_learning):
        assert Path(module.__file__).resolve().parent == Path.cwd() / "spend_app"
    timings = defaultdict(list)
    digest = hashlib.sha256()
    versions = {"current": workload_forecast.estimate}
    if baseline is not None:
        versions["baseline"] = baseline

    def measure(name, report, plan):
        outputs = set()
        for label in order:
            estimate = versions[label]
            start = perf_counter_ns()
            result = estimate(report, plan)
            timings[label, name].append((perf_counter_ns() - start) / 1e6)
            outputs.add(json.dumps(result, sort_keys=True, allow_nan=False).encode())
        assert len(outputs) == 1, (name, i)
        digest.update(outputs.pop())
        if name in ("stale", "unavailable"):
            assert result["risk"] == "unknown"

    for i in range(8):
        order = list(versions) if i % 2 else list(reversed(versions))
        report = history(datetime(2026, 12, 21, 17, i, tzinfo=UTC))
        plan = {
            "provider": "grok",
            "model": "flat",
            "agents": 3,
            "minutes": 45,
            "kind": "swarm",
            "effort": "high",
        }
        measure("cold", report, plan)
        plan.update(agents=2 + i % 2, minutes=46 + i)
        measure("edited", report, plan)
        lane = report["windows"][0]
        lane["left"] = 70 - i
        measure("reading", report, plan)
        lane["fresh"] = False
        measure("stale", report, plan)
        lane.update(fresh=True, left=None)
        measure("unavailable", report, plan)
        lane["left"] = 80
        report["choices"][0]["rates"]["weekly"][10][2] += 0.5
        measure("revised row", report, plan)

    for (label, name), values in timings.items():
        print(
            f"{label:8} {name:12} median {median(values):8.3f} ms",
            [round(v, 3) for v in values],
        )
    print("Output SHA-256", digest.hexdigest())


if __name__ == "__main__":
    main()
