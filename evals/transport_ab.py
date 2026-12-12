"""Paired synthetic intake trials. Start identical app builds with each MCP mode."""

import argparse
import json
import math
import statistics
import time
from uuid import uuid4

import httpx


def benchmark(ports, n):
    timings = {mode: [] for mode in ports}
    with httpx.Client(timeout=15, trust_env=False) as client:
        for i in range(n + 1):
            for name in list(ports)[:: 1 if i % 2 else -1]:
                base = f"http://127.0.0.1:{ports[name]}/v1/calls"
                call = client.post(base).raise_for_status().json()
                started = time.perf_counter()
                result = (
                    client.post(
                        base + "/" + call["id"] + "/turns",
                        headers={"Authorization": "Bearer " + call["caller"]},
                        json={
                            "request_id": uuid4().hex,
                            "version": 0,
                            "text": "Water is leaking under the kitchen sink.",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                elapsed = 1000 * (time.perf_counter() - started)
                assert result["status"] == "draft"
                assert (
                    len([e for e in result["events"] if e["event"] == "mcp.completed" and e["ok"]])
                    == 2
                )
                if i:
                    timings[name].append(round(elapsed, 2))
    return {
        mode: {
            "ms": values,
            "median": round(statistics.median(values), 2),
            "p95": sorted(values)[math.ceil(0.95 * n) - 1],
        }
        for mode, values in timings.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--isolated", type=int, default=8427)
    parser.add_argument("--managed", type=int, default=8429)
    args = parser.parse_args()
    print(json.dumps(benchmark({"isolated": args.isolated, "managed": args.managed}, 15), indent=2))
