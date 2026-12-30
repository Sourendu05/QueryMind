"""Time an approved query fairly.

3 warm-up runs, then 15 timed runs. We keep the middle time (median) and a fingerprint
(hash) of the rows, to prove that the answer did not change.

python -m app.benchmark
"""

import hashlib
import statistics
import time

from pydantic import BaseModel

from app.db import connect
from app.queries import QUERIES

WARMUPS = 3
RUNS = 15


class BenchmarkResult(BaseModel):
    query_id: str
    median_ms: float
    timings_ms: list[float]
    runs: int
    row_count: int
    # Same hash before and after a change = same answer. None: the data kept changing.
    result_hash: str | None


def run_benchmark(query_id: str) -> BenchmarkResult:
    sql = QUERIES[query_id].sql  # fails for anything not on the allow-list
    timings = []
    hashes = set()

    with connect("monitor", autocommit=True) as conn:
        for _ in range(WARMUPS):  # fill the cache first; these are not timed
            conn.execute(sql).fetchall()

        for _ in range(RUNS):
            start = time.perf_counter()
            rows = conn.execute(sql).fetchall()
            elapsed_ms = (time.perf_counter() - start) * 1000
            timings.append(round(elapsed_ms, 3))
            hashes.add(hashlib.sha256(repr(rows).encode()).hexdigest())

    if len(hashes) != 1:
        raise RuntimeError("results changed between runs; timings cannot be compared")

    return BenchmarkResult(
        query_id=query_id,
        median_ms=round(statistics.median(timings), 3),
        timings_ms=timings,
        runs=RUNS,
        row_count=len(rows),
        result_hash=hashes.pop(),
    )


if __name__ == "__main__":
    print(run_benchmark("Q1").model_dump_json(indent=2))
