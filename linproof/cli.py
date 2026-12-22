"""Command-line interface for LinProof."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .consistency import verify_consistency_hierarchy
from .linearizability import verify_linearizability
from .models import list_models
from .parser import parse_history
from .presets import get_preset, list_presets
from .simulator import list_protocols, recommend_repair, simulate_protocol, verify_repair


def analyze_history_dict(history_obj: Any) -> Dict[str, Any]:
    lin = verify_linearizability(history_obj)
    hier = verify_consistency_hierarchy(history_obj, lin)
    return {
        "history": history_obj.to_dict(),
        "linearizability": lin.to_dict(),
        "hierarchy": hier,
    }


def _print_report(payload: Dict[str, Any]) -> None:
    hist = payload["history"]
    lin = payload["linearizability"]
    hier = payload["hierarchy"]

    verdict = "LINEARIZABLE" if lin["linearizable"] is True else (
        "NON-LINEARIZABLE" if lin["linearizable"] is False else "INDETERMINATE (TIMEOUT)"
    )
    print(f"=== LinProof Report: {hist.get('name', 'History')} ===")
    print(f"Model:      {lin['model']} ({lin['total_ops']} operations)")
    print(f"Verdict:    {verdict} ({lin['total_states_explored']} states, {lin['elapsed_ms']} ms)")
    print(f"Strongest:  {hier['strongest_model']}")
    print(
        f"Hierarchy:  Linearizable={lin['status']} | "
        f"Sequential={hier['sequential']['status']} | "
        f"Causal={hier['causal']['status']}"
    )
    sess = hier["session"]
    if sess.get("applicable"):
        print(
            f"Session:    RYW={sess['read_your_writes']['status']} | "
            f"MonotonicReads={sess['monotonic_reads']['status']}"
        )

    if lin["linearizable"] is True and lin["global_linearization"]:
        print("\nLinearization Order:")
        for idx, step in enumerate(lin["global_linearization"], 1):
            info_tag = " [from :info]" if step["was_indeterminate"] else ""
            print(
                f"  {idx:>2}. t={step['linearization_time']:<6g}  "
                f"{step['client']:<4} {step['op_id']:<5} {step['label']:<28} "
                f"{step['state_before']} -> {step['state_after']}{info_tag}"
            )
    elif lin["witnesses"]:
        print("\nMinimal Non-Linearizable Witness:")
        for w in lin["witnesses"]:
            min_tag = "1-minimal verified" if w["verified_minimal"] else "approximate core"
            print(f"  [{w['anomaly_type']}] {w['title']} ({min_tag})")
            print(f"  Core ops ({len(w['minimal_op_ids'])}): {', '.join(w['minimal_op_ids'])}")
            print(f"  Diagnosis: {w['explanation']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="linproof",
        description="LinProof — Local Linearizability & Distributed Consistency Model Verifier",
    )
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser("check", help="Verify a concurrent history file (JSON, Porcupine, Jepsen JSONL, CSV)")
    p_check.add_argument("file", help="Path to history file (or '-' for stdin)")
    p_check.add_argument("--model", default="kv", help="Object model: kv, cas_kv, mutex, queue, set, counter")
    p_check.add_argument("--json", action="store_true", help="Emit full JSON report")

    p_preset = sub.add_parser("preset", help="Run verification on a built-in benchmark preset")
    p_preset.add_argument("preset_id", help="Preset identifier (see 'linproof list')")
    p_preset.add_argument("--json", action="store_true", help="Emit full JSON report")

    p_sim = sub.add_parser("simulate", help="Simulate a distributed protocol and verify linearizability")
    p_sim.add_argument("protocol", help="Protocol ID (quorum_kv, async_primary_backup, leader_lease, cache_aside, non_atomic_counter)")
    p_sim.add_argument("--verify-repair", action="store_true", help="Also run 10-seed empirical repair verification")
    p_sim.add_argument("--seed", type=int, default=None, help="Override random seed")
    p_sim.add_argument("--json", action="store_true", help="Emit full JSON report")

    sub.add_parser("list", help="List available object models, presets, and simulator protocols")

    args = parser.parse_args(argv)

    if args.command == "list":
        print("Object Models:")
        for m in list_models():
            print(f"  - {m['name']:<10} {m['display_name']}")
        print("\nBenchmark Presets:")
        for p in list_presets():
            print(f"  - {p['id']:<30} [{p['model']}] {p['name']}")
        print("\nFault Simulator Protocols:")
        for pr in list_protocols():
            print(f"  - {pr['id']:<24} [{pr['model']}] {pr['name']}")
        return 0

    if args.command == "check":
        try:
            raw_text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            hist = parse_history(raw_text, default_model=args.model)
            payload = analyze_history_dict(hist)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            _print_report(payload)
        lin_val = payload["linearizability"]["linearizable"]
        return 0 if lin_val is True else (1 if lin_val is False else 2)

    if args.command == "preset":
        try:
            hist = get_preset(args.preset_id)
            payload = analyze_history_dict(hist)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            _print_report(payload)
        lin_val = payload["linearizability"]["linearizable"]
        return 0 if lin_val is True else (1 if lin_val is False else 2)

    if args.command == "simulate":
        try:
            overrides = {"seed": args.seed} if args.seed is not None else None
            hist, eff_cfg = simulate_protocol(args.protocol, overrides)
            payload = analyze_history_dict(hist)
            payload["protocol"] = args.protocol
            payload["params"] = eff_cfg
            payload["recommendation"] = recommend_repair(args.protocol, eff_cfg)
            if args.verify_repair:
                payload["repair_verification"] = verify_repair(args.protocol, eff_cfg, num_seeds=10)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            _print_report(payload)
            print(f"\nRecommended Repair: {payload['recommendation']['summary']}")
            if "repair_verification" in payload:
                rv = payload["repair_verification"]
                print(
                    f"Repair Verification ({rv['num_seeds']} seeds): "
                    f"before={rv['before_passed']}/{rv['num_seeds']} linearizable -> "
                    f"after={rv['after_passed']}/{rv['num_seeds']} linearizable"
                )
        return 0

    parser.print_help()
    return 0
