"""Parsers and exporters for concurrent execution histories.

Supports:
- LinProof native History JSON (`{"model": "kv", "operations": [...]}`)
- Porcupine-compatible operation list JSON (`[{"clientId": 0, "input": {...}, "call": 10, "output": ..., "return": 25}]`)
- Jepsen-style event log JSON / JSONL (`{"type": "invoke"|"ok"|"fail"|"info", "process": 0, "f": "write", "value": ..., "time": ...}`)
- CSV (`id,client,op,key,args,result,start,end,status`)
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, List, Optional, Tuple

from .models import DEFAULT_KEY, History, Operation, freeze_value, unfreeze_value


def _parse_scalar(text: str) -> Any:
    s = text.strip()
    if s == "" or s.lower() in ("null", "nil", "none"):
        return None
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass
    return s


def _parse_jepsen_events(events: List[Dict[str, Any]], model: str = "kv") -> History:
    """Pair invoke + ok/fail/info events into Operation intervals."""
    pending: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    ops: List[Operation] = []
    op_counter = 0

    for idx, ev in enumerate(events):
        ev_type = str(ev.get("type", "")).strip().lower()
        proc = str(ev.get("process", ev.get("client", "C0")))
        ts = float(ev.get("time", idx * 10))
        if ev_type == "invoke":
            pending[proc] = (idx, ev)
        elif ev_type in ("ok", "fail", "info"):
            inv_pair = pending.pop(proc, None)
            if inv_pair is None:
                continue
            inv_idx, inv = inv_pair
            op_counter += 1
            f_name = str(ev.get("f", inv.get("f", inv.get("op", "read")))).strip().lower()
            raw_key = ev.get("key", inv.get("key", DEFAULT_KEY))
            inv_val = inv.get("value")
            ret_val = ev.get("value")

            # Support Jepsen [key, val] pair syntax when key isn't explicit
            if raw_key == DEFAULT_KEY and isinstance(inv_val, list) and len(inv_val) == 2 and f_name in ("read", "write", "cas"):
                raw_key = str(inv_val[0])
                inv_val = inv_val[1]
                if isinstance(ret_val, list) and len(ret_val) == 2:
                    ret_val = ret_val[1]

            args: Tuple[Any, ...] = ()
            result: Any = None
            if f_name in ("write", "put", "set", "enqueue", "add", "remove", "contains"):
                if inv_val is not None:
                    args = (freeze_value(inv_val),)
                if ev_type == "ok" and f_name in ("add", "remove", "contains"):
                    result = freeze_value(ret_val)
            elif f_name == "cas":
                if isinstance(inv_val, (list, tuple)) and len(inv_val) >= 2:
                    args = (freeze_value(inv_val[0]), freeze_value(inv_val[1]))
                result = True if ev_type == "ok" else (False if ev_type == "fail" else None)
            elif f_name in ("inc", "dec"):
                args = (freeze_value(inv_val if inv_val is not None else 1),)
                result = freeze_value(ret_val)
            else:
                result = freeze_value(ret_val)

            start_t = float(inv.get("time", inv_idx * 10))
            status = ev_type
            # For CAS in Jepsen, :fail often means CAS mismatch (semantic False) if flag is absent;
            # keep status='fail' as protocol abort unless explicit result=False on ok.
            end_t = None if status == "info" else max(start_t, ts)
            ops.append(
                Operation(
                    id=f"op{op_counter}",
                    client=proc if proc.startswith("C") else f"C{proc}",
                    op=f_name,
                    key=str(raw_key) if raw_key not in (None, "") else DEFAULT_KEY,
                    args=args,
                    result=result,
                    start=start_t,
                    end=end_t,
                    status=status,
                )
            )

    # Any unreturned invokes become indeterminate ('info') operations
    for proc, (inv_idx, inv) in pending.items():
        op_counter += 1
        f_name = str(inv.get("f", inv.get("op", "read"))).strip().lower()
        raw_key = inv.get("key", DEFAULT_KEY)
        inv_val = inv.get("value")
        args = ()
        if f_name in ("write", "put", "set", "enqueue", "add", "remove") and inv_val is not None:
            args = (freeze_value(inv_val),)
        elif f_name == "cas" and isinstance(inv_val, (list, tuple)) and len(inv_val) >= 2:
            args = (freeze_value(inv_val[0]), freeze_value(inv_val[1]))
        ops.append(
            Operation(
                id=f"op{op_counter}",
                client=proc if proc.startswith("C") else f"C{proc}",
                op=f_name,
                key=str(raw_key) if raw_key not in (None, "") else DEFAULT_KEY,
                args=args,
                result=None,
                start=float(inv.get("time", inv_idx * 10)),
                end=None,
                status="info",
            )
        )

    ops.sort(key=lambda o: (o.start, o.id))
    return History(operations=ops, model=model, name="Imported Jepsen Event Log")


def _parse_porcupine_ops(items: List[Dict[str, Any]], model: str = "kv") -> History:
    """Parse Porcupine Operation JSON format: [{clientId, input, call, output, return}]."""
    ops: List[Operation] = []
    for idx, item in enumerate(items):
        cid = item.get("clientId", item.get("ClientId", item.get("client", 0)))
        client = str(cid) if str(cid).startswith("C") else f"C{cid}"
        call_t = float(item.get("call", item.get("Call", 0)))
        ret_raw = item.get("return", item.get("Return"))
        ret_t = None if ret_raw is None else float(ret_raw)

        inp = item.get("input", item.get("Input"))
        out = item.get("output", item.get("Output"))
        op_name = "read"
        key = DEFAULT_KEY
        args: Tuple[Any, ...] = ()
        result: Any = freeze_value(out)

        if isinstance(inp, dict):
            op_name = str(inp.get("op", inp.get("Op", "write" if "value" in inp or "Value" in inp else "read"))).lower()
            key = str(inp.get("key", inp.get("Key", DEFAULT_KEY)) or DEFAULT_KEY)
            if op_name == "cas":
                args = (
                    freeze_value(inp.get("expected", inp.get("from"))),
                    freeze_value(inp.get("new", inp.get("to"))),
                )
            elif "value" in inp or "Value" in inp:
                val = inp.get("value", inp.get("Value"))
                if val is not None or op_name in ("write", "put", "enqueue"):
                    args = (freeze_value(val),)
            elif "args" in inp and isinstance(inp["args"], list):
                args = tuple(freeze_value(a) for a in inp["args"])
        elif isinstance(inp, list) and inp:
            op_name = str(inp[0]).lower()
            args = tuple(freeze_value(a) for a in inp[1:])
        elif isinstance(inp, str):
            op_name = inp.lower()

        status = "info" if ret_t is None else "ok"
        ops.append(
            Operation(
                id=str(item.get("id", f"op{idx + 1}")),
                client=client,
                op=op_name,
                key=key,
                args=args,
                result=result,
                start=call_t,
                end=ret_t,
                status=status,
            )
        )
    return History(operations=ops, model=model, name="Imported Porcupine History")


def _parse_csv(text: str, model: str = "kv") -> History:
    reader = csv.DictReader(io.StringIO(text.strip()))
    ops: List[Operation] = []
    for idx, row in enumerate(reader):
        norm_row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        op_id = norm_row.get("id") or f"op{idx + 1}"
        client = norm_row.get("client") or "C1"
        op_name = (norm_row.get("op") or "read").lower()
        key = norm_row.get("key") or DEFAULT_KEY
        args_raw = norm_row.get("args") or norm_row.get("value") or ""
        if args_raw == "":
            args: Tuple[Any, ...] = ()
        elif args_raw.startswith("[") and args_raw.endswith("]"):
            args = tuple(freeze_value(x) for x in json.loads(args_raw))
        elif ";" in args_raw:
            args = tuple(freeze_value(_parse_scalar(x)) for x in args_raw.split(";"))
        else:
            args = (freeze_value(_parse_scalar(args_raw)),)

        result = freeze_value(_parse_scalar(norm_row.get("result", "")))
        start = float(norm_row["start"])
        end_str = norm_row.get("end", "")
        end = None if end_str in ("", "null", "None", "nil") else float(end_str)
        status = (norm_row.get("status") or ("info" if end is None else "ok")).lower()
        ops.append(
            Operation(
                id=op_id,
                client=client,
                op=op_name,
                key=key,
                args=args,
                result=result,
                start=start,
                end=end,
                status=status,
            )
        )
    return History(operations=ops, model=model, name="Imported CSV History")


def parse_history(raw: Any, default_model: str = "kv") -> History:
    """Auto-detect format and parse a concurrent execution history into a History object."""
    if isinstance(raw, History):
        return raw

    data: Any = raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            raise ValueError("Empty history input")
        # Try JSON first
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            # Try JSONL (Jepsen event lines or op lines)
            lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
            if lines and lines[0].startswith("{"):
                try:
                    data = [json.loads(ln) for ln in lines]
                except json.JSONDecodeError:
                    return _parse_csv(stripped, model=default_model)
            else:
                return _parse_csv(stripped, model=default_model)

    if isinstance(data, dict):
        if "operations" in data and isinstance(data["operations"], list):
            model = str(data.get("model", default_model)).strip().lower()
            ops = [
                Operation.from_dict(item, default_id=f"op{i + 1}")
                for i, item in enumerate(data["operations"])
            ]
            init_state = {
                str(k): freeze_value(v) for k, v in (data.get("initial_state") or {}).items()
            }
            return History(
                operations=ops,
                model=model,
                initial_state=init_state,
                name=str(data.get("name", "Imported History")),
                description=str(data.get("description", "")),
                options=dict(data.get("options") or {}),
            )
        if "events" in data and isinstance(data["events"], list):
            return _parse_jepsen_events(
                data["events"], model=str(data.get("model", default_model)).strip().lower()
            )
        raise ValueError("JSON object must contain an 'operations' or 'events' array")

    if isinstance(data, list):
        if not data:
            return History(operations=[], model=default_model, name="Empty History")
        first = data[0]
        if isinstance(first, dict):
            if "type" in first and first["type"] in ("invoke", "ok", "fail", "info"):
                return _parse_jepsen_events(data, model=default_model)
            if "call" in first or "Call" in first:
                return _parse_porcupine_ops(data, model=default_model)
            ops = [
                Operation.from_dict(item, default_id=f"op{i + 1}")
                for i, item in enumerate(data)
            ]
            return History(operations=ops, model=default_model, name="Imported Operation List")

    raise ValueError("Unsupported history format. Provide LinProof JSON, Porcupine JSON, Jepsen JSONL, or CSV.")


def export_history(history: History, fmt: str = "json") -> str:
    """Export a History to 'json', 'porcupine', 'jepsen', or 'csv'."""
    fmt = (fmt or "json").strip().lower()
    if fmt == "json":
        return json.dumps(history.to_dict(), indent=2)

    if fmt == "porcupine":
        out = []
        for idx, op in enumerate(history.operations):
            cid_str = op.client[1:] if op.client.startswith("C") and op.client[1:].isdigit() else idx
            try:
                cid: Any = int(cid_str)
            except (TypeError, ValueError):
                cid = op.client
            inp: Dict[str, Any] = {"op": op.op}
            if op.key != DEFAULT_KEY:
                inp["key"] = op.key
            if op.op == "cas" and len(op.args) >= 2:
                inp["expected"] = unfreeze_value(op.args[0])
                inp["new"] = unfreeze_value(op.args[1])
            elif len(op.args) == 1:
                inp["value"] = unfreeze_value(op.args[0])
            elif len(op.args) > 1:
                inp["args"] = [unfreeze_value(a) for a in op.args]
            out.append(
                {
                    "clientId": cid,
                    "input": inp,
                    "call": op.start,
                    "output": unfreeze_value(op.result),
                    "return": op.end,
                }
            )
        return json.dumps(out, indent=2)

    if fmt == "jepsen":
        events: List[Tuple[float, int, Dict[str, Any]]] = []
        for idx, op in enumerate(history.operations):
            inv_val: Any = None
            if len(op.args) == 1:
                inv_val = unfreeze_value(op.args[0])
            elif len(op.args) > 1:
                inv_val = [unfreeze_value(a) for a in op.args]
            inv_ev: Dict[str, Any] = {
                "type": "invoke",
                "process": op.client,
                "f": op.op,
                "time": op.start,
            }
            if op.key != DEFAULT_KEY:
                inv_ev["key"] = op.key
            if inv_val is not None:
                inv_ev["value"] = inv_val
            events.append((op.start, idx * 2, inv_ev))

            ret_ev: Dict[str, Any] = {
                "type": op.status,
                "process": op.client,
                "f": op.op,
                "time": op.end if op.end is not None else op.start,
            }
            if op.key != DEFAULT_KEY:
                ret_ev["key"] = op.key
            if op.status == "ok":
                ret_ev["value"] = unfreeze_value(op.result)
            events.append((ret_ev["time"], idx * 2 + 1, ret_ev))
        events.sort(key=lambda t: (t[0], t[1]))
        return "\n".join(json.dumps(ev) for _, _, ev in events)

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "client", "op", "key", "args", "result", "start", "end", "status"])
        for op in history.operations:
            args_col = ";".join(str(unfreeze_value(a)) for a in op.args)
            res_col = "" if op.result is None else str(unfreeze_value(op.result))
            end_col = "" if op.end is None else str(op.end)
            writer.writerow(
                [op.id, op.client, op.op, op.key, args_col, res_col, op.start, end_col, op.status]
            )
        return buf.getvalue()

    raise ValueError(f"Unknown export format: {fmt!r}")
