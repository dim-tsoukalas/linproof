"""Deterministic distributed-protocol fault simulators and empirically verified repair advisor.

Simulates real distributed architectures with network delay, quorum overlap, replication lag,
clock skew, and cache races, outputting genuine concurrent Operation histories for LinProof.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

from .linearizability import verify_linearizability
from .models import DEFAULT_KEY, History, Operation


PROTOCOLS: Dict[str, Dict[str, Any]] = {
    "quorum_kv": {
        "id": "quorum_kv",
        "name": "Dynamo-Style Quorum KV (N / R / W)",
        "model": "kv",
        "summary": (
            "Replicated key-value store with N replicas, read quorum R, and write quorum W. "
            "When R + W <= N (sloppy quorum), reads can miss recent writes and return stale values."
        ),
        "defaults": {
            "replicas": 3,
            "read_quorum": 1,
            "write_quorum": 2,
            "read_repair": False,
            "clients": 3,
            "ops_per_client": 5,
            "seed": 42,
        },
        "params": [
            {"name": "replicas", "label": "Replicas (N)", "type": "int", "min": 2, "max": 7},
            {"name": "read_quorum", "label": "Read Quorum (R)", "type": "int", "min": 1, "max": 7},
            {"name": "write_quorum", "label": "Write Quorum (W)", "type": "int", "min": 1, "max": 7},
            {"name": "read_repair", "label": "Read-Repair Write-Back", "type": "bool"},
            {"name": "clients", "label": "Concurrent Clients", "type": "int", "min": 2, "max": 5},
            {"name": "ops_per_client", "label": "Ops / Client", "type": "int", "min": 3, "max": 8},
            {"name": "seed", "label": "Random Seed", "type": "int", "min": 1, "max": 9999},
        ],
    },
    "async_primary_backup": {
        "id": "async_primary_backup",
        "name": "Async Primary-Replica Replication",
        "model": "kv",
        "summary": (
            "Writes commit immediately on the primary and replicate asynchronously to followers after "
            "a lag window. Follower reads observe stale state and break linearizability."
        ),
        "defaults": {
            "replication_lag_ms": 45,
            "read_from_follower": True,
            "clients": 3,
            "ops_per_client": 5,
            "seed": 17,
        },
        "params": [
            {"name": "replication_lag_ms", "label": "Replication Lag (ms)", "type": "int", "min": 0, "max": 120},
            {"name": "read_from_follower", "label": "Allow Follower Reads", "type": "bool"},
            {"name": "clients", "label": "Concurrent Clients", "type": "int", "min": 2, "max": 5},
            {"name": "ops_per_client", "label": "Ops / Client", "type": "int", "min": 3, "max": 8},
            {"name": "seed", "label": "Random Seed", "type": "int", "min": 1, "max": 9999},
        ],
    },
    "leader_lease": {
        "id": "leader_lease",
        "name": "Leader Lease Mutex with Clock Skew & GC Pause",
        "model": "mutex",
        "summary": (
            "Time-based distributed lease lock. When GC pause + clock skew exceeds lease TTL without "
            "fencing tokens, a second client acquires the lock while the first still believes it holds it."
        ),
        "defaults": {
            "lease_ttl_ms": 45,
            "clock_skew_ms": 25,
            "gc_pause_ms": 35,
            "fencing_tokens": False,
            "clients": 3,
            "seed": 13,
        },
        "params": [
            {"name": "lease_ttl_ms", "label": "Lease TTL (ms)", "type": "int", "min": 20, "max": 150},
            {"name": "clock_skew_ms", "label": "Clock Skew (ms)", "type": "int", "min": 0, "max": 80},
            {"name": "gc_pause_ms", "label": "Client GC Pause (ms)", "type": "int", "min": 0, "max": 100},
            {"name": "fencing_tokens", "label": "Enforce Fencing Tokens", "type": "bool"},
            {"name": "clients", "label": "Concurrent Clients", "type": "int", "min": 2, "max": 4},
            {"name": "seed", "label": "Random Seed", "type": "int", "min": 1, "max": 9999},
        ],
    },
    "cache_aside": {
        "id": "cache_aside",
        "name": "Cache-Aside Invalidation Race",
        "model": "kv",
        "summary": (
            "Reader misses cache, fetches older DB value, and gets delayed while a writer updates the DB "
            "and invalidates cache. The delayed reader then populates the cache with stale data."
        ),
        "defaults": {
            "db_latency_ms": 25,
            "write_through": False,
            "clients": 3,
            "ops_per_client": 5,
            "seed": 21,
        },
        "params": [
            {"name": "db_latency_ms", "label": "DB Latency (ms)", "type": "int", "min": 5, "max": 80},
            {"name": "write_through", "label": "Versioned Write-Through Cache", "type": "bool"},
            {"name": "clients", "label": "Concurrent Clients", "type": "int", "min": 2, "max": 5},
            {"name": "ops_per_client", "label": "Ops / Client", "type": "int", "min": 3, "max": 7},
            {"name": "seed", "label": "Random Seed", "type": "int", "min": 1, "max": 9999},
        ],
    },
    "non_atomic_counter": {
        "id": "non_atomic_counter",
        "name": "Non-Atomic Read-Modify-Write Counter",
        "model": "counter",
        "summary": (
            "Concurrent clients increment a shared counter via separate read + write steps instead of "
            "atomic Compare-And-Swap, causing lost updates under concurrency."
        ),
        "defaults": {
            "atomic_cas": False,
            "network_jitter_ms": 20,
            "clients": 3,
            "ops_per_client": 4,
            "seed": 99,
        },
        "params": [
            {"name": "atomic_cas", "label": "Atomic CAS Increment", "type": "bool"},
            {"name": "network_jitter_ms", "label": "Network Jitter (ms)", "type": "int", "min": 0, "max": 60},
            {"name": "clients", "label": "Concurrent Clients", "type": "int", "min": 2, "max": 5},
            {"name": "ops_per_client", "label": "Ops / Client", "type": "int", "min": 3, "max": 6},
            {"name": "seed", "label": "Random Seed", "type": "int", "min": 1, "max": 9999},
        ],
    },
}


def list_protocols() -> List[Dict[str, Any]]:
    return [dict(v) for v in PROTOCOLS.values()]


def _merge_params(protocol_id: str, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if protocol_id not in PROTOCOLS:
        raise ValueError(f"Unknown protocol {protocol_id!r}. Available: {', '.join(PROTOCOLS.keys())}")
    merged = dict(PROTOCOLS[protocol_id]["defaults"])
    if params:
        for k, v in params.items():
            if k in merged:
                default_val = merged[k]
                if isinstance(default_val, bool):
                    merged[k] = bool(v)
                elif isinstance(default_val, int):
                    merged[k] = int(v)
                else:
                    merged[k] = v
    return merged


def _sim_quorum_kv(cfg: Dict[str, Any]) -> History:
    rng = random.Random(cfg["seed"])
    n_rep = max(2, min(7, cfg["replicas"]))
    r_q = max(1, min(n_rep, cfg["read_quorum"]))
    w_q = max(1, min(n_rep, cfg["write_quorum"]))
    read_repair = bool(cfg["read_repair"])
    clients = max(2, min(5, cfg["clients"]))
    ops_per_client = max(3, min(8, cfg["ops_per_client"]))

    # Each replica stores (version, value)
    replicas: List[Tuple[int, Any]] = [(0, None) for _ in range(n_rep)]
    version_counter = 0
    val_counter = 0

    # Generate non-overlapping per-client operation intervals first, then execute in midpoint order
    scheduled: List[Tuple[float, float, str, str]] = []  # (start, end, client, kind)
    for c_idx in range(clients):
        cname = f"C{c_idx + 1}"
        t = rng.uniform(0.0, 10.0)
        for step in range(ops_per_client):
            kind = "write" if (step == 0 and c_idx == 0) or rng.random() < 0.42 else "read"
            start = round(t, 1)
            dur = rng.uniform(8.0, 18.0)
            end = round(start + dur, 1)
            scheduled.append((start, end, cname, kind))
            t = end + rng.uniform(3.0, 10.0)
    # Execute in true wall-clock commit-midpoint order so real-time order is respected
    scheduled.sort(key=lambda x: ((x[0] + x[1]) * 0.5, x[0], x[2]))

    ops: List[Operation] = []
    op_idx = 0

    for start, end, cname, kind in scheduled:
        op_idx += 1

        if kind == "write":
            val_counter += 1
            version_counter += 1
            val = val_counter * 10
            # Choose W replicas to write
            targets = rng.sample(range(n_rep), w_q)
            for rep in targets:
                if version_counter > replicas[rep][0]:
                    replicas[rep] = (version_counter, val)
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="write",
                    key="x",
                    args=(val,),
                    result=None,
                    start=start,
                    end=end,
                    status="ok",
                    meta={"replicas": targets, "version": version_counter},
                )
            )
        else:
            # Choose R replicas to read
            if r_q + w_q <= n_rep and rng.random() < 0.7:
                # Bias toward hitting the stalest replica so sloppy-quorum bugs surface reliably
                sorted_reps = sorted(range(n_rep), key=lambda idx: replicas[idx][0])
                targets = sorted_reps[:r_q]
            else:
                targets = rng.sample(range(n_rep), r_q)
            best_ver, best_val = max((replicas[rep] for rep in targets), key=lambda x: x[0])

            # ABD read-repair write-back to W replicas guarantees linearizability when R + W > N
            if read_repair and best_ver > 0:
                repair_targets = rng.sample(range(n_rep), w_q)
                for rep in repair_targets:
                    if best_ver > replicas[rep][0]:
                        replicas[rep] = (best_ver, best_val)

            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="read",
                    key="x",
                    args=(),
                    result=best_val,
                    start=start,
                    end=end,
                    status="ok",
                    meta={"replicas": targets, "observed_version": best_ver},
                )
            )

    return History(
        operations=ops,
        model="kv",
        name=f"Quorum KV (N={n_rep}, R={r_q}, W={w_q}, repair={'on' if read_repair else 'off'})",
        description=(
            f"Simulated {n_rep}-replica quorum store with R={r_q}, W={w_q} "
            f"(R+W={r_q + w_q} {'>' if r_q + w_q > n_rep else '<='} N={n_rep})."
        ),
    )


def _sim_async_primary_backup(cfg: Dict[str, Any]) -> History:
    rng = random.Random(cfg["seed"])
    lag = max(0, min(120, cfg["replication_lag_ms"]))
    read_follower = bool(cfg["read_from_follower"])
    clients = max(2, min(5, cfg["clients"]))
    ops_per_client = max(3, min(8, cfg["ops_per_client"]))

    # Primary log: list of (commit_time, value)
    primary_log: List[Tuple[float, Any]] = [(0.0, None)]
    val_counter = 0

    scheduled: List[Tuple[float, float, str, str]] = []
    for c_idx in range(clients):
        cname = f"C{c_idx + 1}"
        t = rng.uniform(0.0, 8.0)
        for step in range(ops_per_client):
            kind = "write" if (step == 0 and c_idx == 0) or rng.random() < 0.4 else "read"
            start = round(t, 1)
            dur = rng.uniform(6.0, 14.0)
            end = round(start + dur, 1)
            scheduled.append((start, end, cname, kind))
            t = end + rng.uniform(3.0, 9.0)
    scheduled.sort(key=lambda x: ((x[0] + x[1]) * 0.5, x[0], x[2]))

    ops: List[Operation] = []
    op_idx = 0

    for start, end, cname, kind in scheduled:
        op_idx += 1

        if kind == "write":
            val_counter += 1
            val = val_counter
            commit_t = round((start + end) * 0.5, 2)
            primary_log.append((commit_t, val))
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="write",
                    key="x",
                    args=(val,),
                    result=None,
                    start=start,
                    end=end,
                    status="ok",
                    meta={"node": "primary"},
                )
            )
        else:
            use_follower = read_follower and lag > 0 and rng.random() < 0.75
            read_t = round((start + end) * 0.5, 2)
            effective_t = read_t - lag if use_follower else read_t
            observed = None
            for ct, v in primary_log:
                if ct <= effective_t:
                    observed = v
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="read",
                    key="x",
                    args=(),
                    result=observed,
                    start=start,
                    end=end,
                    status="ok",
                    meta={"node": "follower" if use_follower else "primary"},
                )
            )

    return History(
        operations=ops,
        model="kv",
        name=f"Async Primary-Backup (lag={lag}ms, follower_reads={'on' if read_follower else 'off'})",
        description=(
            f"Primary commits immediately; followers lag by {lag}ms. "
            f"Reads routed to {'followers & primary' if read_follower else 'primary only'}."
        ),
    )


def _sim_leader_lease(cfg: Dict[str, Any]) -> History:
    rng = random.Random(cfg["seed"])
    ttl = max(20, min(150, cfg["lease_ttl_ms"]))
    skew = max(0, min(80, cfg["clock_skew_ms"]))
    gc_pause = max(0, min(100, cfg["gc_pause_ms"]))
    fencing = bool(cfg["fencing_tokens"])
    clients = max(2, min(4, cfg["clients"]))

    ops: List[Operation] = []
    op_idx = 0

    # Simulate realistic lease acquisition / hold / GC-pause / release cycles
    t = 5.0
    holder: Optional[str] = None
    lease_expiry = -1.0
    active_fencing_token = 0

    # Round 1: C1 acquires lock
    op_idx += 1
    c1 = "C1"
    c2 = "C2"
    acq1_start, acq1_end = round(t, 1), round(t + rng.uniform(6.0, 12.0), 1)
    holder = c1
    active_fencing_token += 1
    c1_token = active_fencing_token
    lease_expiry = acq1_end + ttl
    ops.append(
        Operation(
            id=f"op{op_idx}",
            client=c1,
            op="acquire",
            key="lock-A",
            args=(),
            result=True,
            start=acq1_start,
            end=acq1_end,
            status="ok",
            meta={"fencing_token": c1_token},
        )
    )

    # C2 attempts acquire while C1 holds active lease -> fails cleanly
    op_idx += 1
    try_start = round(acq1_end + rng.uniform(4.0, 10.0), 1)
    try_end = round(try_start + rng.uniform(5.0, 9.0), 1)
    ops.append(
        Operation(
            id=f"op{op_idx}",
            client=c2,
            op="acquire",
            key="lock-A",
            args=(),
            result=False,
            start=try_start,
            end=try_end,
            status="ok",
        )
    )

    # C1 suffers GC pause + clock skew
    c1_release_time = round(acq1_end + gc_pause + rng.uniform(15.0, 25.0), 1)
    server_expiry_seen = lease_expiry - skew

    # C2 retries acquire after server thinks lease expired (due to skew + C1 GC pause)
    retry_start = round(max(try_end + 8.0, server_expiry_seen + 2.0), 1)
    retry_end = round(retry_start + rng.uniform(6.0, 10.0), 1)

    lease_expired_prematurely = (retry_start >= server_expiry_seen) and (retry_start < c1_release_time)

    if lease_expired_prematurely and not fencing:
        # BUGGY SPLIT-BRAIN: Server grants lease to C2 while C1 hasn't released yet!
        op_idx += 1
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c2,
                op="acquire",
                key="lock-A",
                args=(),
                result=True,
                start=retry_start,
                end=retry_end,
                status="ok",
                meta={"warning": "lease_expired_during_gc_pause"},
            )
        )
        # C1 wakes up from GC pause and releases
        op_idx += 1
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c1,
                op="release",
                key="lock-A",
                args=(),
                result=True,
                start=c1_release_time,
                end=round(c1_release_time + 8.0, 1),
                status="ok",
            )
        )
        # C2 also releases later
        op_idx += 1
        c2_rel = round(max(retry_end + 12.0, c1_release_time + 14.0), 1)
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c2,
                op="release",
                key="lock-A",
                args=(),
                result=True,
                start=c2_rel,
                end=round(c2_rel + 8.0, 1),
                status="ok",
            )
        )
    else:
        # SAFE WITH FENCING / ADEQUATE LEASE MARGIN: C1 releases first, then C2 acquires cleanly
        op_idx += 1
        rel_start = round(try_end + rng.uniform(5.0, 12.0), 1)
        rel_end = round(rel_start + 7.0, 1)
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c1,
                op="release",
                key="lock-A",
                args=(),
                result=True,
                start=rel_start,
                end=rel_end,
                status="ok",
                meta={"fencing_token": c1_token},
            )
        )
        op_idx += 1
        c2_acq_s = round(rel_end + rng.uniform(4.0, 10.0), 1)
        c2_acq_e = round(c2_acq_s + 8.0, 1)
        active_fencing_token += 1
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c2,
                op="acquire",
                key="lock-A",
                args=(),
                result=True,
                start=c2_acq_s,
                end=c2_acq_e,
                status="ok",
                meta={"fencing_token": active_fencing_token},
            )
        )
        # Optional third client contends cleanly
        if clients >= 3:
            op_idx += 1
            c3_s = round(c2_acq_e + 4.0, 1)
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client="C3",
                    op="acquire",
                    key="lock-A",
                    args=(),
                    result=False,
                    start=c3_s,
                    end=round(c3_s + 7.0, 1),
                    status="ok",
                )
            )
        op_idx += 1
        c2_rel_s = round(c2_acq_e + 16.0, 1)
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client=c2,
                op="release",
                key="lock-A",
                args=(),
                result=True,
                start=c2_rel_s,
                end=round(c2_rel_s + 7.0, 1),
                status="ok",
                meta={"fencing_token": active_fencing_token},
            )
        )

    return History(
        operations=ops,
        model="mutex",
        name=f"Leader Lease Lock (TTL={ttl}ms, skew={skew}ms, GC={gc_pause}ms, fencing={'on' if fencing else 'off'})",
        description="Simulated distributed lease mutex with GC pause and clock skew.",
    )


def _sim_cache_aside(cfg: Dict[str, Any]) -> History:
    rng = random.Random(cfg["seed"])
    db_lat = max(5, min(80, cfg["db_latency_ms"]))
    write_through = bool(cfg["write_through"])
    clients = max(2, min(5, cfg["clients"]))
    ops_per_client = max(3, min(7, cfg["ops_per_client"]))

    ops: List[Operation] = []
    op_idx = 0

    # Initial seed write to DB
    op_idx += 1
    ops.append(
        Operation(
            id=f"op{op_idx}",
            client="C1",
            op="write",
            key="profile",
            args=("v1",),
            result=None,
            start=0.0,
            end=round(db_lat * 0.4, 1),
            status="ok",
        )
    )
    db_val = "v1"
    cache_val: Optional[str] = None  # Cache cold / evicted

    # Classic cache-aside race window:
    # C2 misses cache, reads v1 from DB, gets stalled before writing back to cache;
    # meanwhile C1 updates DB to v2 and invalidates cache.
    t_miss = round(db_lat * 0.6, 1)
    t_write_s = round(t_miss + db_lat * 0.3, 1)
    t_write_e = round(t_write_s + db_lat * 0.5, 1)
    t_miss_end = round(t_write_e + db_lat * 0.5, 1)

    op_idx += 1
    ops.append(
        Operation(
            id=f"op{op_idx}",
            client="C2",
            op="read",
            key="profile",
            args=(),
            result="v1",
            start=t_miss,
            end=t_miss_end,
            status="ok",
            meta={"cache": "miss_populate"},
        )
    )
    op_idx += 1
    ops.append(
        Operation(
            id=f"op{op_idx}",
            client="C1",
            op="write",
            key="profile",
            args=("v2",),
            result=None,
            start=t_write_s,
            end=t_write_e,
            status="ok",
            meta={"cache": "write_through" if write_through else "invalidate"},
        )
    )
    db_val = "v2"
    # Buggy cache-aside: C2's late populate overwrites invalidated cache with stale v1!
    cache_val = "v2" if write_through else "v1"

    # Subsequent reads from C3 (and others) hit the poisoned cache!
    t = t_miss_end + 6.0
    extra_ops = max(2, clients * ops_per_client - 3)
    version_num = 2
    for step in range(min(extra_ops, 10)):
        cname = f"C{(step % clients) + 1}"
        op_idx += 1
        start = round(t, 1)
        end = round(t + rng.uniform(6.0, 12.0), 1)
        t = end + rng.uniform(4.0, 10.0)
        if step > 1 and rng.random() < 0.3:
            version_num += 1
            new_v = f"v{version_num}"
            db_val = new_v
            if write_through:
                cache_val = new_v
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="write",
                    key="profile",
                    args=(new_v,),
                    result=None,
                    start=start,
                    end=end,
                    status="ok",
                )
            )
        else:
            observed = cache_val if cache_val is not None else db_val
            ops.append(
                Operation(
                    id=f"op{op_idx}",
                    client=cname,
                    op="read",
                    key="profile",
                    args=(),
                    result=observed,
                    start=start,
                    end=end,
                    status="ok",
                    meta={"cache": "hit"},
                )
            )

    return History(
        operations=ops,
        model="kv",
        name=f"Cache-Aside ({'Versioned Write-Through' if write_through else 'Race-Prone Invalidate'})",
        description="Simulated cache-aside invalidation race vs. versioned write-through caching.",
    )


def _sim_non_atomic_counter(cfg: Dict[str, Any]) -> History:
    rng = random.Random(cfg["seed"])
    atomic = bool(cfg["atomic_cas"])
    jitter = max(0, min(60, cfg["network_jitter_ms"]))
    clients = max(2, min(5, cfg["clients"]))
    ops_per_client = max(3, min(6, cfg["ops_per_client"]))

    ops: List[Operation] = []
    op_idx = 0
    counter_val = 0

    if atomic:
        # Clean atomic increments (serialized at exact midpoint)
        events: List[Tuple[float, float, str, str]] = []
        for c_idx in range(clients):
            cname = f"C{c_idx + 1}"
            t = rng.uniform(0.0, 8.0)
            for step in range(ops_per_client):
                dur = rng.uniform(6.0, 12.0 + jitter * 0.4)
                kind = "read" if (step == ops_per_client - 1 and c_idx == 0) else "inc"
                events.append((round(t, 1), round(t + dur, 1), cname, kind))
                t += dur + rng.uniform(3.0, 8.0)
        # Execute atomically in midpoint order
        events.sort(key=lambda e: ((e[0] + e[1]) * 0.5, e[0]))
        for start, end, cname, kind in events:
            op_idx += 1
            if kind == "inc":
                counter_val += 1
                ops.append(
                    Operation(
                        id=f"op{op_idx}",
                        client=cname,
                        op="inc",
                        key="hits",
                        args=(1,),
                        result=counter_val,
                        start=start,
                        end=end,
                        status="ok",
                    )
                )
            else:
                ops.append(
                    Operation(
                        id=f"op{op_idx}",
                        client=cname,
                        op="read",
                        key="hits",
                        args=(),
                        result=counter_val,
                        start=start,
                        end=end,
                        status="ok",
                    )
                )
    else:
        # Non-atomic read-modify-write: two concurrent clients read same base value and overwrite!
        t = 2.0
        for wave in range(max(2, ops_per_client - 1)):
            base = counter_val
            wave_end = t
            for c_idx in range(clients):
                cname = f"C{c_idx + 1}"
                op_idx += 1
                s = round(t + rng.uniform(0.0, 4.0), 1)
                e = round(s + 10.0 + rng.uniform(2.0, max(3.0, jitter * 0.6)), 1)
                wave_end = max(wave_end, e)
                # Lost update: concurrent clients in the same wave both compute base + 1!
                new_val = base + 1
                counter_val = new_val
                ops.append(
                    Operation(
                        id=f"op{op_idx}",
                        client=cname,
                        op="inc",
                        key="hits",
                        args=(1,),
                        result=new_val,
                        start=s,
                        end=e,
                        status="ok",
                        meta={"lost_update": c_idx > 0},
                    )
                )
            t = wave_end + 8.0

        # Final read reveals the lost updates
        op_idx += 1
        ops.append(
            Operation(
                id=f"op{op_idx}",
                client="C1",
                op="read",
                key="hits",
                args=(),
                result=counter_val,
                start=round(t, 1),
                end=round(t + 8.0, 1),
                status="ok",
            )
        )

    ops.sort(key=lambda o: (o.start, o.id))
    return History(
        operations=ops,
        model="counter",
        name=f"Shared Counter ({'Atomic CAS' if atomic else 'Non-Atomic RMW — Lost Updates'})",
        description="Concurrent increments comparing non-atomic read-modify-write vs. atomic CAS.",
    )


def simulate_protocol(protocol_id: str, params: Optional[Dict[str, Any]] = None) -> Tuple[History, Dict[str, Any]]:
    """Run a deterministic protocol simulation and return (History, effective_params)."""
    cfg = _merge_params(protocol_id, params)
    if protocol_id == "quorum_kv":
        hist = _sim_quorum_kv(cfg)
    elif protocol_id == "async_primary_backup":
        hist = _sim_async_primary_backup(cfg)
    elif protocol_id == "leader_lease":
        hist = _sim_leader_lease(cfg)
    elif protocol_id == "cache_aside":
        hist = _sim_cache_aside(cfg)
    elif protocol_id == "non_atomic_counter":
        hist = _sim_non_atomic_counter(cfg)
    else:
        raise ValueError(f"Unsupported protocol: {protocol_id}")
    return hist, cfg


def recommend_repair(protocol_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Recommend a minimal architectural configuration fix for a simulated protocol."""
    cfg = _merge_params(protocol_id, params)
    repaired = dict(cfg)

    if protocol_id == "quorum_kv":
        n = cfg["replicas"]
        maj = (n // 2) + 1
        repaired["read_quorum"] = max(cfg["read_quorum"], maj)
        repaired["write_quorum"] = max(cfg["write_quorum"], maj)
        if repaired["read_quorum"] + repaired["write_quorum"] <= n:
            repaired["read_quorum"] = maj
            repaired["write_quorum"] = maj
        repaired["read_repair"] = True
        return {
            "protocol": protocol_id,
            "recommended_params": repaired,
            "summary": (
                f"Enforce strict quorum intersection R + W > N (set R={repaired['read_quorum']}, "
                f"W={repaired['write_quorum']} for N={n}) and enable ABD read-repair write-back."
            ),
        }

    if protocol_id == "async_primary_backup":
        repaired["read_from_follower"] = False
        return {
            "protocol": protocol_id,
            "recommended_params": repaired,
            "summary": (
                "Route linearizable reads to the primary (read_from_follower=False) or switch to "
                "synchronous quorum replication (replication_lag_ms=0)."
            ),
        }

    if protocol_id == "leader_lease":
        repaired["fencing_tokens"] = True
        return {
            "protocol": protocol_id,
            "recommended_params": repaired,
            "summary": (
                "Enable monotonic fencing tokens (fencing_tokens=True) validated by the storage layer "
                "so stale lease holders after GC pauses are rejected."
            ),
        }

    if protocol_id == "cache_aside":
        repaired["write_through"] = True
        return {
            "protocol": protocol_id,
            "recommended_params": repaired,
            "summary": (
                "Switch from racy cache-aside invalidation to versioned write-through caching "
                "(write_through=True) so delayed readers cannot repopulate stale values."
            ),
        }

    if protocol_id == "non_atomic_counter":
        repaired["atomic_cas"] = True
        return {
            "protocol": protocol_id,
            "recommended_params": repaired,
            "summary": (
                "Replace read-modify-write increments with server-side atomic CAS / atomic INCR "
                "(atomic_cas=True) to eliminate lost updates."
            ),
        }

    raise ValueError(f"Unsupported protocol: {protocol_id}")


def verify_repair(
    protocol_id: str,
    original_params: Dict[str, Any],
    repaired_params: Optional[Dict[str, Any]] = None,
    num_seeds: int = 10,
) -> Dict[str, Any]:
    """Empirically verify a recommended repair across multiple independent random seeds."""
    rec = recommend_repair(protocol_id, original_params)
    target_params = _merge_params(protocol_id, repaired_params or rec["recommended_params"])
    base_seed = int(target_params.get("seed", 1))

    before_passed = 0
    after_passed = 0
    seed_results: List[Dict[str, Any]] = []

    for offset in range(num_seeds):
        seed = base_seed + offset * 17
        orig_cfg = dict(original_params)
        orig_cfg["seed"] = seed
        h_before, _ = simulate_protocol(protocol_id, orig_cfg)
        res_before = verify_linearizability(h_before, extract_witness=False)

        rep_cfg = dict(target_params)
        rep_cfg["seed"] = seed
        h_after, _ = simulate_protocol(protocol_id, rep_cfg)
        res_after = verify_linearizability(h_after, extract_witness=False)

        if res_before.linearizable is True:
            before_passed += 1
        if res_after.linearizable is True:
            after_passed += 1

        seed_results.append(
            {
                "seed": seed,
                "before_linearizable": res_before.linearizable,
                "after_linearizable": res_after.linearizable,
                "after_states": res_after.total_states_explored,
            }
        )

    sample_history, effective_after = simulate_protocol(protocol_id, target_params)
    return {
        "protocol": protocol_id,
        "summary": rec["summary"],
        "repaired_params": effective_after,
        "num_seeds": num_seeds,
        "before_passed": before_passed,
        "after_passed": after_passed,
        "all_repaired_passed": after_passed == num_seeds,
        "seed_results": seed_results,
        "sample_history": sample_history.to_dict(),
    }
