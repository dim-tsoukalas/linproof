"""Core data models and sequential object specifications for LinProof."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple


DEFAULT_KEY = "_default"


def freeze_value(val: Any) -> Any:
    """Convert any JSON-like Python value into a hashable canonical representation."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, (list, tuple)):
        return tuple(freeze_value(x) for x in val)
    if isinstance(val, set):
        return frozenset(freeze_value(x) for x in val)
    if isinstance(val, dict):
        return ("__dict__", tuple(sorted((str(k), freeze_value(v)) for k, v in val.items())))
    return str(val)


def unfreeze_value(val: Any) -> Any:
    """Convert a frozen canonical value back into JSON-serializable Python primitives."""
    if isinstance(val, tuple):
        if len(val) == 2 and val[0] == "__dict__" and isinstance(val[1], tuple):
            return {k: unfreeze_value(v) for k, v in val[1]}
        return [unfreeze_value(x) for x in val]
    if isinstance(val, frozenset):
        return sorted((unfreeze_value(x) for x in val), key=lambda x: str(x))
    return val


@dataclass(frozen=True)
class Operation:
    """A single concurrent operation invocation/response interval in a history."""

    id: str
    client: str
    op: str
    start: float
    end: Optional[float] = None
    key: str = DEFAULT_KEY
    args: Tuple[Any, ...] = field(default_factory=tuple)
    result: Any = None
    status: str = "ok"  # "ok" | "fail" | "info"
    meta: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in ("ok", "fail", "info"):
            raise ValueError(f"Invalid operation status: {self.status!r}")
        if self.status == "ok" and self.end is None:
            raise ValueError(f"Operation {self.id!r} with status='ok' must have an end timestamp")
        if self.end is not None and self.end < self.start:
            raise ValueError(
                f"Operation {self.id!r} end ({self.end}) cannot be before start ({self.start})"
            )

    @property
    def is_indeterminate(self) -> bool:
        return self.status == "info" or self.end is None

    def short_label(self) -> str:
        """Compact human-readable summary of the operation."""
        key_part = "" if self.key == DEFAULT_KEY else f"{self.key}"
        args_str = ", ".join(self._fmt_val(a) for a in self.args)
        if key_part and args_str:
            call = f"{self.op}({key_part}, {args_str})"
        elif key_part:
            call = f"{self.op}({key_part})"
        elif args_str:
            call = f"{self.op}({args_str})"
        else:
            call = f"{self.op}()"

        if self.status == "info":
            return f"{call} -> ? [info]"
        if self.status == "fail":
            return f"{call} -> FAIL"
        if self.result is None and self.op in ("write", "enqueue", "put", "set"):
            return f"{call} -> ok"
        return f"{call} -> {self._fmt_val(self.result)}"

    @staticmethod
    def _fmt_val(v: Any) -> str:
        if v is None:
            return "nil"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return f'"{v}"' if (" " in v or v == "") else v
        return str(v)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "client": self.client,
            "op": self.op,
            "key": self.key,
            "args": [unfreeze_value(a) for a in self.args],
            "result": unfreeze_value(self.result),
            "start": self.start,
            "end": self.end,
            "status": self.status,
            "label": self.short_label(),
            "meta": dict(self.meta) if self.meta else {},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_id: str = "op0") -> "Operation":
        raw_args = data.get("args", [])
        if raw_args is None:
            args_tuple: Tuple[Any, ...] = ()
        elif isinstance(raw_args, (list, tuple)):
            args_tuple = tuple(freeze_value(a) for a in raw_args)
        else:
            args_tuple = (freeze_value(raw_args),)

        # Support shorthand value / expected / new / delta fields
        op_name = str(data.get("op", "read")).strip().lower()
        if not args_tuple:
            if "expected" in data and "new" in data:
                args_tuple = (freeze_value(data["expected"]), freeze_value(data["new"]))
            elif "value" in data and op_name in (
                "write",
                "put",
                "set",
                "enqueue",
                "add",
                "remove",
                "contains",
            ):
                args_tuple = (freeze_value(data["value"]),)
            elif "delta" in data and op_name in ("inc", "dec"):
                args_tuple = (freeze_value(data["delta"]),)

        status = str(data.get("status", "ok")).strip().lower()
        start = float(data["start"])
        end_raw = data.get("end")
        end = None if end_raw is None else float(end_raw)
        if status == "ok" and end is None:
            status = "info"

        key = str(data.get("key") if data.get("key") not in (None, "") else DEFAULT_KEY)
        return cls(
            id=str(data.get("id", default_id)),
            client=str(data.get("client", "C1")),
            op=op_name,
            start=start,
            end=end,
            key=key,
            args=args_tuple,
            result=freeze_value(data.get("result")),
            status=status,
            meta=dict(data.get("meta") or {}),
        )


