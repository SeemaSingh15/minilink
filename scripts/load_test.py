"""Lightweight async redirect benchmark script (no external load-test binary needed).

Usage:
    python scripts/load_test.py --base-url http://localhost:8000 --requests 200 --concurrency 20

What it measures:
- Creates one link via POST /api/v1/urls
- Sends concurrent GET /{short_code} requests (without following external redirects)
- Prints p50 / p95 / p99 latency, throughput (req/s), and Redis cache HIT vs MISS ratio
"""

import argparse
import asyncio
import statistics
import time

import httpx


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(int(round((pct / 100.0) * (len(sorted_values) - 1))), len(sorted_values) - 1)
    return sorted_values[idx]


async def run_benchmark(base_url: str, total_requests: int, concurrency: int) -> None:
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=10.0) as client:
        resp = await client.post("/api/v1/urls", json={"url": "https://example.com/bench"})
        resp.raise_for_status()
        short_code = resp.json()["short_code"]
        print(f"Benchmarking GET /{short_code} ({total_requests} reqs, concurrency={concurrency})")

        semaphore = asyncio.Semaphore(concurrency)
        latencies_ms: list[float] = []
        cache_hits = 0
        cache_misses = 0
        errors = 0

        async def hit_once() -> None:
            nonlocal cache_hits, cache_misses, errors
            async with semaphore:
                t0 = time.perf_counter()
                try:
                    r = await client.get(f"/{short_code}", follow_redirects=False)
                    if r.status_code != 302:
                        errors += 1
                    cache_header = r.headers.get("x-cache", "")
                    if cache_header == "HIT":
                        cache_hits += 1
                    elif cache_header == "MISS":
                        cache_misses += 1
                except httpx.HTTPError:
                    errors += 1
                finally:
                    latencies_ms.append((time.perf_counter() - t0) * 1000)

        start = time.perf_counter()
        await asyncio.gather(*(hit_once() for _ in range(total_requests)))
        elapsed = time.perf_counter() - start

        latencies_ms.sort()
        print(f"Completed in {elapsed:.2f}s ({total_requests / max(elapsed, 1e-6):.1f} req/s)")
        print(f"p50={percentile(latencies_ms, 50):.2f}ms  p95={percentile(latencies_ms, 95):.2f}ms  p99={percentile(latencies_ms, 99):.2f}ms  avg={statistics.mean(latencies_ms):.2f}ms")
        print(f"Cache HIT={cache_hits}  MISS={cache_misses}  errors={errors}")

        # Clean up benchmark link so local DB stays tidy.
        await client.delete(f"/api/v1/urls/{short_code}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark minilink redirect latency.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=20)
    args = parser.parse_args()
    asyncio.run(run_benchmark(args.base_url, args.requests, args.concurrency))


if __name__ == "__main__":
    main()
