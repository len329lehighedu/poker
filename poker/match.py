"""Runs a match: deals hands, asks players, records every event."""
from __future__ import annotations

import json
import os
import random
import threading
import time

from .engine import Hand, IllegalAction, Seat
from .players import DriverError, Human, make_player

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATCH_DIR = os.path.join(ROOT, "matches")
STATS_FILE = os.path.join(ROOT, "stats", "history.jsonl")


def load_history() -> list[dict]:
    if not os.path.exists(STATS_FILE):
        return []
    with open(STATS_FILE) as f:
        return [json.loads(line) for line in f if line.strip()]


class Match:
    def __init__(self, config: dict):
        self.config = config
        self.id = time.strftime("%Y%m%d-%H%M%S")
        self.players = [make_player(p) for p in config["players"]]
        self.seats = [Seat(p.name, config["stack"]) for p in self.players]
        self.rng = random.Random(config.get("seed"))
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.stop_flag = False
        self.next_evt = threading.Event()  # "Next hand" button skips the pause
        self.running = False
        self.recent: list[str] = []
        self.talk: list[str] = []
        self.human_seats = [i for i, p in enumerate(self.players) if isinstance(p, Human)]
        self.busted_at: dict[int, int] = {}
        self.hand_no = 0
        self.stats = [dict(hands=0, vpip=0, pfr=0, decisions=0, fallbacks=0, errors=0,
                           think=0.0, won=0, showdowns=0) for _ in self.players]
        os.makedirs(MATCH_DIR, exist_ok=True)
        self.log_path = os.path.join(MATCH_DIR, f"{self.id}.jsonl")
        open(self.log_path, "a").close()

    # ---- events --------------------------------------------------------
    def emit(self, etype: str, data: dict):
        ev = {"seq": len(self.events), "t": round(time.time(), 2), "type": etype, **data}
        if getattr(self, "hand", None) is not None and etype not in ("match_start", "match_end"):
            ev["table"] = self.snapshot()
            if "board" in data:  # street events carry the board as of that street
                ev["table"]["board"] = list(data["board"])
                ev["table"]["street"] = data["street"]
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()
        with open(self.log_path, "a") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev

    def flush(self):
        h = self.hand
        while h.pending:
            t, d = h.pending.pop(0)
            if d.get("runout"):
                time.sleep(1.2)  # deal all-in run-outs one street at a time
            self.emit(t, d)

    def snapshot(self) -> dict:
        h = self.hand
        return {
            "hand_no": self.hand_no, "street": h.street, "board": list(h.board),
            "pot": h.pot_total(), "button": h.button, "to_act": h.to_act,
            "current_bet": h.current_bet,
            "seats": [{"stack": s.stack, "bet": s.bet, "folded": s.folded,
                       "all_in": s.all_in, "in_hand": s.in_hand,
                       "contributed": s.contributed} for s in self.seats],
        }

    # ---- helpers -------------------------------------------------------
    def positions(self, h: Hand) -> dict[int, str]:
        act = h.active_idx()
        pos = {}
        if len(act) == 2:
            pos[h.button] = "Button/Small blind"
            pos[[i for i in act if i != h.button][0]] = "Big blind"
        else:
            pos[h.button] = "Button"
            pos[h.sb_i] = "Small blind"
            pos[h.bb_i] = "Big blind"
            for i in act:
                pos.setdefault(i, "Early")
        return pos

    def view_for(self, i: int, h: Hand, legal: dict) -> dict:
        pos = self.positions(h)
        return {
            "hand_no": self.hand_no, "max_hands": self.config["hands"],
            "sb": h.sb, "bb": h.bb, "street": h.street, "board": list(h.board),
            "pot": h.pot_total(), "current_bet": h.current_bet,
            "me": {"name": self.seats[i].name, "seat": i, "hole": list(self.seats[i].hole),
                   "position": pos.get(i, "-")},
            "players": [{"name": s.name, "seat": j, "stack": s.stack, "bet": s.bet,
                         "folded": s.folded, "all_in": s.all_in, "in_hand": s.in_hand,
                         "position": pos.get(j, "out")} for j, s in enumerate(self.seats)],
            "history": {k: [dict(a) for a in v] for k, v in h.history.items()},
            "legal": legal,
            "recent_hands": self.recent[-5:],
            "table_talk": self.talk[-6:],
        }

    # ---- main loop -----------------------------------------------------
    def run(self):
        self.running = True
        cfg = self.config
        self.hand = None
        self.emit("match_start", {"id": self.id, "config": cfg,
                                  "players": [p.describe() for p in self.players]})
        button = self.rng.randrange(len(self.seats))
        sb, bb = cfg["sb"], cfg["bb"]
        reason = "hands"
        try:
            for hand_no in range(1, cfg["hands"] + 1):
                if self.stop_flag:
                    reason = "stopped"
                    break
                alive = [i for i, s in enumerate(self.seats) if s.stack > 0]
                if len(alive) < 2:
                    reason = "winner"
                    break
                every = cfg.get("blind_up_every") or 0
                if every and hand_no > 1 and (hand_no - 1) % every == 0:
                    sb, bb = sb * 2, bb * 2
                if hand_no > 1:
                    button = (button + 1) % len(self.seats)
                while self.seats[button].stack == 0:
                    button = (button + 1) % len(self.seats)
                self.hand_no = hand_no
                self.play_hand(button, sb, bb)
            else:
                reason = "hands"
            if len([s for s in self.seats if s.stack > 0]) < 2:
                reason = "winner"
        except Exception as e:  # keep the UI informed instead of dying silently
            import traceback
            self.emit("error", {"message": repr(e), "trace": traceback.format_exc()[-1500:]})
            reason = "error"
        standings = sorted(
            [{"seat": i, "name": s.name, "stack": s.stack,
              "net": s.stack - cfg["stack"]} for i, s in enumerate(self.seats)],
            key=lambda r: -r["stack"])
        self.hand = None
        record = self.save_record(reason, standings)
        self.emit("match_end", {"reason": reason, "standings": standings, "stats": self.stats,
                                "record": record})
        self.running = False

    def play_hand(self, button: int, sb: int, bb: int):
        start_stacks = [s.stack for s in self.seats]
        self.hand = h = Hand(self.seats, button, sb, bb, self.rng, self.emit)
        h.start()
        pos = self.positions(h)
        for i in h.active_idx():
            self.stats[i]["hands"] += 1
        self.emit("hand_start", {
            "hand_no": self.hand_no, "button": button, "sb": sb, "bb": bb,
            "start_stacks": start_stacks, "positions": pos,
            "holes": {i: list(self.seats[i].hole) for i in h.active_idx()},
        })
        for a in h.history["preflop"]:
            self.emit("action", {"seat": a["seat"], "name": a["name"], "action": a["action"],
                                 "amount": a["amount"], "street": "preflop", "forced": True})
        self.flush()
        vpip_done, pfr_done = set(), set()
        while not h.finished:
            i = h.to_act
            legal = h.legal_actions()
            street = h.street
            self.emit("thinking", {"seat": i, "name": self.seats[i].name, "street": street,
                                   "legal": legal})
            decision = self.decide(i, h, legal)
            if street == "preflop" and decision["applied"]["action"] in ("call", "raise", "bet"):
                if i not in vpip_done:
                    vpip_done.add(i)
                    self.stats[i]["vpip"] += 1
                if decision["applied"]["action"] in ("raise", "bet") and i not in pfr_done:
                    pfr_done.add(i)
                    self.stats[i]["pfr"] += 1
            talk = (decision.get("talk") or "").strip()
            if talk:
                self.talk.append(f"{self.seats[i].name}: {talk[:200]}")
            self.emit("action", {"seat": i, "name": self.seats[i].name, "street": street,
                                 **decision})
            self.flush()
        res = h.results
        net = [s.stack - start_stacks[j] for j, s in enumerate(self.seats)]
        for j, s in enumerate(self.seats):
            if s.stack == 0 and start_stacks[j] > 0:
                self.busted_at[j] = self.hand_no
        winners = sorted({w for p in res["pots"] for w in p["winners"]})
        for w in winners:
            self.stats[w]["won"] += 1
        for sd in res["showdown"]:
            self.stats[sd["seat"]]["showdowns"] += 1
        names = ", ".join(self.seats[w].name for w in winners)
        total = sum(p["amount"] for p in res["pots"])
        if res.get("uncontested"):
            summary = f"Hand {self.hand_no}: {names} won {total} uncontested."
        else:
            shown = "; ".join(f"{self.seats[s['seat']].name} {''.join(s['hole'])} ({s['hand']})"
                              for s in res["showdown"])
            summary = f"Hand {self.hand_no}: showdown {shown}; {names} won {total}."
        self.recent.append(summary)
        last_hand = self.hand_no >= self.config["hands"] or \
            sum(s.stack > 0 for s in self.seats) < 2 or self.stop_flag
        showdown = bool(res["showdown"])
        pause = 0 if last_hand else float(
            self.config.get("showdown_pause", 12) if showdown else self.config.get("hand_pause", 3))
        self.next_evt.clear()
        self.emit("hand_end", {"hand_no": self.hand_no, "results": res, "net": net,
                               "winners": winners, "summary": summary,
                               "stats": self.stats, "pause": pause})
        if pause:
            self.next_evt.wait(pause)

    def decide(self, i: int, h: Hand, legal: dict) -> dict:
        player = self.players[i]
        if isinstance(player, Human):
            return self.decide_human(i, h, player)
        attempts = []
        retry_error = None
        for attempt in range(2):
            view = self.view_for(i, h, legal)
            if retry_error:
                view["retry_error"] = retry_error
            t0 = time.time()
            try:
                res = player.decide(view)
            except DriverError as e:
                attempts.append({"error": str(e), "latency": round(time.time() - t0, 2)})
                self.stats[i]["errors"] += 1
                retry_error = None
                continue
            self.stats[i]["decisions"] += 1
            self.stats[i]["think"] += res["latency"]
            parsed = res["parsed"]
            att = {"raw": (res["raw"] or "")[-3000:], "latency": res["latency"],
                   "prompt": res["prompt"], "parsed": parsed}
            attempts.append(att)
            if not parsed:
                retry_error = "could not find a JSON object with an 'action' field"
                att["error"] = retry_error
                continue
            try:
                entry = h.apply(str(parsed.get("action", "")), parsed.get("amount"))
                return {"applied": entry, "action": entry["action"], "amount": entry["amount"],
                        "to": entry["to"], "all_in": entry.get("all_in", False),
                        "reason": str(parsed.get("reason", ""))[:1200],
                        "talk": str(parsed.get("talk", "") or "")[:300],
                        "latency": res["latency"], "attempts": attempts, "fallback": False}
            except IllegalAction as e:
                retry_error = str(e)
                att["error"] = retry_error
        # fallback: check if possible, else fold
        self.stats[i]["fallbacks"] += 1
        act = "check" if "check" in legal["actions"] else "fold"
        entry = h.apply(act)
        return {"applied": entry, "action": entry["action"], "amount": 0, "to": entry["to"],
                "reason": f"(Referee auto-{act}: no valid move was received)",
                "talk": "", "latency": sum(a.get("latency", 0) for a in attempts),
                "attempts": attempts, "fallback": True}

    def decide_human(self, i: int, h: Hand, player: Human) -> dict:
        t0 = time.time()
        while True:
            move = player.wait()
            try:
                entry = h.apply(str(move.get("action", "")), move.get("amount"))
            except IllegalAction as e:
                self.emit("human_error", {"seat": i, "message": str(e)})
                continue
            lat = round(time.time() - t0, 2)
            self.stats[i]["decisions"] += 1
            self.stats[i]["think"] += lat
            return {"applied": entry, "action": entry["action"], "amount": entry["amount"],
                    "to": entry["to"], "all_in": entry.get("all_in", False), "reason": "",
                    "talk": str(move.get("talk") or "")[:300], "latency": lat,
                    "attempts": [], "fallback": False, "human": True}

    # ---- hidden information ---------------------------------------------
    def redact(self, ev: dict) -> dict:
        """What a human player may see while the match is running."""
        if not self.human_seats or not self.running:
            return ev
        mine = set(self.human_seats)
        if ev["type"] == "hand_start":
            ev = dict(ev)
            ev["holes"] = {k: v for k, v in ev["holes"].items() if int(k) in mine}
        elif ev["type"] == "action" and ev.get("seat") not in mine:
            ev = {k: v for k, v in ev.items() if k not in ("reason", "attempts")}
            ev["hidden"] = True
        elif ev["type"] == "match_start":
            ev = dict(ev, hidden_mode=True)
        return ev

    # ---- statistics -----------------------------------------------------
    def save_record(self, reason: str, standings: list[dict]) -> dict:
        rank = {r["seat"]: k + 1 for k, r in enumerate(standings)}
        players = []
        for i, (p, s) in enumerate(zip(self.players, self.seats)):
            st = self.stats[i]
            players.append({
                "seat": i, "name": p.name, "kind": p.kind, "model": p.model, "effort": p.effort,
                "rank": rank[i], "final_stack": s.stack, "net": s.stack - self.config["stack"],
                "busted_at": self.busted_at.get(i), "hands": st["hands"], "won": st["won"],
                "vpip": st["vpip"], "pfr": st["pfr"], "showdowns": st["showdowns"],
                "decisions": st["decisions"],
                "avg_think": round(st["think"] / st["decisions"], 2) if st["decisions"] else None,
                "errors": st["errors"], "fallbacks": st["fallbacks"],
            })
        record = {"id": self.id, "ended": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason,
                  "hands_played": self.hand_no, "hands_planned": self.config["hands"],
                  "stack": self.config["stack"], "sb": self.config["sb"], "bb": self.config["bb"],
                  "winner": standings[0]["name"], "players": players}
        os.makedirs(os.path.dirname(STATS_FILE), exist_ok=True)
        with open(STATS_FILE, "a") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record
