# LinProof

Local Wing-Gong-Lowe (WGL) linearizability verifier, consistency hierarchy auditor, minimal conflict-witness extractor, and distributed fault simulator workbench.

## Problem Solved

Reasoning about concurrency bugs in distributed storage, locks, caches, and queues is notoriously error-prone: overlapping client intervals make it hard to tell whether a trace is genuinely linearizable, sequentially consistent, causally consistent, or broken—and even harder to isolate *which* operations caused a violation.

**LinProof** runs 100% locally with zero external dependencies (Python standard library + vanilla HTML/CSS/SVG/JS) to:
- Prove linearizability via exact iterative Wing-Gong-Lowe (WGL) state-space search with Herlihy & Wing key-compositional partitioning and compute exact linearization timestamps within every operation's `[start, end]` interval.
- Classify non-linearizable traces across the consistency hierarchy (**Linearizability**, **Sequential Consistency**, **Causal Consistency**, and session guarantees: **Read-Your-Writes**, **Monotonic Reads**).
- Extract a **data-flow-preserving 1-minimal unsatisfiable subhistory (MUS)** witness and classify the root anomaly (stale read, thin-air read, future read, CAS conflict, split-brain double acquire, FIFO reordering, lost update).
- Reproduce real distributed-system bugs via 5 interactive fault-protocol simulators and empirically verify protocol repairs across multiple random seeds.

## Key Features

- **6 Sequential Object Models:** `kv` (Read/Write register), `cas_kv` (Compare-And-Swap register), `mutex` (distributed lease lock), `queue` (FIFO queue), `set` (concurrent set), and `counter` (atomic counter/balance).
- **Indeterminate `:info` Crash/Timeout Semantics:** Handles Jepsen/WGL indeterminate operations (`status="info"` / `end=None`) that may or may not have taken effect.
- **Multi-Format Importer & Exporter:** Import and export histories in LinProof JSON, Porcupine JSON, Jepsen JSONL, and CSV.
- **8 Built-in Benchmark Presets:** Spanning linearizable overlapping executions, sloppy-quorum stale reads, causal-not-sequential divergence, cross-key causal violations, crash/timeout writes, split-brain locks, CAS leader election, and FIFO queue reordering.
- **5 Fault Protocol Simulators with Multi-Seed Repair Verification:**
  - Dynamo-style Quorum KV (`R + W <= N` vs strict quorum + ABD read-repair)
  - Async Primary-Replica Replication (follower reads vs primary reads)
  - Leader Lease Mutex with Clock Skew & GC Pause (without vs with fencing tokens)
  - Cache-Aside Invalidation Race (cache-aside vs versioned write-through)
  - Non-Atomic Read-Modify-Write Counter (RMW vs atomic CAS)
- **Interactive Local Browser Workbench & CLI:** Swimlane SVG timeline with clickable operation inspection, linearization point markers, witness highlighting, and full CLI (`python3 -m linproof`).

## Quick Start

Requires Python 3.9+ (zero third-party packages).

### Launch the Local Browser Workbench

```bash
python3 server.py
```

By default this binds strictly to `127.0.0.1:8765` and opens your browser. Use `--port 8080 --no-open` to customize.

### Command-Line Usage

```bash
# List available object models, benchmark presets, and fault protocols
python3 -m linproof list

# Verify a built-in benchmark preset
python3 -m linproof preset stale_read_quorum
python3 -m linproof preset linearizable_concurrent_kv --json

# Verify a local history file (JSON, Porcupine, Jepsen JSONL, or CSV)
python3 -m linproof check path/to/history.json --model kv

# Simulate a distributed fault protocol and verify its recommended repair across 10 seeds
python3 -m linproof simulate quorum_kv --verify-repair
```

## Actual Test Results

Run the full automated test suite locally:

```bash
python3 tests/run_tests.py
```

Observed results:
- **16 / 16 tests PASS** (`Ran 16 tests in 0.250s — OK`).
- Verified coverage:
  - All 6 object models (`kv`, `cas_kv`, `mutex`, `queue`, `set`, `counter`), including empty histories, multi-key compositional partitioning, and `:info` indeterminate timeout semantics.
  - Data-flow-preserving 1-minimal witness extraction across stale reads, thin-air reads, split-brain mutex double acquires, FIFO queue reordering, and counter lost updates.
  - Full consistency hierarchy separation across presets (`linearizable` > `sequential` > `causal` > `session`/violated).
  - Parser/exporter roundtrips across all 4 formats (`json`, `porcupine`, `jepsen`, `csv`).
  - Empirical multi-seed repair verification across all 5 fault protocols (`5/5` repaired seeds linearizable for every protocol).
  - CLI subcommands (`list`, `preset`) and live `ThreadingHTTPServer` integration tests covering static asset serving, `/api/meta`, `/api/preset`, `/api/analyze`, `/api/simulate`, `/api/verify-repair`, and path-traversal rejection.

## Known Limitations

- **State-Space Complexity:** Linearizability checking is NP-complete in the general case. Each key partition is bounded by `max_states_per_key` (default `200,000` states); histories with very high concurrency on a single key may return `timeout` (indeterminate).
- **Single-Object / Key-Compositional Scope:** Compositional partitioning assumes independent per-key linearizability (sound for all 6 built-in models by Herlihy & Wing's locality theorem, but does not model multi-key ACID transactions like serializable snapshot isolation).
- **Sequential & Causal Heuristics:** Sequential consistency uses bounded DFS with memoization; causal consistency verification focuses on key-value read/write histories and reports non-applicability for non-KV models where reads-from causality is not uniquely defined.
- **No Persistent Storage:** All edits, simulations, and exports remain in-memory/local unless explicitly exported by the user.

## License

MIT License — see [LICENSE](LICENSE).
