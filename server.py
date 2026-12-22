#!/usr/bin/env python3
"""Local HTTP server for the LinProof interactive browser workbench.

Zero external dependencies; binds strictly to 127.0.0.1 for privacy-first local execution.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Tuple

from linproof import (
    __version__,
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

WEB_ROOT = (Path(__file__).resolve().parent / "web").resolve()
MAX_BODY_BYTES = 4 * 1024 * 1024  # 4 MB local payload cap


def _analyze_history(hist: Any, extract_witness: bool = True) -> Dict[str, Any]:
    lin = verify_linearizability(hist, extract_witness=extract_witness)
    hier = verify_consistency_hierarchy(hist, lin)
    return {
        "history": hist.to_dict(),
        "linearizability": lin.to_dict(),
        "hierarchy": hier,
    }


class LinProofHandler(BaseHTTPRequestHandler):
    server_version = f"LinProof/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:
        # Quiet logging during tests or normal local runs unless verbose flag is set
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length_hdr = self.headers.get("Content-Length", "0")
        try:
            length = int(length_hdr)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError(f"Request body exceeds maximum size ({MAX_BODY_BYTES} bytes)")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Invalid JSON payload: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON request body must be an object")
        return data

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (WEB_ROOT / clean).resolve()
        try:
            target.relative_to(WEB_ROOT)
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN, "Access denied")
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/meta":
                self._send_json(
                    {
                        "version": __version__,
                        "models": list_models(),
                        "presets": list_presets(),
                        "protocols": list_protocols(),
                    }
                )
                return

            if path == "/api/preset":
                preset_id = (qs.get("id") or ["stale_read_quorum"])[0]
                hist = get_preset(preset_id)
                self._send_json(_analyze_history(hist))
                return

            if path.startswith("/api/"):
                self._send_json({"error": f"Unknown endpoint: {path}"}, status=HTTPStatus.NOT_FOUND)
                return

            self._serve_static(path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": f"Internal error: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/analyze":
                default_model = str(body.get("model", "kv"))
                extract_witness = bool(body.get("extract_witness", True))
                source = body.get("history", body.get("raw", body))
                hist = parse_history(source, default_model=default_model)
                if "model" in body and body["model"]:
                    hist.model = str(body["model"]).strip().lower()
                if "initial_state" in body and isinstance(body["initial_state"], dict):
                    hist.initial_state = dict(body["initial_state"])
                if "options" in body and isinstance(body["options"], dict):
                    hist.options = dict(body["options"])
                self._send_json(_analyze_history(hist, extract_witness=extract_witness))
                return

            if path == "/api/parse":
                raw = body.get("raw", "")
                default_model = str(body.get("model", "kv"))
                hist = parse_history(raw, default_model=default_model)
                self._send_json(_analyze_history(hist))
                return

            if path == "/api/export":
                fmt = str(body.get("format", "json"))
                hist = parse_history(body.get("history", body))
                content = export_history(hist, fmt=fmt)
                self._send_json({"format": fmt, "content": content})
                return

            if path == "/api/simulate":
                protocol = str(body.get("protocol", "quorum_kv"))
                params = body.get("params") or {}
                hist, eff_params = simulate_protocol(protocol, params)
                res = _analyze_history(hist)
                res["protocol"] = protocol
                res["params"] = eff_params
                res["recommendation"] = recommend_repair(protocol, eff_params)
                self._send_json(res)
                return

            if path == "/api/verify-repair":
                protocol = str(body.get("protocol", "quorum_kv"))
                orig_params = body.get("original_params") or body.get("params") or {}
                rep_params = body.get("repaired_params")
                num_seeds = max(1, min(25, int(body.get("num_seeds", 10))))
                rv = verify_repair(protocol, orig_params, rep_params, num_seeds=num_seeds)
                sample_hist = parse_history(rv["sample_history"])
                rv["sample_analysis"] = _analyze_history(sample_hist)
                self._send_json(rv)
                return

            self._send_json({"error": f"Unknown endpoint: {path}"}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": f"Internal error: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(host: str = "127.0.0.1", port: int = 8765, verbose: bool = False) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), LinProofHandler)
    srv.verbose = verbose  # type: ignore[attr-defined]
    return srv


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the local LinProof browser workbench")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the web browser")
    parser.add_argument("--verbose", action="store_true", help="Log HTTP requests to stderr")
    args = parser.parse_args()

    srv = create_server(args.host, args.port, verbose=args.verbose)
    actual_port = srv.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"LinProof v{__version__} running locally at {url}")
    print("Press Ctrl+C to stop.")

    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down LinProof server...")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
