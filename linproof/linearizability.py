"""Exact Wing-Gong-Lowe (WGL) linearizability checker, linearization point solver,
and deletion-based Minimal Unsatisfiable Subhistory (MUS) witness extractor.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import DEFAULT_KEY, History, ObjectModel, Operation, get_model, unfreeze_value


@dataclass
class LinearizedStep:
    """One operation in a verified linearization order with its exact linearization point."""

    op_id: str
    client: str
    key: str
    label: str
    linearization_time: float
    earliest_time: float
    latest_time: float
    state_before: str
    state_after: str
    was_indeterminate: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "op_id": self.op_id,
            "client": self.client,
            "key": self.key,
            "label": self.label,
            "linearization_time": round(self.linearization_time, 6),
            "earliest_time": round(self.earliest_time, 6),
            "latest_time": round(self.latest_time, 6),
            "state_before": self.state_before,
            "state_after": self.state_after,
            "was_indeterminate": self.was_indeterminate,
        }


@dataclass
class ConflictEdge:
    """Directed edge in a minimal witness conflict graph."""

    source: str
    target: str
    kind: str  # "rt" (real-time), "po" (program-order), "wr" (writes-read-by), "rw" (overwrite/conflict)
    label: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "label": self.label,
        }


@dataclass
class WitnessAnalysis:
    """Minimal non-linearizable sub-history (1-minimal core) and anomaly diagnosis."""

    key: str
    minimal_op_ids: List[str]
    anomaly_type: str
    title: str
    explanation: str
    edges: List[ConflictEdge] = field(default_factory=list)
    verified_minimal: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "minimal_op_ids": list(self.minimal_op_ids),
            "anomaly_type": self.anomaly_type,
            "title": self.title,
            "explanation": self.explanation,
            "edges": [e.to_dict() for e in self.edges],
            "verified_minimal": self.verified_minimal,
        }


@dataclass
class PartitionResult:
    """Verification result for a single compositional key partition."""

    key: str
    status: str  # "linearizable" | "non_linearizable" | "timeout"
    op_count: int
    states_explored: int
    elapsed_ms: float
    linearization: List[LinearizedStep] = field(default_factory=list)
    skipped_info_ids: List[str] = field(default_factory=list)
    failed_op_ids: List[str] = field(default_factory=list)
    witness: Optional[WitnessAnalysis] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "status": self.status,
            "op_count": self.op_count,
            "states_explored": self.states_explored,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "linearization": [s.to_dict() for s in self.linearization],
            "skipped_info_ids": list(self.skipped_info_ids),
            "failed_op_ids": list(self.failed_op_ids),
            "witness": self.witness.to_dict() if self.witness else None,
        }


@dataclass
class LinearizabilityResult:
    """Aggregate linearizability result across all key partitions."""

    status: str  # "linearizable" | "non_linearizable" | "timeout"
    linearizable: Optional[bool]
    model: str
    total_ops: int
    total_states_explored: int
    elapsed_ms: float
    partitions: List[PartitionResult]
    linearization_points: Dict[str, float]
    global_linearization: List[LinearizedStep]
    minimal_witness_op_ids: List[str]
    witnesses: List[WitnessAnalysis]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "linearizable": self.linearizable,
            "model": self.model,
            "total_ops": self.total_ops,
            "total_states_explored": self.total_states_explored,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "partitions": [p.to_dict() for p in self.partitions],
            "linearization_points": {k: round(v, 6) for k, v in self.linearization_points.items()},
            "global_linearization": [s.to_dict() for s in self.global_linearization],
            "minimal_witness_op_ids": list(self.minimal_witness_op_ids),
            "witnesses": [w.to_dict() for w in self.witnesses],
        }


def _build_prereq_masks(
    ordered_ops: List[Operation],
    orig_order: Dict[str, int],
    num_ok: int,
) -> List[int]:
    """Compute bitmask of mandatory <rt predecessors among 'ok' ops for each operation.

    An 'ok' op p strictly precedes op q in real-time iff:
      - p.end < q.start, OR
      - p.client == q.client and p.end <= q.start and p appeared before q in program order.
    Indeterminate ('info') ops have end = +inf and never constrain subsequent ops.
    """
    m = len(ordered_ops)
    prereqs = [0] * m
    for i in range(m):
        qi = ordered_ops[i]
        q_start = qi.start
        q_client = qi.client
        q_orig = orig_order[qi.id]
        mask = 0
        for p in range(num_ok):
            if p == i:
                continue
            op_p = ordered_ops[p]
            p_end = op_p.end
            assert p_end is not None
            if p_end < q_start:
                mask |= 1 << p
            elif (
                op_p.client == q_client
                and p_end <= q_start
                and (op_p.start < q_start or (op_p.start == q_start and orig_order[op_p.id] < q_orig))
            ):
                mask |= 1 << p
        prereqs[i] = mask
    return prereqs


def _wgl_solve_partition(
    ops: List[Operation],
    model: ObjectModel,
    initial_state: Any,
    options: Dict[str, Any],
    max_states: int = 200_000,
) -> Tuple[str, List[Tuple[Operation, Any, Any]], int]:
    """Exact iterative Wing-Gong-Lowe (WGL) search with (mask, state) memoization.

    Returns:
        (status, path_steps, states_explored)
        where status is "linearizable" | "non_linearizable" | "timeout",
        and path_steps is [(op, state_before, state_after), ...].
    """
    orig_order = {op.id: idx for idx, op in enumerate(ops)}

    # Partition into 'ok' ops and relevant state-mutating 'info' ops (skip 'fail' ops)
    ok_ops = [op for op in ops if op.status == "ok"]
    info_ops = [op for op in ops if op.status == "info" and not model.is_read_only(op)]

    if not ok_ops:
        return ("linearizable", [], 1)

    # Sort 'ok' ops by earliest end time (EDF) so lowest-bit unlinearized 'ok' op gives min_end in O(1)
    ok_ops.sort(key=lambda o: (o.end if o.end is not None else float("inf"), o.start, orig_order[o.id]))
    info_ops.sort(key=lambda o: (o.start, orig_order[o.id]))

    ordered = ok_ops + info_ops
    num_ok = len(ok_ops)
    total_m = len(ordered)
    ok_mask = (1 << num_ok) - 1

    prereq_masks = _build_prereq_masks(ordered, orig_order, num_ok)
    starts = [o.start for o in ordered]
    ok_ends = [o.end for o in ok_ops]

    # Pre-sort operation indices by start time? Actually keeping EDF order for ok_ops
    # helps DFS find valid linearizations immediately without backtracking!
    visited: Set[Tuple[int, Any]] = set()
    visited.add((0, initial_state))

    # Iterative DFS frames: [mask, state, candidate_list, cand_idx]
    def _candidates(mask: int, state: Any) -> List[Tuple[int, Any]]:
        remaining_ok = ok_mask & ~mask
        # Index of unlinearized 'ok' op with minimum end time
        lsb_idx = (remaining_ok & -remaining_ok).bit_length() - 1
        min_end = ok_ends[lsb_idx]
        assert min_end is not None

        cands: List[Tuple[int, Any]] = []
        # Try 'ok' ops first (earliest deadline first)
        for i in range(num_ok):
            bit = 1 << i
            if mask & bit:
                continue
            if starts[i] > min_end:
                continue
            if (mask & prereq_masks[i]) != prereq_masks[i]:
                continue
            valid, nxt = model.step(state, ordered[i], options)
            if valid:
                cands.append((i, nxt))

        # Then try state-mutating 'info' ops whose invocation is <= min_end
        for i in range(num_ok, total_m):
            bit = 1 << i
            if mask & bit:
                continue
            if starts[i] > min_end:
                continue
            if (mask & prereq_masks[i]) != prereq_masks[i]:
                continue
            for nxt in model.info_transitions(state, ordered[i], options):
                cands.append((i, nxt))

        return cands

    states_explored = 1
    first_cands = _candidates(0, initial_state)
    stack: List[List[Any]] = [[0, initial_state, first_cands, 0]]
    # Track chosen transitions alongside stack: path[depth] = (op_idx, state_before, state_after)
    path: List[Tuple[int, Any, Any]] = []

    while stack:
        frame = stack[-1]
        mask, state, cands, c_idx = frame[0], frame[1], frame[2], frame[3]

        if c_idx >= len(cands):
            stack.pop()
            if path:
                path.pop()
            continue

        frame[3] = c_idx + 1
        op_idx, nxt_state = cands[c_idx]
        nxt_mask = mask | (1 << op_idx)

        if (nxt_mask & ok_mask) == ok_mask:
            path.append((op_idx, state, nxt_state))
            result_steps = [(ordered[idx], sb, sa) for idx, sb, sa in path]
            return ("linearizable", result_steps, states_explored)

        memo_key = (nxt_mask, nxt_state)
        if memo_key in visited:
            continue

        states_explored += 1
        if states_explored > max_states:
            return ("timeout", [], states_explored)

        visited.add(memo_key)
        path.append((op_idx, state, nxt_state))
        nxt_cands = _candidates(nxt_mask, nxt_state)
        stack.append([nxt_mask, nxt_state, nxt_cands, 0])

    return ("non_linearizable", [], states_explored)


def compute_linearization_points(
    steps: List[Tuple[Operation, Any, Any]],
    model: ObjectModel,
    trace_max_t: float,
) -> List[LinearizedStep]:
    """Compute exact, visually centered linearization timestamps t_i in [start_i, end_i]
    such that t_0 <= t_1 <= ... <= t_{k-1}.
    """
    k = len(steps)
    if k == 0:
        return []

    earliest = [0.0] * k
    latest = [0.0] * k

    for i, (op, _, _) in enumerate(steps):
        earliest[i] = op.start if i == 0 else max(op.start, earliest[i - 1])

    fallback_end = max(trace_max_t, earliest[-1])
    for i in range(k - 1, -1, -1):
        op = steps[i][0]
        raw_end = op.end if op.end is not None else fallback_end
        latest[i] = raw_end if i == k - 1 else min(raw_end, latest[i + 1])

    # Place timestamps strictly inside [earliest[i], latest[i]] with aesthetic spacing
    points = [0.0] * k
    for i in range(k):
        lo = earliest[i] if i == 0 else max(earliest[i], points[i - 1])
        hi = latest[i]
        if hi <= lo:
            points[i] = lo
        else:
            # Count how many immediately following ops share an overlapping tight ceiling
            share_count = 1
            j = i + 1
            while j < k and earliest[j] <= hi and latest[j] <= hi + 1e-9:
                share_count += 1
                j += 1
            if share_count > 1:
                # Evenly divide available slack among clustered ops
                points[i] = lo + (hi - lo) / (share_count + 1)
            else:
                # Sit comfortably centered inside feasible window
                points[i] = lo + (hi - lo) * 0.45

    out: List[LinearizedStep] = []
    for i, (op, sb, sa) in enumerate(steps):
        out.append(
            LinearizedStep(
                op_id=op.id,
                client=op.client,
                key=op.key,
                label=op.short_label(),
                linearization_time=points[i],
                earliest_time=earliest[i],
                latest_time=latest[i],
                state_before=model.format_state(sb),
                state_after=model.format_state(sa),
                was_indeterminate=(op.status == "info"),
            )
        )
    return out


def _preserves_dataflow(
    candidate: List[Operation],
    original_ops: List[Operation],
    model: ObjectModel,
    initial_state: Any,
) -> bool:
    """Return True if removing an operation did not create artificial thin-air reads/dequeues.

    If a value observed in `candidate` was originally produced by some operation in `original_ops`
    (rather than coming from `initial_state` or being genuinely thin-air in `original_ops`),
    at least one producer of that value must remain in `candidate`.
    """
    mname = model.name

    if mname in ("kv", "cas_kv"):
        def _written_vals(op_list: List[Operation]) -> Set[Any]:
            vals: Set[Any] = set()
            for o in op_list:
                if o.op in ("write", "put", "set") and o.args:
                    vals.add(o.args[0])
                elif o.op == "cas" and o.result in (True, "ok") and len(o.args) >= 2:
                    vals.add(o.args[1])
                elif o.status == "info" and o.op in ("write", "put", "set") and o.args:
                    vals.add(o.args[0])
            return vals

        orig_written = _written_vals(original_ops)
        cand_written = _written_vals(candidate)

        for o in candidate:
            if o.op in ("read", "get") and o.result != initial_state:
                if o.result in orig_written and o.result not in cand_written:
                    return False
            elif o.op == "cas" and o.result in (True, "ok") and len(o.args) >= 2:
                expected = o.args[0]
                if expected != initial_state and expected in orig_written and expected not in cand_written:
                    return False
        return True

    if mname == "queue":
        init_items = set(initial_state) if isinstance(initial_state, (tuple, list, frozenset)) else set()
        orig_enq = {o.args[0] for o in original_ops if o.op in ("enqueue", "push") and o.args}
        cand_enq = {o.args[0] for o in candidate if o.op in ("enqueue", "push") and o.args}
        for o in candidate:
            if o.op in ("dequeue", "pop") and o.result is not None and o.result not in init_items:
                if o.result in orig_enq and o.result not in cand_enq:
                    return False
        return True

    if mname == "set":
        init_items = set(initial_state) if isinstance(initial_state, (tuple, list, frozenset)) else set()
        orig_added = {o.args[0] for o in original_ops if o.op == "add" and o.args}
        cand_added = {o.args[0] for o in candidate if o.op == "add" and o.args}
        for o in candidate:
            if o.op in ("contains", "remove") and o.result is True and o.args:
                elem = o.args[0]
                if elem not in init_items and elem in orig_added and elem not in cand_added:
                    return False
        return True

    return True


def _extract_minimal_witness(
    ops: List[Operation],
    model: ObjectModel,
    initial_state: Any,
    options: Dict[str, Any],
    max_states: int = 80_000,
) -> Tuple[List[Operation], bool]:
    """Deletion-based data-flow-preserving 1-minimal unsatisfiable subhistory (MUS) extractor.

    Theorem: Removing any optional 'info' or 'fail' op from a non-linearizable history
    always preserves non-linearizability, so every 1-minimal core consists solely of 'ok' ops.
    We try deleting read-only ops first and reject deletions that would introduce artificial
    thin-air values not present in the original history.
    """
    ok_core = [op for op in ops if op.status == "ok"]
    if not ok_core:
        return ([], False)

    # Order deletion attempts: non-mutating / later ops first so minimal witnesses preserve
    # the root-cause writers and drop extraneous observer reads first.
    def _try_order(core_list: List[Operation]) -> List[int]:
        return sorted(
            range(len(core_list)),
            key=lambda idx: (0 if model.is_read_only(core_list[idx]) else 1, -idx),
        )

    verified_minimal = True
    changed = True
    while changed and len(ok_core) > 1:
        changed = False
        for idx in _try_order(ok_core):
            candidate = ok_core[:idx] + ok_core[idx + 1 :]
            if not candidate:
                continue
            if not _preserves_dataflow(candidate, ops, model, initial_state):
                continue
            status, _, _ = _wgl_solve_partition(
                candidate, model, initial_state, options, max_states=max_states
            )
            if status == "non_linearizable":
                ok_core = candidate
                changed = True
                break
            elif status == "timeout":
                verified_minimal = False

    return (ok_core, verified_minimal)


def _diagnose_witness(
    key: str,
    core: List[Operation],
    model: ObjectModel,
    initial_state: Any,
    verified_minimal: bool,
) -> WitnessAnalysis:
    """Classify the concurrency anomaly in the minimal failing core and build conflict edges."""
    core_sorted = sorted(core, key=lambda o: (o.start, o.end or float("inf"), o.id))
    core_ids = [o.id for o in core_sorted]
    edges: List[ConflictEdge] = []

    # 1. Real-time precedence edges (transitive reduction for cleaner graph display)
    rt_adj: Dict[str, Set[str]] = defaultdict(set)
    for a in core_sorted:
        for b in core_sorted:
            if a.id == b.id or a.end is None:
                continue
            if a.end < b.start:
                rt_adj[a.id].add(b.id)
            elif a.client == b.client and a.end <= b.start and a.start < b.start:
                rt_adj[a.id].add(b.id)

    # Keep direct (non-transitive) rt edges
    for a in core_sorted:
        for b_id in sorted(rt_adj[a.id]):
            is_transitive = any(b_id in rt_adj[mid] for mid in rt_adj[a.id] if mid != b_id)
            if not is_transitive:
                b = next(o for o in core_sorted if o.id == b_id)
                kind = "po" if a.client == b.client else "rt"
                lbl = "program-order" if kind == "po" else f"rt ({a.end:g} < {b.start:g})"
                edges.append(ConflictEdge(source=a.id, target=b.id, kind=kind, label=lbl))

    # 2. Model-specific classification & data-flow edges
    mname = model.name
    key_desc = "" if key == DEFAULT_KEY else f" on key '{key}'"

    if mname in ("kv", "cas_kv"):
        writes = [
            o
            for o in core_sorted
            if o.op in ("write", "put", "set")
            or (o.op == "cas" and o.result in (True, "ok"))
        ]
        reads = [o for o in core_sorted if o.op in ("read", "get")]
        cas_ops = [o for o in core_sorted if o.op == "cas"]

        # Map written values to writer ops
        writers_by_val: Dict[Any, List[Operation]] = defaultdict(list)
        for w in writes:
            val = w.args[1] if w.op == "cas" and len(w.args) >= 2 else (w.args[0] if w.args else None)
            writers_by_val[val].append(w)

        # Add writes-read-by edges
        for r in reads:
            if r.result in writers_by_val:
                for w in writers_by_val[r.result]:
                    if w.id != r.id:
                        edges.append(
                            ConflictEdge(
                                source=w.id,
                                target=r.id,
                                kind="wr",
                                label=f"reads {unfreeze_value(r.result)}",
                            )
                        )

        # Check for phantom / thin-air read
        for r in reads:
            if r.result != initial_state and r.result not in writers_by_val:
                return WitnessAnalysis(
                    key=key,
                    minimal_op_ids=core_ids,
                    anomaly_type="thin_air_read",
                    title="Phantom / Unwritten Value Read",
                    explanation=(
                        f"{r.client} ({r.id}) read {unfreeze_value(r.result)!r}{key_desc}, "
                        f"which matches neither the initial state ({unfreeze_value(initial_state)!r}) "
                        f"nor any write in the history."
                    ),
                    edges=edges,
                    verified_minimal=verified_minimal,
                )

        # Check for future read (read finished before any matching write even started)
        for r in reads:
            if r.result != initial_state and r.result in writers_by_val and r.end is not None:
                matching = writers_by_val[r.result]
                if all(r.end < w.start for w in matching):
                    w0 = matching[0]
                    return WitnessAnalysis(
                        key=key,
                        minimal_op_ids=core_ids,
                        anomaly_type="future_read",
                        title="Future Read (Causality Violation)",
                        explanation=(
                            f"{r.client} ({r.id}) returned {unfreeze_value(r.result)!r} at t={r.end:g}, "
                            f"strictly before writer {w0.client} ({w0.id}) even started at t={w0.start:g}."
                        ),
                        edges=edges,
                        verified_minimal=verified_minimal,
                    )

        # Check for CAS conflict (e.g., two CAS ops succeeding from same expected value)
        if cas_ops:
            succ_cas = [c for c in cas_ops if c.result in (True, "ok")]
            if len(succ_cas) >= 2:
                return WitnessAnalysis(
                    key=key,
                    minimal_op_ids=core_ids,
                    anomaly_type="cas_conflict",
                    title="Compare-And-Swap Atomicity Violation",
                    explanation=(
                        f"Multiple CAS operations ({', '.join(c.id for c in succ_cas)}) succeeded{key_desc} "
                        f"in a way that cannot be serialized atomically within their real-time intervals."
                    ),
                    edges=edges,
                    verified_minimal=verified_minimal,
                )

        # Check for Stale Read (write finished strictly before read started, yet read returned older value)
        for r in reads:
            for w in writes:
                w_val = w.args[1] if w.op == "cas" and len(w.args) >= 2 else (w.args[0] if w.args else None)
                if w.end is not None and w.end < r.start and r.result != w_val:
                    # Check if r returned initial or an older write
                    older_writers = writers_by_val.get(r.result, [])
                    is_older = r.result == initial_state or any(
                        ow.end is not None and ow.end < w.start for ow in older_writers
                    )
                    if is_older or len(writes) == 1:
                        edges.append(
                            ConflictEdge(
                                source=r.id,
                                target=w.id,
                                kind="rw",
                                label=f"missed write({unfreeze_value(w_val)})",
                            )
                        )
                        same_client = r.client == w.client
                        if same_client:
                            return WitnessAnalysis(
                                key=key,
                                minimal_op_ids=core_ids,
                                anomaly_type="ryw_violation",
                                title="Stale Read (Read-Your-Writes Violation)",
                                explanation=(
                                    f"{w.client} finished {w.short_label()} at t={w.end:g}, "
                                    f"then later invoked {r.short_label()} at t={r.start:g} and observed stale "
                                    f"value {unfreeze_value(r.result)!r}{key_desc}."
                                ),
                                edges=edges,
                                verified_minimal=verified_minimal,
                            )
                        return WitnessAnalysis(
                            key=key,
                            minimal_op_ids=core_ids,
                            anomaly_type="stale_read",
                            title="Stale Read (Real-Time Recency Violation)",
                            explanation=(
                                f"{w.client} ({w.id}) completed {w.short_label()} at t={w.end:g}, strictly before "
                                f"{r.client} ({r.id}) started at t={r.start:g}, yet {r.id} returned stale value "
                                f"{unfreeze_value(r.result)!r}{key_desc}."
                            ),
                            edges=edges,
                            verified_minimal=verified_minimal,
                        )

        # Check for Non-Monotonic / Flip-Flop Read across two reads
        if len(reads) >= 2:
            for i in range(len(reads)):
                for j in range(i + 1, len(reads)):
                    r1, r2 = reads[i], reads[j]
                    if r1.end is not None and r1.end < r2.start and r1.result != r2.result:
                        edges.append(
                            ConflictEdge(
                                source=r1.id,
                                target=r2.id,
                                kind="rw",
                                label="order inversion",
                            )
                        )
                        return WitnessAnalysis(
                            key=key,
                            minimal_op_ids=core_ids,
                            anomaly_type="non_monotonic_read",
                            title="Non-Monotonic / Flip-Flop Read",
                            explanation=(
                                f"{r1.client} ({r1.id}) observed {unfreeze_value(r1.result)!r} (finished t={r1.end:g}), "
                                f"and later {r2.client} ({r2.id}) observed {unfreeze_value(r2.result)!r} (started t={r2.start:g}), "
                                f"requiring two conflicting write orders{key_desc}."
                            ),
                            edges=edges,
                            verified_minimal=verified_minimal,
                        )

    elif mname == "mutex":
        acquires = [
            o for o in core_sorted if o.op in ("acquire", "lock") and o.result in (True, "ok", None)
        ]
        if len(acquires) >= 2:
            a1, a2 = acquires[0], acquires[1]
            edges.append(
                ConflictEdge(source=a1.id, target=a2.id, kind="rw", label="double acquire")
            )
            return WitnessAnalysis(
                key=key,
                minimal_op_ids=core_ids,
                anomaly_type="mutual_exclusion_violation",
                title="Mutual Exclusion Violation (Split-Brain Lock)",
                explanation=(
                    f"Both {a1.client} ({a1.id}) and {a2.client} ({a2.id}) successfully acquired the lock{key_desc} "
                    f"without an intervening release, violating exclusive ownership."
                ),
                edges=edges,
                verified_minimal=verified_minimal,
            )

    elif mname == "queue":
        return WitnessAnalysis(
            key=key,
            minimal_op_ids=core_ids,
            anomaly_type="fifo_violation",
            title="FIFO Queue Ordering Violation",
            explanation=(
                f"Minimal core of {len(core_ids)} operations ({', '.join(core_ids)}) violates FIFO "
                f"linearizability{key_desc}: dequeued elements cannot match any real-time-valid enqueue order."
            ),
            edges=edges,
            verified_minimal=verified_minimal,
        )

    elif mname == "counter":
        return WitnessAnalysis(
            key=key,
            minimal_op_ids=core_ids,
            anomaly_type="lost_update",
            title="Atomic Counter / Lost Update Violation",
            explanation=(
                f"Minimal core of {len(core_ids)} operations ({', '.join(core_ids)}) exhibits a lost update or "
                f"inconsistent balance{key_desc} incompatible with atomic increments/decrements."
            ),
            edges=edges,
            verified_minimal=verified_minimal,
        )

    elif mname == "set":
        return WitnessAnalysis(
            key=key,
            minimal_op_ids=core_ids,
            anomaly_type="set_consistency_violation",
            title="Concurrent Set Linearizability Violation",
            explanation=(
                f"Minimal core of {len(core_ids)} operations ({', '.join(core_ids)}) cannot be ordered "
                f"into a valid atomic set state transition sequence{key_desc}."
            ),
            edges=edges,
            verified_minimal=verified_minimal,
        )

    return WitnessAnalysis(
        key=key,
        minimal_op_ids=core_ids,
        anomaly_type="linearizability_cycle",
        title="Real-Time Linearizability Cycle",
        explanation=(
            f"The {len(core_ids)} operations ({', '.join(core_ids)}){key_desc} form an irreducible "
            f"non-linearizable core: removing any single operation makes the remainder linearizable."
        ),
        edges=edges,
        verified_minimal=verified_minimal,
    )


def verify_linearizability(
    history: History,
    max_states_per_key: int = 200_000,
    extract_witness: bool = True,
) -> LinearizabilityResult:
    """Verify linearizability of a concurrent history using WGL + P-composition."""
    t0 = time.perf_counter()
    model = get_model(history.model)
    _, trace_max_t = history.time_bounds()

    # Partition by key (sound by Herlihy & Wing Locality Theorem for all built-in models)
    grouped: Dict[str, List[Operation]] = defaultdict(list)
    if model.compositional_by_key:
        for op in history.operations:
            grouped[op.key].append(op)
    else:
        grouped[DEFAULT_KEY] = list(history.operations)

    if not grouped:
        return LinearizabilityResult(
            status="linearizable",
            linearizable=True,
            model=model.name,
            total_ops=0,
            total_states_explored=0,
            elapsed_ms=0.0,
            partitions=[],
            linearization_points={},
            global_linearization=[],
            minimal_witness_op_ids=[],
            witnesses=[],
        )

    partitions: List[PartitionResult] = []
    linearization_points: Dict[str, float] = {}
    all_steps: List[LinearizedStep] = []
    witnesses: List[WitnessAnalysis] = []
    minimal_ids: List[str] = []
    total_states = 0
    any_fail = False
    any_timeout = False

    for key, key_ops in grouped.items():
        pt0 = time.perf_counter()
        raw_init = history.initial_state.get(key, history.initial_state.get(DEFAULT_KEY))
        init_state = model.init_state(raw_init, history.options)

        status, steps, states = _wgl_solve_partition(
            key_ops, model, init_state, history.options, max_states=max_states_per_key
        )
        total_states += states

        failed_ids = [o.id for o in key_ops if o.status == "fail"]
        used_ids = {op.id for op, _, _ in steps}
        skipped_info = [o.id for o in key_ops if o.status == "info" and o.id not in used_ids]

        lin_steps: List[LinearizedStep] = []
        witness: Optional[WitnessAnalysis] = None

        if status == "linearizable":
            lin_steps = compute_linearization_points(steps, model, trace_max_t)
            for ls in lin_steps:
                linearization_points[ls.op_id] = ls.linearization_time
            all_steps.extend(lin_steps)
        elif status == "non_linearizable":
            any_fail = True
            if extract_witness:
                core, verified_min = _extract_minimal_witness(
                    key_ops, model, init_state, history.options
                )
                witness = _diagnose_witness(key, core, model, init_state, verified_min)
                witnesses.append(witness)
                minimal_ids.extend(witness.minimal_op_ids)
        else:
            any_timeout = True

        partitions.append(
            PartitionResult(
                key=key,
                status=status,
                op_count=len(key_ops),
                states_explored=states,
                elapsed_ms=(time.perf_counter() - pt0) * 1000.0,
                linearization=lin_steps,
                skipped_info_ids=skipped_info,
                failed_op_ids=failed_ids,
                witness=witness,
            )
        )

    all_steps.sort(key=lambda s: (s.linearization_time, s.op_id))

    if any_fail:
        overall_status = "non_linearizable"
        lin_bool: Optional[bool] = False
    elif any_timeout:
        overall_status = "timeout"
        lin_bool = None
    else:
        overall_status = "linearizable"
        lin_bool = True

    return LinearizabilityResult(
        status=overall_status,
        linearizable=lin_bool,
        model=model.name,
        total_ops=len(history.operations),
        total_states_explored=total_states,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        partitions=partitions,
        linearization_points=linearization_points,
        global_linearization=all_steps,
        minimal_witness_op_ids=minimal_ids,
        witnesses=witnesses,
    )
