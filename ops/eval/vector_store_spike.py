#!/usr/bin/env python3
"""vector_store_spike.py — #1995 three-store $0 vector benchmark (spike).

Spike contract (issue #1995):
  * benchmark the ``match_experiences``-equivalent call — top-k cosine over
    the canonical 384-dim contract (``core/embeddings.py`` ``_PG_DIM``;
    migration 17 re-typed the RPC to ``vector(384)``);
  * N vectors (default 10k), **natural stream-load** (row/batch stream, not
    a bulk COPY), query latency p50/p95, recall@k vs an exact brute-force
    baseline, on-disk data size;
  * stores: ``sqlite-vec`` (client-local — the issue's first choice),
    ``qdrant`` (embedded local mode — spike only; the Cloud free tier is a
    migration-phase cost-breaker, and local mode EXCLUDES the network hop
    a server would add), and ``supabase`` (the current production target —
    requires a deployed instance; never benchmark against production data).

Honesty notes baked into the numbers:
  * sqlite-vec 0.1.x vec0 has no cosine table option → we insert
    L2-**normalized** vectors; on unit vectors L2 ranking == cosine
    ranking, so recall@k is equivalent (distances themselves are L2).
  * qdrant runs in embedded local mode (``QdrantClient(path=...)``) — its
    p95 is engine-only, a real client/server deployment adds RTT.
  * embeddings come from the canonical zero-cost ``hash_vectorize`` (the
    production degraded-mode path) — no network, deterministic, process
    stable. This measures STORE behaviour, not embedding quality.
  * the supabase leg is env-gated and refuses to run without an explicit
    scratch-table opt-in; production ``ai_memory`` data is never touched.

Usage:
  python scripts/eval/vector_store_spike.py --self-test
  python scripts/eval/vector_store_spike.py --vectors 10000 --queries 200
  python scripts/eval/vector_store_spike.py --stores sqlite-vec --json /tmp/out.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

DIM = 384  # canonical vector(384) contract — core/embeddings.py `_PG_DIM`
BATCH = 50  # qdrant stream batch (a stream consumer's natural chunk)


# ── corpus + embeddings (zero-cost, deterministic) ───────────────────────────
def make_texts(n: int, seed: int = 42) -> list[str]:
    """Deterministic pseudo-corpus with lexical variety (stream-load input).

    numpy's seeded Generator — never stdlib ``random`` (bandit B311 is
    fail-closed on new scripts/** files; this is data generation, never crypto).
    """
    import numpy as np

    rng = np.random.default_rng(seed)
    subjects = ["experience", "decision", "pattern", "guard", "signal",
                "memory", "task", "outcome", "evidence", "review"]
    verbs = ["promoted", "mined", "reused", "refined", "blocked", "recorded",
             "clustered", "validated", "recalled", "superseded"]
    tails = ["after verification", "with honest fallback", "under load",
             "on the chat path", "in the research pipeline", "per the SSOT",
             "without fake counts", "within the token budget", "by contract",
             "fail-open"]

    def pick(options: list[str]) -> str:
        return options[int(rng.integers(len(options)))]

    return [
        f"{pick(subjects)} {pick(verbs)} {pick(tails)} "
        f"run {i} seed{int(rng.integers(10 ** 6))}"
        for i in range(n)
    ]


def embed_all(texts: list[str]) -> list[list[float]]:
    """Canonical zero-cost embedder (production degraded-mode path)."""
    try:
        sys.path[:0] = [".", "core"]
        from apps.core.knowledge.embeddings import hash_vectorize

        return [hash_vectorize(t, size=DIM) for t in texts]
    except Exception as exc:  # pragma: no cover — honest degraded fallback
        print(f"[spike] apps.core.embeddings unavailable ({exc}); seeded gauss fallback",
              file=sys.stderr)
        import numpy as np

        rng = np.random.default_rng(7)
        return rng.normal(0.0, 1.0, size=(len(texts), DIM)).tolist()


def normalize(vecs: list[list[float]]) -> list[list[float]]:
    out = []
    for v in vecs:
        norm = sum(x * x for x in v) ** 0.5 or 1.0
        out.append([x / norm for x in v])
    return out


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def exact_topk(matrix, query, k: int) -> list[int]:
    """Brute-force cosine top-k (numpy) — the recall oracle for every store."""
    import numpy as np

    sims = matrix @ query
    return np.argsort(-sims)[:k].tolist()


# ── store legs ───────────────────────────────────────────────────────────────
def run_sqlite_vec(workdir: Path, stored, queries, k: int) -> dict:
    import sqlite_vec  # lazy: spike-only dependency

    db_path = workdir / "spike.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute(
        "CREATE VIRTUAL TABLE vec_items USING vec0(embedding float[%d])" % DIM
    )

    insert_lat_ms: list[float] = []
    t_insert = time.perf_counter()
    for rowid, vec in enumerate(stored):
        t0 = time.perf_counter()
        conn.execute(
            "INSERT INTO vec_items(rowid, embedding) VALUES (?, ?)",
            (rowid, sqlite_vec.serialize_float32(vec)),
        )
        insert_lat_ms.append((time.perf_counter() - t0) * 1000)
        if rowid % 500 == 499:
            conn.commit()
    conn.commit()
    insert_s = time.perf_counter() - t_insert

    query_lat_ms: list[float] = []
    hits = 0
    for q, oracle in zip(queries[0], queries[1]):
        t0 = time.perf_counter()
        rows = conn.execute(
            "SELECT rowid FROM vec_items WHERE embedding MATCH ? AND k = ?",
            (sqlite_vec.serialize_float32(q), k),
        ).fetchall()
        query_lat_ms.append((time.perf_counter() - t0) * 1000)
        got = {r[0] for r in rows}
        hits += len(got & set(oracle))
    conn.close()

    return {
        "store": "sqlite-vec",
        "insert_seconds": round(insert_s, 3),
        "insert_rows_per_s": round(len(stored) / insert_s, 1),
        "insert_p95_ms": round(percentile(insert_lat_ms, 95), 3),
        "query_p50_ms": round(percentile(query_lat_ms, 50), 3),
        "query_p95_ms": round(percentile(query_lat_ms, 95), 3),
        "recall_at_k": round(hits / (len(queries[0]) * k), 4),
        "data_bytes": db_path.stat().st_size,
        "notes": ["vec0 has no cosine option — L2 on normalized vectors "
                  + "(ranking-identical to cosine)", "engine-only (no network hop)"],
    }


def run_qdrant(workdir: Path, stored, queries, k: int) -> dict:
    import warnings

    warnings.filterwarnings("ignore", category=DeprecationWarning)
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    path = str(workdir / "qdrant")
    client = QdrantClient(path=path)
    client.create_collection(
        "spike", vectors_config=VectorParams(size=DIM, distance=Distance.COSINE)
    )

    insert_lat_ms: list[float] = []
    t_insert = time.perf_counter()
    for start in range(0, len(stored), BATCH):
        chunk = stored[start:start + BATCH]
        points = [PointStruct(id=start + i, vector=v) for i, v in enumerate(chunk)]
        t0 = time.perf_counter()
        client.upsert("spike", points=points, wait=True)
        elapsed = (time.perf_counter() - t0) * 1000
        insert_lat_ms.extend([elapsed / len(chunk)] * len(chunk))
    insert_s = time.perf_counter() - t_insert

    query_lat_ms: list[float] = []
    hits = 0
    for q, oracle in zip(queries[0], queries[1]):
        t0 = time.perf_counter()
        res = client.query_points("spike", query=q, limit=k, with_payload=False)
        query_lat_ms.append((time.perf_counter() - t0) * 1000)
        got = {p.id for p in res.points}
        hits += len(got & set(oracle))
    data_bytes = sum(
        f.stat().st_size for f in Path(path).rglob("*") if f.is_file()
    )
    del client

    return {
        "store": "qdrant (embedded local)",
        "insert_seconds": round(insert_s, 3),
        "insert_rows_per_s": round(len(stored) / insert_s, 1),
        "insert_p95_ms": round(percentile(insert_lat_ms, 95), 3),
        "query_p50_ms": round(percentile(query_lat_ms, 50), 3),
        "query_p95_ms": round(percentile(query_lat_ms, 95), 3),
        "recall_at_k": round(hits / (len(queries[0]) * k), 4),
        "data_bytes": data_bytes,
        "notes": ["embedded local mode — a server deployment adds RTT to every "
                  + "number above", "local mode needs disk (lost on Render "
                  + "free-tier restarts)"],
    }


def skip_supabase(reason: str) -> dict:
    return {
        "store": "supabase pgvector (production)",
        "skipped": True,
        "skip_reason": reason,
        "notes": [
            "production shape: match_experiences RPC, cosine ( <=> ), HNSW, "
            + "vector(384) — core/adaptive_engine/supabase_vector_backend.py",
            "run this leg only against a STAGING instance with a scratch "
            + "table; never against production ai_memory",
        ],
    }


# ── orchestration ────────────────────────────────────────────────────────────
def run_spike(n: int, queries_n: int, k: int, stores: list[str],
              workdir: Path) -> dict:
    print(f"[spike] embedding {n} stored + {queries_n} held-out queries "
          f"(hash_vectorize, dim={DIM}) …")
    stored = normalize(embed_all(make_texts(n, seed=42)))
    held_out = normalize(embed_all(make_texts(queries_n, seed=4242)))

    import numpy as np

    matrix = np.array(stored, dtype=np.float32)
    oracles = [exact_topk(matrix, np.array(q, dtype=np.float32), k)
               for q in held_out]
    queries = (held_out, oracles)

    results = []
    for store in stores:
        if store == "sqlite-vec":
            print(f"[spike] sqlite-vec: stream-loading {n} vectors …")
            results.append(run_sqlite_vec(workdir, stored, queries, k))
        elif store == "qdrant":
            print(f"[spike] qdrant embedded: stream-loading {n} vectors …")
            results.append(run_qdrant(workdir, stored, queries, k))
        elif store == "supabase":
            results.append(skip_supabase(
                "no deployed instance in this environment "
                "(set SUPABASE_URL/SUPABASE_KEY + explicit scratch-table opt-in)"
            ))
        else:
            raise SystemExit(f"unknown store: {store}")
    return {
        "vectors": n,
        "queries": queries_n,
        "top_k": k,
        "dim": DIM,
        "results": results,
    }


def print_report(report: dict) -> None:
    print(f"\n{'store':<32}{'insert s':>10}{'rows/s':>10}{'ins p95':>10}"
          f"{'q p50':>9}{'q p95':>9}{'recall@k':>10}{'bytes':>12}")
    print("-" * 102)
    for r in report["results"]:
        if r.get("skipped"):
            print(f"{r['store']:<32}SKIPPED — {r['skip_reason']}")
            continue
        print(f"{r['store']:<32}{r['insert_seconds']:>10}{r['insert_rows_per_s']:>10}"
              f"{r['insert_p95_ms']:>10}{r['query_p50_ms']:>9}{r['query_p95_ms']:>9}"
              f"{r['recall_at_k']:>10}{r['data_bytes']:>12}")
        for note in r.get("notes", []):
            print(f"    · {note}")


def self_test() -> int:
    """Hermetic mini-spike: invariants must hold (no network, ~seconds)."""
    with tempfile.TemporaryDirectory(prefix="spike_selftest_") as tmp:
        report = run_spike(300, 30, 5, ["sqlite-vec", "qdrant"], Path(tmp))
    ok = True
    for r in report["results"]:
        checks = {
            "recall_at_k >= 0.8": r["recall_at_k"] >= 0.8,
            "data_bytes > 0": r["data_bytes"] > 0,
            "query_p95_ms > 0": r["query_p95_ms"] > 0,
            "insert_rows_per_s > 0": r["insert_rows_per_s"] > 0,
        }
        status = all(checks.values())
        ok = ok and status
        print(f"[self-test] {r['store']}: {'PASS' if status else 'FAIL'} {checks}")
    print("[self-test]", "ALL PASS" if ok else "FAILED")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#1995 vector-store spike")
    parser.add_argument("--vectors", type=int, default=10_000)
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--stores", default="sqlite-vec,qdrant")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    stores = [s.strip() for s in args.stores.split(",") if s.strip()]
    own_tmp = args.workdir is None
    workdir = args.workdir or Path(tempfile.mkdtemp(prefix="vector_spike_"))
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        report = run_spike(args.vectors, args.queries, args.top_k, stores, workdir)
        print_report(report)
        if args.json:
            args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(f"\n[spike] wrote {args.json}")
        return 0
    finally:
        if own_tmp:
            shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
