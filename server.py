#!/usr/bin/env python3
"""AI Poker Night: web server. Run `python3 server.py`, open http://127.0.0.1:8765"""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from poker.match import MATCH_DIR, Match, load_history
from poker.players import DRIVERS, driver_status

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
PORT = int(os.environ.get("PORT", "8765"))

STATE = {"match": None}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB, **kw)

    def log_message(self, fmt, *args):
        if "/api/live" not in (args[0] if args else ""):
            sys.stderr.write("%s\n" % (fmt % args))

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/drivers":
            return self._json(driver_status())
        if path == "/api/matches":
            files = sorted((f for f in os.listdir(MATCH_DIR) if f.endswith(".jsonl")),
                           reverse=True) if os.path.isdir(MATCH_DIR) else []
            m = STATE["match"]
            return self._json({"matches": [f[:-6] for f in files],
                               "live": m.id if m else None,
                               "running": bool(m and m.running)})
        if path.startswith("/api/match/"):
            mid = os.path.basename(path[len("/api/match/"):])
            fp = os.path.join(MATCH_DIR, mid + ".jsonl")
            if not os.path.exists(fp):
                return self._json({"error": "not found"}, 404)
            m = STATE["match"]
            if m and m.id == mid and m.running:  # live match: serve the redacted view
                with m.cond:
                    evs = list(m.events)
                return self._json([m.redact(e) for e in evs])
            with open(fp) as f:
                return self._json([json.loads(line) for line in f if line.strip()])
        if path == "/api/history":
            return self._json(load_history())
        if path == "/api/live":
            return self.stream()
        return super().do_GET()

    def stream(self):
        q = self.path.split("?", 1)[1] if "?" in self.path else ""
        params = dict(p.split("=", 1) for p in q.split("&") if "=" in p)
        pos = int(params.get("from", 0))
        want = params.get("id")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        m = STATE["match"]
        if not m or (want and want != m.id):
            self.wfile.write(b"event: idle\ndata: {}\n\n")
            return
        try:
            while True:
                with m.cond:
                    if pos >= len(m.events):
                        m.cond.wait(timeout=15)
                    batch = m.events[pos:]
                if not batch:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    if STATE["match"] is not m:
                        return
                    continue
                for ev in batch:
                    ev = m.redact(ev)
                    self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
                pos += len(batch)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/start":
            m = STATE["match"]
            if m and m.running:
                return self._json({"error": "A match is already running"}, 409)
            try:
                cfg = {
                    "players": [{"name": str(p["name"])[:24], "kind": p["kind"],
                                 "model": (p.get("model") or "").strip() or None,
                                 "effort": (p.get("effort") or "").strip() or None}
                                for p in body["players"]],
                    "hands": max(1, min(500, int(body.get("hands", 30)))),
                    "stack": max(20, int(body.get("stack", 1000))),
                    "sb": max(1, int(body.get("sb", 5))),
                    "bb": max(2, int(body.get("bb", 10))),
                    "blind_up_every": max(0, int(body.get("blind_up_every", 0))),
                    "showdown_pause": max(0, min(120, int(body.get("showdown_pause", 12)))),
                    "hand_pause": max(0, min(60, int(body.get("hand_pause", 3)))),
                    "seed": body.get("seed") or None,
                }
                assert 2 <= len(cfg["players"]) <= 6
                assert all(p["kind"] in DRIVERS for p in cfg["players"])
                assert sum(p["kind"] == "human" for p in cfg["players"]) <= 1, "only one human seat"
            except (KeyError, ValueError, AssertionError, TypeError) as e:
                return self._json({"error": f"Invalid settings: {e}"}, 400)
            m = Match(cfg)
            STATE["match"] = m
            threading.Thread(target=m.run, daemon=True).start()
            return self._json({"id": m.id})
        if self.path == "/api/act":
            m = STATE["match"]
            if not (m and m.running and m.human_seats):
                return self._json({"error": "no human seat in a running match"}, 409)
            m.players[m.human_seats[0]].submit(body.get("action"), body.get("amount"),
                                               str(body.get("talk") or "")[:300])
            return self._json({"ok": True})
        if self.path == "/api/next":
            m = STATE["match"]
            if m:
                m.next_evt.set()
            return self._json({"ok": True})
        if self.path == "/api/stop":
            m = STATE["match"]
            if m:
                m.stop_flag = True
                m.next_evt.set()
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    os.makedirs(MATCH_DIR, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    print(f"AI Poker Night: http://127.0.0.1:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