@dataclass
class History:
    """A concurrent execution history over a specified sequential object model."""

    operations: List[Operation]
    model: str = "kv"
    initial_state: Dict[str, Any] = field(default_factory=dict)
    name: str = "Untitled History"
    description: str = ""
    options: Dict[str, Any] = field(default_factory=dict)

    @property
    def clients(self) -> List[str]:
        seen: List[str] = []
        for op in self.operations:
            if op.client not in seen:
                seen.append(op.client)
        return seen

    @property
    def keys(self) -> List[str]:
        seen: List[str] = []
        for op in self.operations:
            if op.key not in seen:
                seen.append(op.key)
        return seen

    def time_bounds(self) -> Tuple[float, float]:
        if not self.operations:
            return (0.0, 100.0)
        min_t = min(op.start for op in self.operations)
        finite_ends = [op.end for op in self.operations if op.end is not None]
        max_start = max(op.start for op in self.operations)
        max_t = max(finite_ends + [max_start])
        if max_t <= min_t:
            max_t = min_t + 10.0
        return (min_t, max_t)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "model": self.model,
            "initial_state": {k: unfreeze_value(v) for k, v in self.initial_state.items()},
            "options": dict(self.options),
            "operations": [op.to_dict() for op in self.operations],
        }


class ObjectModel:
    """Base interface for sequential specifications of concurrent objects."""

    name: str = "base"
    display_name: str = "Base Object"
    description: str = ""
    compositional_by_key: bool = True
    supported_ops: Tuple[str, ...] = ()

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> Any:
        return freeze_value(initial)

    def step(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, Any]:
        """Return (valid, next_state) for an 'ok' operation."""
        raise NotImplementedError

    def info_transitions(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        """Return possible post-states if an indeterminate ('info') operation took effect.

        Only state-mutating transitions need to be returned, because a no-op transition
        is equivalent to not linearizing the optional 'info' operation.
        """
        return []

    def is_read_only(self, op: Operation) -> bool:
        return False

    def format_state(self, state: Any) -> str:
        val = unfreeze_value(state)
        if val is None:
            return "nil"
        return str(val)


class KVRegisterModel(ObjectModel):
    """Atomic multi-key read/write register (linearizable key-value store)."""

    name = "kv"
    display_name = "KV Register (Read / Write)"
    description = "Multi-key atomic register supporting read(k)->v and write(k, v). Compositional per key."
    compositional_by_key = True
    supported_ops = ("read", "write", "get", "put", "set")

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> Any:
        return freeze_value(initial)

    def _norm(self, op_name: str) -> str:
        if op_name in ("read", "get"):
            return "read"
        if op_name in ("write", "put", "set"):
            return "write"
        return op_name

    def is_read_only(self, op: Operation) -> bool:
        return self._norm(op.op) == "read"

    def step(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, Any]:
        kind = self._norm(op.op)
        if kind == "read":
            return (op.result == state, state)
        if kind == "write":
            if len(op.args) < 1:
                return (False, state)
            return (True, op.args[0])
        return (False, state)

    def info_transitions(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        kind = self._norm(op.op)
        if kind == "write" and len(op.args) >= 1 and op.args[0] != state:
            return [op.args[0]]
        return []


class CASRegisterModel(KVRegisterModel):
    """Multi-key atomic register with Compare-And-Swap (CAS)."""

    name = "cas_kv"
    display_name = "CAS Register (Read / Write / CAS)"
    description = "Multi-key atomic register supporting read, write, and atomic cas(k, expected, new)->bool."
    supported_ops = ("read", "write", "get", "put", "set", "cas")

    def step(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, Any]:
        if op.op == "cas":
            if len(op.args) < 2:
                return (False, state)
            expected, new_val = op.args[0], op.args[1]
            if state == expected:
                if op.result is True or op.result == "ok":
                    return (True, new_val)
                return (False, state)
            else:
                if op.result is False or op.result == "fail":
                    return (True, state)
                return (False, state)
        return super().step(state, op, options)

    def info_transitions(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        if op.op == "cas" and len(op.args) >= 2:
            expected, new_val = op.args[0], op.args[1]
            if state == expected and new_val != state:
                return [new_val]
            return []
        return super().info_transitions(state, op, options)


class MutexModel(ObjectModel):
    """Distributed mutex / exclusive lease lock."""

    name = "mutex"
    display_name = "Distributed Mutex / Lease Lock"
    description = "Exclusive lock supporting acquire()->bool, release()->bool, and owner()->client|nil."
    compositional_by_key = True
    supported_ops = ("acquire", "lock", "release", "unlock", "owner")

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> Any:
        return freeze_value(initial)  # None means unlocked; client str means held by client

    def _norm(self, op_name: str) -> str:
        if op_name in ("acquire", "lock"):
            return "acquire"
        if op_name in ("release", "unlock"):
            return "release"
        return op_name

    def is_read_only(self, op: Operation) -> bool:
        return self._norm(op.op) == "owner"

    def step(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, Any]:
        kind = self._norm(op.op)
        holder = op.args[0] if len(op.args) >= 1 else op.client
        if kind == "acquire":
            if state is None:
                if op.result in (True, "ok", None):
                    return (True, holder)
                return (False, state)
            else:
                if op.result is False:
                    return (True, state)
                return (False, state)
        if kind == "release":
            if state == holder:
                if op.result in (True, "ok", None):
                    return (True, None)
                return (False, state)
            else:
                if op.result is False:
                    return (True, state)
                return (False, state)
        if kind == "owner":
            return (op.result == state, state)
        return (False, state)

    def info_transitions(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        kind = self._norm(op.op)
        holder = op.args[0] if len(op.args) >= 1 else op.client
        if kind == "acquire" and state is None:
            return [holder]
        if kind == "release" and state == holder:
            return [None]
        return []

    def format_state(self, state: Any) -> str:
        return "unlocked" if state is None else f"held({state})"


class FIFOQueueModel(ObjectModel):
    """Concurrent FIFO queue."""

    name = "queue"
    display_name = "FIFO Queue (Enqueue / Dequeue)"
    description = "First-in first-out queue supporting enqueue(v) and dequeue()->v|nil."
    compositional_by_key = True
    supported_ops = ("enqueue", "push", "dequeue", "pop", "peek")

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> Any:
        if initial is None:
            return ()
        if isinstance(initial, (list, tuple)):
            return tuple(freeze_value(x) for x in initial)
        return (freeze_value(initial),)

    def _norm(self, op_name: str) -> str:
        if op_name in ("enqueue", "push"):
            return "enqueue"
        if op_name in ("dequeue", "pop"):
            return "dequeue"
        return op_name

    def is_read_only(self, op: Operation) -> bool:
        return self._norm(op.op) == "peek"

    def step(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, Any]:
        kind = self._norm(op.op)
        if kind == "enqueue":
            if len(op.args) < 1:
                return (False, state)
            return (True, state + (op.args[0],))
        if kind == "dequeue":
            if not state:
                return (op.result is None, state)
            return (op.result == state[0], state[1:])
        if kind == "peek":
            expected = state[0] if state else None
            return (op.result == expected, state)
        return (False, state)

    def info_transitions(
        self, state: Any, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[Any]:
        kind = self._norm(op.op)
        if kind == "enqueue" and len(op.args) >= 1:
            return [state + (op.args[0],)]
        if kind == "dequeue" and len(state) > 0:
            return [state[1:]]
        return []

    def format_state(self, state: Any) -> str:
        return "[" + ", ".join(str(unfreeze_value(x)) for x in state) + "]"


class SetModel(ObjectModel):
    """Concurrent set supporting add, remove, contains, and snapshot."""

    name = "set"
    display_name = "Concurrent Set (Add / Remove / Contains)"
    description = "Atomic set supporting add(v)->bool|ok, remove(v)->bool|ok, contains(v)->bool, snapshot()->list."
    compositional_by_key = True
    supported_ops = ("add", "insert", "remove", "delete", "contains", "snapshot")

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> Any:
        if initial is None:
            return frozenset()
        if isinstance(initial, (list, tuple, set, frozenset)):
            return frozenset(freeze_value(x) for x in initial)
        return frozenset([freeze_value(initial)])

    def _norm(self, op_name: str) -> str:
        if op_name in ("add", "insert"):
            return "add"
        if op_name in ("remove", "delete"):
            return "remove"
        return op_name

    def is_read_only(self, op: Operation) -> bool:
        return self._norm(op.op) in ("contains", "snapshot")

    def step(
        self, state: FrozenSet[Any], op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, FrozenSet[Any]]:
        kind = self._norm(op.op)
        if kind == "add":
            if len(op.args) < 1:
                return (False, state)
            v = op.args[0]
            already = v in state
            if op.result is None or op.result == "ok":
                return (True, state | {v})
            if isinstance(op.result, bool):
                return (op.result == (not already), state | {v})
            return (False, state)
        if kind == "remove":
            if len(op.args) < 1:
                return (False, state)
            v = op.args[0]
            present = v in state
            if op.result is None or op.result == "ok":
                return (True, state - {v})
            if isinstance(op.result, bool):
                return (op.result == present, state - {v})
            return (False, state)
        if kind == "contains":
            if len(op.args) < 1:
                return (False, state)
            return (op.result == (op.args[0] in state), state)
        if kind == "snapshot":
            res_set = frozenset(op.result) if isinstance(op.result, (tuple, list, frozenset)) else None
            return (res_set == state, state)
        return (False, state)

    def info_transitions(
        self, state: FrozenSet[Any], op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[FrozenSet[Any]]:
        kind = self._norm(op.op)
        if kind == "add" and len(op.args) >= 1 and op.args[0] not in state:
            return [state | {op.args[0]}]
        if kind == "remove" and len(op.args) >= 1 and op.args[0] in state:
            return [state - {op.args[0]}]
        return []

    def format_state(self, state: Any) -> str:
        items = sorted((str(unfreeze_value(x)) for x in state))
        return "{" + ", ".join(items) + "}"


class CounterModel(ObjectModel):
    """Atomic counter / bank balance supporting read, inc, and dec."""

    name = "counter"
    display_name = "Atomic Counter / Balance"
    description = "Atomic integer counter supporting read()->int, inc(d)->int|ok, dec(d)->int|bool|ok."
    compositional_by_key = True
    supported_ops = ("read", "get", "inc", "add", "dec", "sub", "withdraw", "deposit")

    def init_state(self, initial: Any = None, options: Optional[Dict[str, Any]] = None) -> int:
        return 0 if initial is None else int(initial)

    def _norm(self, op_name: str) -> str:
        if op_name in ("read", "get"):
            return "read"
        if op_name in ("inc", "add", "deposit"):
            return "inc"
        if op_name in ("dec", "sub", "withdraw"):
            return "dec"
        return op_name

    def is_read_only(self, op: Operation) -> bool:
        return self._norm(op.op) == "read"

    def step(
        self, state: int, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> Tuple[bool, int]:
        opts = options or {}
        non_negative = bool(opts.get("non_negative", False))
        kind = self._norm(op.op)
        if kind == "read":
            return (op.result == state, state)
        if kind == "inc":
            delta = int(op.args[0]) if len(op.args) >= 1 else 1
            nxt = state + delta
            if op.result is None or op.result == "ok" or op.result is True:
                return (True, nxt)
            if isinstance(op.result, bool):
                return (False, state)
            return (op.result == nxt, nxt)
        if kind == "dec":
            delta = int(op.args[0]) if len(op.args) >= 1 else 1
            if non_negative and state < delta:
                if op.result is False:
                    return (True, state)
                return (False, state)
            nxt = state - delta
            if op.result is None or op.result == "ok" or op.result is True:
                return (True, nxt)
            if op.result is False:
                return (False, state)
            return (op.result == nxt, nxt)
        return (False, state)

    def info_transitions(
        self, state: int, op: Operation, options: Optional[Dict[str, Any]] = None
    ) -> List[int]:
        opts = options or {}
        non_negative = bool(opts.get("non_negative", False))
        kind = self._norm(op.op)
        if kind == "inc":
            delta = int(op.args[0]) if len(op.args) >= 1 else 1
            return [state + delta] if delta != 0 else []
        if kind == "dec":
            delta = int(op.args[0]) if len(op.args) >= 1 else 1
            if non_negative and state < delta:
                return []
            return [state - delta] if delta != 0 else []
        return []


_MODELS: Dict[str, ObjectModel] = {
    "kv": KVRegisterModel(),
    "cas_kv": CASRegisterModel(),
    "mutex": MutexModel(),
    "queue": FIFOQueueModel(),
    "set": SetModel(),
    "counter": CounterModel(),
}


def get_model(name: str) -> ObjectModel:
    key = (name or "kv").strip().lower()
    if key not in _MODELS:
        raise ValueError(f"Unknown object model {name!r}. Available: {', '.join(_MODELS.keys())}")
    return _MODELS[key]


def list_models() -> List[Dict[str, Any]]:
    return [
        {
            "name": m.name,
            "display_name": m.display_name,
            "description": m.description,
            "compositional_by_key": m.compositional_by_key,
            "supported_ops": list(m.supported_ops),
        }
        for m in _MODELS.values()
    ]
