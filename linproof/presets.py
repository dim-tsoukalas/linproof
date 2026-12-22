"""Curated real-world concurrency benchmark histories and classic consistency anomalies."""

from __future__ import annotations

from typing import Any, Dict, List

from .models import History, Operation


_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "stale_read_quorum",
        "name": "Stale Read (Sloppy Quorum R+W <= N)",
        "category": "Non-Linearizable",
        "model": "kv",
        "description": (
            "C1 completes write(x, 2) strictly before C2 starts read(x), yet C2 hits a lagging "
            "replica and returns stale value 1. Violates linearizability, but notice it IS "
            "Sequentially Consistent!"
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "write", "key": "x", "args": [1], "result": None, "start": 0, "end": 12, "status": "ok"},
            {"id": "op2", "client": "C1", "op": "write", "key": "x", "args": [2], "result": None, "start": 16, "end": 30, "status": "ok"},
            {"id": "op3", "client": "C2", "op": "read", "key": "x", "args": [], "result": 1, "start": 38, "end": 52, "status": "ok"},
            {"id": "op4", "client": "C3", "op": "read", "key": "x", "args": [], "result": 2, "start": 44, "end": 62, "status": "ok"},
        ],
    },
    {
        "id": "linearizable_concurrent_kv",
        "name": "Linearizable Overlapping KV Execution",
        "category": "Linearizable",
        "model": "kv",
        "description": (
            "Three clients execute heavily overlapping reads and writes on x. Even though C2 reads 1 "
            "while write(x, 2) is already in-flight, valid linearization points exist inside every interval."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "write", "key": "x", "args": [1], "result": None, "start": 0, "end": 20, "status": "ok"},
            {"id": "op2", "client": "C2", "op": "read", "key": "x", "args": [], "result": 1, "start": 10, "end": 38, "status": "ok"},
            {"id": "op3", "client": "C3", "op": "write", "key": "x", "args": [2], "result": None, "start": 18, "end": 48, "status": "ok"},
            {"id": "op4", "client": "C1", "op": "read", "key": "x", "args": [], "result": 2, "start": 32, "end": 58, "status": "ok"},
            {"id": "op5", "client": "C2", "op": "read", "key": "x", "args": [], "result": 2, "start": 50, "end": 70, "status": "ok"},
        ],
    },
    {
        "id": "causal_not_sequential",
        "name": "Causally Consistent, NOT Sequentially Consistent",
        "category": "Consistency Hierarchy",
        "model": "kv",
        "description": (
            "Classic PRAM / Causal divergence: C1 writes x=1 and C2 concurrently writes x=2. "
            "C3 observes (1 then 2), while C4 observes (2 then 1). Satisfies Causal Consistency "
            "because the two writes are concurrent, but violates Sequential Consistency & Linearizability."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "write", "key": "x", "args": [1], "result": None, "start": 0, "end": 12, "status": "ok"},
            {"id": "op2", "client": "C2", "op": "write", "key": "x", "args": [2], "result": None, "start": 2, "end": 14, "status": "ok"},
            {"id": "op3", "client": "C3", "op": "read", "key": "x", "args": [], "result": 1, "start": 20, "end": 30, "status": "ok"},
            {"id": "op4", "client": "C3", "op": "read", "key": "x", "args": [], "result": 2, "start": 36, "end": 46, "status": "ok"},
            {"id": "op5", "client": "C4", "op": "read", "key": "x", "args": [], "result": 2, "start": 22, "end": 32, "status": "ok"},
            {"id": "op6", "client": "C4", "op": "read", "key": "x", "args": [], "result": 1, "start": 38, "end": 48, "status": "ok"},
        ],
    },
    {
        "id": "causal_violation_cross_key",
        "name": "Cross-Key Causal Overwrite Violation",
        "category": "Causal Anomaly",
        "model": "kv",
        "description": (
            "C1 writes msg='hello' then sets ready=true. C2 reads ready=true (establishing a causal link) "
            "and then reads msg=nil! Breaks Causal Consistency, Sequential Consistency, and Linearizability."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "write", "key": "msg", "args": ["hello"], "result": None, "start": 0, "end": 10, "status": "ok"},
            {"id": "op2", "client": "C1", "op": "write", "key": "ready", "args": [True], "result": None, "start": 14, "end": 24, "status": "ok"},
            {"id": "op3", "client": "C2", "op": "read", "key": "ready", "args": [], "result": True, "start": 28, "end": 38, "status": "ok"},
            {"id": "op4", "client": "C2", "op": "read", "key": "msg", "args": [], "result": None, "start": 42, "end": 54, "status": "ok"},
        ],
    },
    {
        "id": "timeout_info_crash_recovery",
        "name": "Indeterminate Crash / Timeout (:info) Write",
        "category": "Timeout Semantics",
        "model": "kv",
        "description": (
            "C1's write(x, 42) times out (status='info' — client never got a response). Later C2 reads 42! "
            "Under Jepsen/WGL semantics, this IS Linearizable because the timed-out write may have committed "
            "before C2's read."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "write", "key": "x", "args": [10], "result": None, "start": 0, "end": 12, "status": "ok"},
            {"id": "op2", "client": "C1", "op": "write", "key": "x", "args": [42], "result": None, "start": 18, "end": None, "status": "info"},
            {"id": "op3", "client": "C2", "op": "read", "key": "x", "args": [], "result": 10, "start": 16, "end": 30, "status": "ok"},
            {"id": "op4", "client": "C3", "op": "read", "key": "x", "args": [], "result": 42, "start": 34, "end": 48, "status": "ok"},
            {"id": "op5", "client": "C2", "op": "read", "key": "x", "args": [], "result": 42, "start": 52, "end": 64, "status": "ok"},
        ],
    },
    {
        "id": "split_brain_mutex",
        "name": "Split-Brain Distributed Lock (Double Acquire)",
        "category": "Locking Anomaly",
        "model": "mutex",
        "description": (
            "C1 acquires lock-A and stalls during a GC pause; C2 also receives acquire()->true before "
            "C1 releases. LinProof extracts the exact 2-operation mutual exclusion violation witness."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "acquire", "key": "lock-A", "args": [], "result": True, "start": 0, "end": 12, "status": "ok"},
            {"id": "op2", "client": "C3", "op": "acquire", "key": "lock-A", "args": [], "result": False, "start": 16, "end": 26, "status": "ok"},
            {"id": "op3", "client": "C2", "op": "acquire", "key": "lock-A", "args": [], "result": True, "start": 34, "end": 46, "status": "ok"},
            {"id": "op4", "client": "C1", "op": "release", "key": "lock-A", "args": [], "result": True, "start": 54, "end": 64, "status": "ok"},
            {"id": "op5", "client": "C2", "op": "release", "key": "lock-A", "args": [], "result": True, "start": 70, "end": 80, "status": "ok"},
        ],
    },
    {
        "id": "cas_atomic_election",
        "name": "Linearizable CAS Leader Election",
        "category": "Linearizable",
        "model": "cas_kv",
        "description": (
            "Three nodes race concurrently with cas(leader, nil, node) to elect a single leader. "
            "Exactly one CAS returns true while the others observe false, and subsequent reads agree."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "cas", "key": "leader", "args": [None, "node-1"], "result": False, "start": 0, "end": 24, "status": "ok"},
            {"id": "op2", "client": "C2", "op": "cas", "key": "leader", "args": [None, "node-2"], "result": True, "start": 4, "end": 20, "status": "ok"},
            {"id": "op3", "client": "C3", "op": "cas", "key": "leader", "args": [None, "node-3"], "result": False, "start": 8, "end": 28, "status": "ok"},
            {"id": "op4", "client": "C1", "op": "read", "key": "leader", "args": [], "result": "node-2", "start": 32, "end": 44, "status": "ok"},
            {"id": "op5", "client": "C3", "op": "read", "key": "leader", "args": [], "result": "node-2", "start": 36, "end": 48, "status": "ok"},
        ],
    },
    {
        "id": "fifo_queue_reordering",
        "name": "FIFO Queue Out-of-Order Dequeue",
        "category": "Queue Anomaly",
        "model": "queue",
        "description": (
            "C1 finishes enqueue('A') strictly before C2 starts enqueue('B'), yet C3 dequeues 'B' first! "
            "Violates FIFO queue linearizability."
        ),
        "operations": [
            {"id": "op1", "client": "C1", "op": "enqueue", "key": "jobs", "args": ["A"], "result": None, "start": 0, "end": 12, "status": "ok"},
            {"id": "op2", "client": "C2", "op": "enqueue", "key": "jobs", "args": ["B"], "result": None, "start": 18, "end": 30, "status": "ok"},
            {"id": "op3", "client": "C3", "op": "dequeue", "key": "jobs", "args": [], "result": "B", "start": 34, "end": 46, "status": "ok"},
            {"id": "op4", "client": "C3", "op": "dequeue", "key": "jobs", "args": [], "result": "A", "start": 50, "end": 62, "status": "ok"},
        ],
    },
]


def list_presets() -> List[Dict[str, Any]]:
    return [
        {
            "id": p["id"],
            "name": p["name"],
            "category": p["category"],
            "model": p["model"],
            "description": p["description"],
            "op_count": len(p["operations"]),
        }
        for p in _PRESETS
    ]


def get_preset(preset_id: str) -> History:
    for p in _PRESETS:
        if p["id"] == preset_id:
            ops = [Operation.from_dict(d, default_id=f"op{i + 1}") for i, d in enumerate(p["operations"])]
            return History(
                operations=ops,
                model=p["model"],
                name=p["name"],
                description=p["description"],
            )
    raise ValueError(f"Unknown preset {preset_id!r}. Available: {', '.join(p['id'] for p in _PRESETS)}")
