"""Comprehensive automated test suite for LinProof."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from linproof import (
    History,
    Operation,
    export_history,
    get_preset,
    list_models,
    list_presets,
    list_protocols,
    parse_history,
    recommend_repair,
    simulate_protocol,
    verify_consistency_hierarchy,
    verify_linearizability,
    verify_repair,
)
from server import create_server


class TestObjectModelsAndLinearizability(unittest.TestCase):
    def test_all_models_registered(self) -> None:
        names = {m["name"] for m in list_models()}
        self.assertTrue({"kv", "cas_kv", "mutex", "queue", "set", "counter"}.issubset(names))

    def test_empty_history_is_linearizable(self) -> None:
        hist = History(operations=[], model="kv")
        res = verify_linearizability(hist)
        self.assertTrue(res.linearizable)
        self.assertEqual(res.status, "linearizable")
        self.assertEqual(res.global_linearization, [])

    def test_linearizable_concurrent_kv(self) -> None:
        hist = get_preset("linearizable_concurrent_kv")
        res = verify_linearizability(hist)
        self.assertTrue(res.linearizable)
        self.assertEqual(len(res.global_linearization), len(hist.operations))
        # Every linearization point must fall within [op.start, op.end]
        op_map = {op.id: op for op in hist.operations}
        for step in res.global_linearization:
            op = op_map[step.op_id]
            self.assertGreaterEqual(step.linearization_time, op.start - 1e-6)
            if op.end is not None:
                self.assertLessEqual(step.linearization_time, op.end + 1e-6)

    def test_stale_read_minimal_witness(self) -> None:
        hist = get_preset("stale_read_quorum")
        res = verify_linearizability(hist)
        self.assertFalse(res.linearizable)
        self.assertEqual(len(res.witnesses), 1)
        w = res.witnesses[0]
        self.assertEqual(w.anomaly_type, "stale_read")
        self.assertEqual(set(w.minimal_op_ids), {"op1", "op2", "op3"})
        self.assertTrue(w.verified_minimal)

    def test_thin_air_read_detected(self) -> None:
        hist = History(
            model="kv",
            operations=[
                Operation(id="op1", client="C1", op="write", key="x", args=(1,), result=None, start=0, end=5),
                Operation(id="op2", client="C2", op="read", key="x", args=(), result=999, start=6, end=10),
            ],
        )
        res = verify_linearizability(hist)
        self.assertFalse(res.linearizable)
        self.assertEqual(res.witnesses[0].anomaly_type, "thin_air_read")
        self.assertEqual(res.witnesses[0].minimal_op_ids, ["op2"])

    def test_timeout_info_write_linearizable(self) -> None:
        hist = get_preset("timeout_info_crash_recovery")
        res = verify_linearizability(hist)
        self.assertTrue(res.linearizable)
        info_steps = [s for s in res.global_linearization if s.was_indeterminate]
        self.assertEqual(len(info_steps), 1)
        self.assertEqual(info_steps[0].op_id, "op2")

    def test_split_brain_mutex_witness(self) -> None:
        hist = get_preset("split_brain_mutex")
        res = verify_linearizability(hist)
        self.assertFalse(res.linearizable)
        w = res.witnesses[0]
        self.assertEqual(w.anomaly_type, "mutual_exclusion_violation")
        self.assertEqual(set(w.minimal_op_ids), {"op1", "op3"})

    def test_cas_atomic_election(self) -> None:
        hist = get_preset("cas_atomic_election")
        res = verify_linearizability(hist)
        self.assertTrue(res.linearizable)

    def test_fifo_queue_reordering_witness(self) -> None:
        hist = get_preset("fifo_queue_reordering")
        res = verify_linearizability(hist)
        self.assertFalse(res.linearizable)
        w = res.witnesses[0]
        self.assertEqual(w.anomaly_type, "fifo_violation")
        self.assertEqual(set(w.minimal_op_ids), {"op1", "op2", "op3"})

    def test_set_and_counter_models(self) -> None:
        set_hist = History(
            model="set",
            operations=[
                Operation(id="s1", client="C1", op="add", key="tags", args=("a",), result=True, start=0, end=5),
                Operation(id="s2", client="C2", op="contains", key="tags", args=("a",), result=True, start=6, end=10),
                Operation(id="s3", client="C1", op="remove", key="tags", args=("a",), result=True, start=12, end=18),
                Operation(id="s4", client="C2", op="contains", key="tags", args=("a",), result=False, start=20, end=24),
            ],
        )
        self.assertTrue(verify_linearizability(set_hist).linearizable)

        cnt_bad = History(
            model="counter",
            operations=[
                Operation(id="c1", client="C1", op="inc", key="bal", args=(1,), result=1, start=0, end=5),
                Operation(id="c2", client="C2", op="inc", key="bal", args=(1,), result=1, start=6, end=10),
            ],
        )
        res = verify_linearizability(cnt_bad)
        self.assertFalse(res.linearizable)
        self.assertEqual(res.witnesses[0].anomaly_type, "lost_update")

    def test_multi_key_compositional_partitioning(self) -> None:
        hist = History(
            model="kv",
            operations=[
                Operation(id="a1", client="C1", op="write", key="a", args=(1,), result=None, start=0, end=5),
                Operation(id="a2", client="C2", op="read", key="a", args=(), result=1, start=6, end=10),
                Operation(id="b1", client="C1", op="write", key="b", args=(10,), result=None, start=0, end=5),
                Operation(id="b2", client="C2", op="read", key="b", args=(), result=None, start=6, end=10),
            ],
        )
        res = verify_linearizability(hist)
        self.assertFalse(res.linearizable)
        statuses = {p.key: p.status for p in res.partitions}
        self.assertEqual(statuses["a"], "linearizable")
        self.assertEqual(statuses["b"], "non_linearizable")


class TestConsistencyHierarchy(unittest.TestCase):
    def test_hierarchy_separation_across_presets(self) -> None:
        # Linearizable
        h_lin = get_preset("linearizable_concurrent_kv")
        hier_lin = verify_consistency_hierarchy(h_lin, verify_linearizability(h_lin))
        self.assertEqual(hier_lin["tier"], "linearizable")

        # Sequentially consistent, not linearizable
        h_seq = get_preset("stale_read_quorum")
        hier_seq = verify_consistency_hierarchy(h_seq, verify_linearizability(h_seq))
        self.assertEqual(hier_seq["tier"], "sequential")
        self.assertTrue(hier_seq["sequential"]["satisfied"])
        self.assertTrue(hier_seq["causal"]["satisfied"])

        # Causally consistent, not sequentially consistent
        h_cau = get_preset("causal_not_sequential")
        hier_cau = verify_consistency_hierarchy(h_cau, verify_linearizability(h_cau))
        self.assertEqual(hier_cau["tier"], "causal")
        self.assertFalse(hier_cau["sequential"]["satisfied"])
        self.assertTrue(hier_cau["causal"]["satisfied"])

        # Cross-key causal violation
        h_viol = get_preset("causal_violation_cross_key")
        hier_viol = verify_consistency_hierarchy(h_viol, verify_linearizability(h_viol))
        self.assertFalse(hier_viol["causal"]["satisfied"])
        self.assertNotIn(hier_viol["tier"], ("linearizable", "sequential", "causal"))


class TestParserAndExporter(unittest.TestCase):
    def test_roundtrip_all_formats(self) -> None:
        orig = get_preset("linearizable_concurrent_kv")
        for fmt in ("json", "porcupine", "jepsen", "csv"):
            with self.subTest(fmt=fmt):
                exported = export_history(orig, fmt=fmt)
                parsed = parse_history(exported, default_model=orig.model)
                self.assertEqual(len(parsed.operations), len(orig.operations))
                self.assertTrue(verify_linearizability(parsed).linearizable)


class TestSimulatorAndRepairs(unittest.TestCase):
    def test_all_protocols_repair_empirically(self) -> None:
        protocols = list_protocols()
        self.assertGreaterEqual(len(protocols), 5)
        for pr in protocols:
            with self.subTest(protocol=pr["id"]):
                hist, eff = simulate_protocol(pr["id"], pr["defaults"])
                self.assertGreater(len(hist.operations), 0)
                rec = recommend_repair(pr["id"], eff)
                self.assertIn("recommended_params", rec)
                rv = verify_repair(pr["id"], eff, num_seeds=5)
                self.assertEqual(rv["after_passed"], 5)
                self.assertTrue(rv["all_repaired_passed"])


class TestCLIAndHTTPServer(unittest.TestCase):
    def test_cli_list_and_preset(self) -> None:
        proc_list = subprocess.run(
            [sys.executable, "-m", "linproof", "list"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_list.returncode, 0)
        self.assertIn("stale_read_quorum", proc_list.stdout)

        proc_ok = subprocess.run(
            [sys.executable, "-m", "linproof", "preset", "linearizable_concurrent_kv", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0)
        data = json.loads(proc_ok.stdout)
        self.assertTrue(data["linearizability"]["linearizable"])

        proc_fail = subprocess.run(
            [sys.executable, "-m", "linproof", "preset", "stale_read_quorum"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_fail.returncode, 1)
        self.assertIn("stale_read", proc_fail.stdout)

    def test_http_server_endpoints_and_static_assets(self) -> None:
        srv = create_server("127.0.0.1", 0, verbose=False)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            # Static assets
            for asset in ("/", "/styles.css", "/app.js"):
                with urllib.request.urlopen(base + asset, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertGreater(len(resp.read()), 200)

            # GET /api/meta
            with urllib.request.urlopen(base + "/api/meta", timeout=5) as resp:
                meta = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(meta["presets"]), 8)
                self.assertGreaterEqual(len(meta["protocols"]), 5)

            # GET /api/preset
            with urllib.request.urlopen(base + "/api/preset?id=stale_read_quorum", timeout=5) as resp:
                preset_res = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(preset_res["linearizability"]["linearizable"])
                self.assertEqual(preset_res["linearizability"]["witnesses"][0]["anomaly_type"], "stale_read")

            # POST /api/analyze
            req_body = json.dumps({"history": preset_res["history"], "model": "kv"}).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/analyze",
                data=req_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                ana = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(ana["linearizability"]["linearizable"])

            # POST /api/simulate
            sim_req = urllib.request.Request(
                base + "/api/simulate",
                data=json.dumps({"protocol": "quorum_kv", "params": {"seed": 42}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(sim_req, timeout=5) as resp:
                sim = json.loads(resp.read().decode("utf-8"))
                self.assertIn("recommendation", sim)

            # POST /api/verify-repair
            rep_req = urllib.request.Request(
                base + "/api/verify-repair",
                data=json.dumps({"protocol": "async_primary_backup", "num_seeds": 4}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(rep_req, timeout=10) as resp:
                rep = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rep["after_passed"], 4)

            # Path traversal guard
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + "/../server.py", timeout=5)
            self.assertIn(ctx.exception.code, (403, 404))
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
