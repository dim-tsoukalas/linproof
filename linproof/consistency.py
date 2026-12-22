"""Weaker consistency model verifiers: Sequential Consistency, Causal Consistency,
and Client Session Guarantees (Read-Your-Writes, Monotonic Reads).
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from .linearizability import LinearizabilityResult
from .models import DEFAULT_KEY, History, Operation, get_model, unfreeze_value


def verify_sequential_consistency(
    history: History,
    max_states: int = 120_000,
) -> Dict[str, Any]:
    """Verify Sequential Consistency (Lamport 1979): existence of a valid sequential
    total order respecting per-client program order (ignoring cross-client real-time order).

    Note: Sequential consistency is NOT compositional across keys, so we solve over the
    joint multi-key state tuple.
    """
    t0 = time.perf_counter()
    model = get_model(history.model)
    orig_order = {op.id: idx for idx, op in enumerate(history.operations)}

    ok_ops = [op for op in history.operations if op.status == "ok"]
    info_ops = [op for op in history.operations if op.status == "info" and not model.is_read_only(op)]

    if not ok_ops:
        return {
            "model": "sequential",
            "status": "satisfied",
            "satisfied": True,
            "states_explored": 1,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "order": [],
            "explanation": "Empty or no completed operations; trivially sequentially consistent.",
        }

    # Build key index table for joint state tuple
    keys = sorted({op.key for op in ok_ops + info_ops})
    key_to_idx = {k: idx for idx, k in enumerate(keys)}
    init_joint = tuple(
        model.init_state(
            history.initial_state.get(k, history.initial_state.get(DEFAULT_KEY)),
            history.options,
        )
        for k in keys
    )

    # Order ops: ok_ops first (sorted by start), then info_ops
    ok_ops.sort(key=lambda o: (o.start, o.end if o.end is not None else float("inf"), orig_order[o.id]))
    info_ops.sort(key=lambda o: (o.start, orig_order[o.id]))
    ordered = ok_ops + info_ops
    num_ok = len(ok_ops)
    total_m = len(ordered)
    ok_mask = (1 << num_ok) - 1

    # Compute per-client program order prerequisites (among 'ok' ops only)
    by_client: Dict[str, List[int]] = defaultdict(list)
    for idx, op in enumerate(ordered):
        by_client[op.client].append(idx)

    prereq_masks = [0] * total_m
    for client, idxs in by_client.items():
        idxs.sort(key=lambda i: (ordered[i].start, orig_order[ordered[i].id]))
        seen_ok_mask = 0
        for i in idxs:
            prereq_masks[i] = seen_ok_mask
            if i < num_ok:
                seen_ok_mask |= 1 << i

    op_key_idx = [key_to_idx[op.key] for op in ordered]

    visited: Set[Tuple[int, Tuple[Any, ...]]] = set()
    visited.add((0, init_joint))
    states_explored = 1

    def _candidates(mask: int, joint_state: Tuple[Any, ...]) -> List[Tuple[int, Tuple[Any, ...]]]:
        cands: List[Tuple[int, Tuple[Any, ...]]] = []
        # Try 'ok' ops whose per-client predecessors are done
        for i in range(num_ok):
            bit = 1 << i
            if mask & bit:
                continue
            if (mask & prereq_masks[i]) != prereq_masks[i]:
                continue
            ki = op_key_idx[i]
            valid, nxt_k_state = model.step(joint_state[ki], ordered[i], history.options)
            if valid:
                if nxt_k_state == joint_state[ki]:
                    nxt_joint = joint_state
                else:
                    nxt_joint = joint_state[:ki] + (nxt_k_state,) + joint_state[ki + 1 :]
                cands.append((i, nxt_joint))

        # Then try state-mutating 'info' ops
        for i in range(num_ok, total_m):
            bit = 1 << i
            if mask & bit:
                continue
            if (mask & prereq_masks[i]) != prereq_masks[i]:
                continue
            ki = op_key_idx[i]
            for nxt_k_state in model.info_transitions(joint_state[ki], ordered[i], history.options):
                nxt_joint = joint_state[:ki] + (nxt_k_state,) + joint_state[ki + 1 :]
                cands.append((i, nxt_joint))

        return cands

    first_cands = _candidates(0, init_joint)
    stack: List[List[Any]] = [[0, init_joint, first_cands, 0]]
    path: List[Tuple[int, Any, Any]] = []

    while stack:
        frame = stack[-1]
        mask, joint_state, cands, c_idx = frame[0], frame[1], frame[2], frame[3]

        if c_idx >= len(cands):
            stack.pop()
            if path:
                path.pop()
            continue

        frame[3] = c_idx + 1
        op_idx, nxt_joint = cands[c_idx]
        nxt_mask = mask | (1 << op_idx)
        ki = op_key_idx[op_idx]

        if (nxt_mask & ok_mask) == ok_mask:
            path.append((op_idx, joint_state[ki], nxt_joint[ki]))
            order_steps = [
                {
                    "step": step_i + 1,
                    "op_id": ordered[idx].id,
                    "client": ordered[idx].client,
                    "key": ordered[idx].key,
                    "label": ordered[idx].short_label(),
                    "state_before": model.format_state(sb),
                    "state_after": model.format_state(sa),
                    "was_indeterminate": ordered[idx].status == "info",
                }
                for step_i, (idx, sb, sa) in enumerate(path)
            ]
            return {
                "model": "sequential",
                "status": "satisfied",
                "satisfied": True,
                "states_explored": states_explored,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "order": order_steps,
                "explanation": (
                    "A valid global total order exists that respects every client's program order "
                    "and the sequential object specification."
                ),
            }

        memo_key = (nxt_mask, nxt_joint)
        if memo_key in visited:
            continue

        states_explored += 1
        if states_explored > max_states:
            return {
                "model": "sequential",
                "status": "timeout",
                "satisfied": None,
                "states_explored": states_explored,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "order": [],
                "explanation": (
                    f"State exploration reached budget ({max_states} states) without finding "
                    "a sequential order; result is indeterminate."
                ),
            }

        visited.add(memo_key)
        path.append((op_idx, joint_state[ki], nxt_joint[ki]))
        nxt_cands = _candidates(nxt_mask, nxt_joint)
        stack.append([nxt_mask, nxt_joint, nxt_cands, 0])

    return {
        "model": "sequential",
        "status": "violated",
        "satisfied": False,
        "states_explored": states_explored,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        "order": [],
        "explanation": (
            "No global total order exists that satisfies both per-client program order and "
            "the sequential specification (even when ignoring cross-client real-time timestamps)."
        ),
    }


def _op_written_value(op: Operation) -> Tuple[bool, Any]:
    """Return (is_write, written_value) for register/CAS models."""
    if op.op in ("write", "put", "set") and len(op.args) >= 1:
        return (True, op.args[0])
    if op.op == "cas" and len(op.args) >= 2 and (op.result in (True, "ok") or op.status == "info"):
        return (True, op.args[1])
    return (False, None)


def _op_read_value(op: Operation) -> Tuple[bool, Any]:
    """Return (is_read, observed_value) for completed 'ok' operations in register/CAS models."""
    if op.status != "ok":
        return (False, None)
    if op.op in ("read", "get"):
        return (True, op.result)
    if op.op == "cas" and len(op.args) >= 2 and op.result in (True, "ok"):
        return (True, op.args[0])
    return (False, None)


def verify_causal_consistency(
    history: History,
    max_rf_checks: int = 5_000,
) -> Dict[str, Any]:
    """Verify Causal Consistency for KV / CAS register histories.

    Checks existence of a reads-from (rf) mapping such that:
      1. hb = (po U rf)+ is acyclic (no causal cycles or reading from causal future).
      2. Causal visibility: no read r on key k returning value of write w has another
         write w' on key k with w ->hb w' ->hb r (or w' ->hb r when r reads initial state).
    """
    t0 = time.perf_counter()
    model = get_model(history.model)
    if model.name not in ("kv", "cas_kv"):
        return {
            "model": "causal",
            "status": "not_applicable",
            "satisfied": None,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "explanation": (
                f"Causal read-from visibility is formally defined for KV/CAS registers, "
                f"not {model.display_name}."
            ),
            "violation": None,
        }

    ops = [op for op in history.operations if op.status in ("ok", "info")]
    orig_order = {op.id: idx for idx, op in enumerate(ops)}
    n = len(ops)
    if n == 0:
        return {
            "model": "causal",
            "status": "satisfied",
            "satisfied": True,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "explanation": "Empty history; trivially causally consistent.",
            "violation": None,
        }

    # Build Program Order adjacency
    po_adj: List[List[int]] = [[] for _ in range(n)]
    by_client: Dict[str, List[int]] = defaultdict(list)
    for i, op in enumerate(ops):
        if op.status == "ok":
            by_client[op.client].append(i)
    for client, idxs in by_client.items():
        idxs.sort(key=lambda i: (ops[i].start, orig_order[ops[i].id]))
        for a, b in zip(idxs, idxs[1:]):
            po_adj[a].append(b)

    # Catalog writes by (key, value) and writes by key
    writes_by_key: Dict[str, List[int]] = defaultdict(list)
    writes_by_kv: Dict[Tuple[str, Any], List[int]] = defaultdict(list)
    for i, op in enumerate(ops):
        is_w, w_val = _op_written_value(op)
        if is_w:
            writes_by_key[op.key].append(i)
            writes_by_kv[(op.key, w_val)].append(i)

    # Identify reads and their candidate write sources (-1 denotes initial state)
    read_indices: List[int] = []
    read_candidates: List[List[int]] = []
    for i, op in enumerate(ops):
        is_r, r_val = _op_read_value(op)
        if not is_r:
            continue
        init_val = model.init_state(
            history.initial_state.get(op.key, history.initial_state.get(DEFAULT_KEY)),
            history.options,
        )
        cands: List[int] = []
        if r_val == init_val:
            cands.append(-1)
        for w_idx in writes_by_kv.get((op.key, r_val), []):
            if w_idx != i:
                cands.append(w_idx)
        if not cands:
            return {
                "model": "causal",
                "status": "violated",
                "satisfied": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "explanation": (
                    f"Operation {op.id} ({op.client}) observed value {unfreeze_value(r_val)!r} "
                    f"on key '{op.key}', which was never written and differs from initial state."
                ),
                "violation": {
                    "kind": "thin_air_read",
                    "op_ids": [op.id],
                },
            }
        read_indices.append(i)
        read_candidates.append(cands)

    # Helper: evaluate a complete reads-from assignment
    def _check_rf(assignment: List[int]) -> Tuple[bool, Optional[Dict[str, Any]]]:
        adj: List[List[int]] = [list(nbrs) for nbrs in po_adj]
        for r_pos, src in enumerate(assignment):
            if src >= 0:
                adj[src].append(read_indices[r_pos])

        # Compute reachability bitmasks via BFS/DFS from each node
        reach = [0] * n
        for u in range(n):
            seen = 0
            stack = list(adj[u])
            while stack:
                v = stack.pop()
                bit = 1 << v
                if seen & bit:
                    continue
                seen |= bit
                if v == u:
                    return (
                        False,
                        {
                            "kind": "causal_cycle",
                            "op_ids": [ops[u].id],
                            "detail": (
                                f"Causal cycle involving {ops[u].id} ({ops[u].short_label()}): "
                                "an operation causally depends on itself via program-order and reads-from edges."
                            ),
                        },
                    )
                stack.extend(adj[v])
            reach[u] = seen

        # Check causal visibility (no overwritten read)
        for r_pos, src in enumerate(assignment):
            r_idx = read_indices[r_pos]
            r_op = ops[r_idx]
            r_bit = 1 << r_idx
            for w2 in writes_by_key[r_op.key]:
                if w2 == src or w2 == r_idx:
                    continue
                if not (reach[w2] & r_bit):
                    continue
                # w2 ->hb r_idx holds
                if src == -1:
                    return (
                        False,
                        {
                            "kind": "causal_overwrite",
                            "op_ids": [ops[w2].id, r_op.id],
                            "detail": (
                                f"{ops[w2].id} ({ops[w2].short_label()}) causally precedes "
                                f"{r_op.id} ({r_op.short_label()}), so {r_op.id} cannot observe "
                                "the initial overwritten state."
                            ),
                        },
                    )
                if reach[src] & (1 << w2):
                    return (
                        False,
                        {
                            "kind": "causal_overwrite",
                            "op_ids": [ops[src].id, ops[w2].id, r_op.id],
                            "detail": (
                                f"Causal overwrite violation: {ops[src].id} ->hb {ops[w2].id} ->hb {r_op.id}, "
                                f"yet {r_op.id} read the superseded value from {ops[src].id} instead of {ops[w2].id}."
                            ),
                        },
                    )
        return (True, None)

    checks = 0
    last_violation: Optional[Dict[str, Any]] = None
    found_rf: Optional[List[int]] = None
    timed_out = False

    # Backtracking search over read_candidates
    current: List[int] = [0] * len(read_indices)

    def _dfs(pos: int) -> bool:
        nonlocal checks, last_violation, found_rf, timed_out
        if timed_out:
            return False
        if pos == len(read_indices):
            checks += 1
            if checks > max_rf_checks:
                timed_out = True
                return False
            ok, viol = _check_rf(current)
            if ok:
                found_rf = list(current)
                return True
            last_violation = viol
            return False

        for src in read_candidates[pos]:
            current[pos] = src
            if _dfs(pos + 1):
                return True
        return False

    if _dfs(0):
        rf_edges = []
        assert found_rf is not None
        for r_pos, src in enumerate(found_rf):
            if src >= 0:
                rf_edges.append({"source": ops[src].id, "target": ops[read_indices[r_pos]].id})
        return {
            "model": "causal",
            "status": "satisfied",
            "satisfied": True,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "rf_edges": rf_edges,
            "explanation": (
                "A valid acyclic happens-before (po U rf) order exists with no causally overwritten reads."
            ),
            "violation": None,
        }

    if timed_out:
        return {
            "model": "causal",
            "status": "timeout",
            "satisfied": None,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "explanation": "Exceeded candidate reads-from search budget due to many duplicate written values.",
            "violation": None,
        }

    detail = (
        last_violation.get("detail")
        if last_violation and "detail" in last_violation
        else "Every candidate reads-from mapping produces either a causal cycle or an overwritten read."
    )
    return {
        "model": "causal",
        "status": "violated",
        "satisfied": False,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        "explanation": detail,
        "violation": last_violation,
    }


def verify_session_guarantees(history: History) -> Dict[str, Any]:
    """Check Read-Your-Writes (RYW) and Monotonic Reads (MR) per client session."""
    model = get_model(history.model)
    if model.name not in ("kv", "cas_kv"):
        return {
            "applicable": False,
            "read_your_writes": {"status": "not_applicable", "satisfied": None, "violations": []},
            "monotonic_reads": {"status": "not_applicable", "satisfied": None, "violations": []},
        }

    ops = [op for op in history.operations if op.status in ("ok", "info")]
    orig_order = {op.id: idx for idx, op in enumerate(ops)}

    # Collect all writes per (key, value) with their start/end times
    writes_by_kv: Dict[Tuple[str, Any], List[Operation]] = defaultdict(list)
    for op in ops:
        is_w, w_val = _op_written_value(op)
        if is_w:
            writes_by_kv[(op.key, w_val)].append(op)

    by_client: Dict[str, List[Operation]] = defaultdict(list)
    for op in ops:
        if op.status == "ok":
            by_client[op.client].append(op)

    ryw_violations: List[Dict[str, Any]] = []
    mr_violations: List[Dict[str, Any]] = []

    for client, cops in by_client.items():
        cops.sort(key=lambda o: (o.start, orig_order[o.id]))
        last_write_by_key: Dict[str, Tuple[Operation, Any]] = {}
        last_read_by_key: Dict[str, Tuple[Operation, Any]] = {}

        for op in cops:
            is_w, w_val = _op_written_value(op)
            is_r, r_val = _op_read_value(op)
            init_val = model.init_state(
                history.initial_state.get(op.key, history.initial_state.get(DEFAULT_KEY)),
                history.options,
            )

            # Check Read-Your-Writes before updating last_write
            if is_r and op.key in last_write_by_key:
                prev_w, prev_val = last_write_by_key[op.key]
                if r_val != prev_val:
                    # Plausible only if another write of r_val could occur after prev_w started
                    other_writes = [
                        w
                        for w in writes_by_kv.get((op.key, r_val), [])
                        if w.id != prev_w.id and (w.end is None or w.end >= prev_w.start)
                    ]
                    if not other_writes:
                        ryw_violations.append(
                            {
                                "client": client,
                                "key": op.key,
                                "write_op_id": prev_w.id,
                                "read_op_id": op.id,
                                "detail": (
                                    f"{client} wrote {unfreeze_value(prev_val)!r} ({prev_w.id}) "
                                    f"then read stale {unfreeze_value(r_val)!r} ({op.id})."
                                ),
                            }
                        )

            # Check Monotonic Reads
            if is_r and op.key in last_read_by_key:
                prev_r, prev_rval = last_read_by_key[op.key]
                if r_val != prev_rval:
                    # Violation if r_val is initial state (never rewritten) while prev_rval wasn't,
                    # OR every write of r_val strictly finished before every write of prev_rval started.
                    w_prev = writes_by_kv.get((op.key, prev_rval), [])
                    w_curr = writes_by_kv.get((op.key, r_val), [])
                    regressed_to_init = (
                        r_val == init_val and prev_rval != init_val and len(w_curr) == 0
                    )
                    strictly_older = (
                        bool(w_prev)
                        and bool(w_curr)
                        and all(
                            (wc.end is not None and wc.end < wp.start)
                            for wc in w_curr
                            for wp in w_prev
                        )
                    )
                    if regressed_to_init or strictly_older:
                        mr_violations.append(
                            {
                                "client": client,
                                "key": op.key,
                                "first_read_id": prev_r.id,
                                "second_read_id": op.id,
                                "detail": (
                                    f"{client} read {unfreeze_value(prev_rval)!r} ({prev_r.id}) "
                                    f"and later regressed to older {unfreeze_value(r_val)!r} ({op.id})."
                                ),
                            }
                        )

            if is_w:
                last_write_by_key[op.key] = (op, w_val)
            if is_r:
                last_read_by_key[op.key] = (op, r_val)

    return {
        "applicable": True,
        "read_your_writes": {
            "status": "satisfied" if not ryw_violations else "violated",
            "satisfied": len(ryw_violations) == 0,
            "violations": ryw_violations,
        },
        "monotonic_reads": {
            "status": "satisfied" if not mr_violations else "violated",
            "satisfied": len(mr_violations) == 0,
            "violations": mr_violations,
        },
    }


def verify_consistency_hierarchy(
    history: History,
    lin_result: LinearizabilityResult,
) -> Dict[str, Any]:
    """Evaluate the full consistency hierarchy (Linearizability -> Sequential -> Causal -> Session)."""
    model = get_model(history.model)

    # Sequential Consistency
    if lin_result.linearizable is True:
        seq_res = {
            "model": "sequential",
            "status": "satisfied",
            "satisfied": True,
            "states_explored": 0,
            "elapsed_ms": 0.0,
            "order": [
                {
                    "step": idx + 1,
                    "op_id": s.op_id,
                    "client": s.client,
                    "key": s.key,
                    "label": s.label,
                    "state_before": s.state_before,
                    "state_after": s.state_after,
                    "was_indeterminate": s.was_indeterminate,
                }
                for idx, s in enumerate(lin_result.global_linearization)
            ],
            "explanation": "Implied by Linearizability: the verified linearization order is also a valid sequential order.",
        }
    else:
        seq_res = verify_sequential_consistency(history)

    # Causal Consistency
    if model.name in ("kv", "cas_kv") and (
        lin_result.linearizable is True or seq_res.get("satisfied") is True
    ):
        causal_res = {
            "model": "causal",
            "status": "satisfied",
            "satisfied": True,
            "elapsed_ms": 0.0,
            "explanation": (
                "Implied by Linearizability."
                if lin_result.linearizable is True
                else "Implied by Sequential Consistency."
            ),
            "violation": None,
        }
    else:
        causal_res = verify_causal_consistency(history)

    # Session Guarantees
    session_res = verify_session_guarantees(history)

    # Classify strongest satisfied consistency model
    if lin_result.linearizable is True:
        strongest = "Linearizable (Strong Consistency)"
        tier = "linearizable"
    elif seq_res.get("satisfied") is True:
        strongest = "Sequentially Consistent (Breaks Real-Time Order)"
        tier = "sequential"
    elif causal_res.get("satisfied") is True:
        strongest = "Causally Consistent"
        tier = "causal"
    elif (
        session_res.get("applicable")
        and session_res["read_your_writes"]["satisfied"]
        and session_res["monotonic_reads"]["satisfied"]
    ):
        strongest = "Session Consistent (RYW + Monotonic Reads only)"
        tier = "session"
    else:
        strongest = "Weaker than Causal / Eventual (Anomaly Detected)"
        tier = "eventual"

    return {
        "strongest_model": strongest,
        "tier": tier,
        "linearizability": {
            "status": lin_result.status,
            "satisfied": lin_result.linearizable,
        },
        "sequential": seq_res,
        "causal": causal_res,
        "session": session_res,
    }
