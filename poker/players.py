"""Player drivers: each turns a game view into a decision.

CLI drivers call the official CLIs headlessly, so they run on the user's
subscriptions (Claude Code, Codex). Gemini uses an API key because the Gemini
CLI no longer accepts personal Google accounts.
"""
from __future__ import annotations

import json
import os
import queue
import random
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

from .engine import RANK_VAL, best_hand

SYSTEM_PROMPT = """You are a player in a No-Limit Texas Hold'em tournament against two other AI models.
Play to win chips: think about hand strength, position, pot odds, stack sizes and opponents' tendencies.
You only make decisions; the referee handles chips and rules.

Respond with ONE JSON object and nothing else:
{"action": "fold" | "check" | "call" | "raise", "amount": <integer, only for raise: the TOTAL you bet this street (raise-to)>, "reason": "<your reasoning, 1-3 short sentences>", "talk": "<optional short table talk to opponents, or empty>"}

Rules: "raise" also means bet when nobody has bet. To go all-in, raise to max_raise_to.
Only use actions listed in legal_actions. Do not use tools; answer directly."""

CARD_WORDS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


def fmt_cards(cards):
    return " ".join(c[0].replace("T", "10") + CARD_WORDS[c[1]] for c in cards) or "(none)"


def build_prompt(view: dict) -> str:
    me = view["me"]
    lines = [
        f"Hand #{view['hand_no']} of {view['max_hands']}. Blinds {view['sb']}/{view['bb']}.",
        f"You are {me['name']} in seat {me['seat']} ({me['position']}).",
        f"Your hole cards: {fmt_cards(me['hole'])}",
        f"Board ({view['street']}): {fmt_cards(view['board'])}",
        f"Pot (all chips in the middle incl. current bets): {view['pot']}",
        "",
        "Players:",
    ]
    for p in view["players"]:
        status = "FOLDED" if p["folded"] else ("ALL-IN" if p["all_in"] else "active")
        if not p["in_hand"]:
            status = "busted/out"
        tag = " (you)" if p["seat"] == me["seat"] else ""
        lines.append(f"- {p['name']}{tag}: seat {p['seat']}, {p['position']}, stack {p['stack']}, "
                     f"bet this street {p['bet']}, {status}")
    lines.append("")
    lines.append("Action so far this hand:")
    any_action = False
    for street, acts in view["history"].items():
        if not acts:
            continue
        any_action = True
        desc = ", ".join(
            f"{a['name']} {a['action']}" + (f" {a['to'] if a['action'] in ('raise', 'bet') else a['amount']}"
                                             if a['action'] not in ('fold', 'check') else "")
            for a in acts)
        lines.append(f"  {street}: {desc}")
    if not any_action:
        lines.append("  (none)")
    legal = view["legal"]
    lines += ["", f"To call: {legal['to_call']}", f"legal_actions: {legal['actions']}"]
    if "raise" in legal["actions"]:
        lines.append(f"raise amount (raise-to total) must be between {legal['min_raise_to']} "
                     f"and {legal['max_raise_to']}")
    if view.get("recent_hands"):
        lines += ["", "Recent hands:"] + [f"  {r}" for r in view["recent_hands"]]
    if view.get("table_talk"):
        lines += ["", "Recent table talk:"] + [f"  {t}" for t in view["table_talk"]]
    if view.get("retry_error"):
        lines += ["", f"YOUR PREVIOUS ANSWER WAS INVALID: {view['retry_error']}. Answer again with valid JSON."]
    lines += ["", "Your decision (JSON only):"]
    return "\n".join(lines)


def extract_json(text: str) -> dict | None:
    if not text:
        return None
    dec = json.JSONDecoder()
    found = None
    i = text.find("{")
    while i != -1:
        try:
            obj, end = dec.raw_decode(text, i)
            if isinstance(obj, dict) and "action" in obj:
                found = obj
            i = text.find("{", end)
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
    return found


class DriverError(Exception):
    pass


class Player:
    kind = "base"
    label = "Base"

    def __init__(self, name: str, model: str | None = None, effort: str | None = None,
                 timeout: int = 150):
        self.name = name
        self.model = model or None
        self.effort = effort or None
        self.timeout = timeout

    def ask(self, prompt: str) -> str:
        raise NotImplementedError

    def decide(self, view: dict) -> dict:
        prompt = build_prompt(view)
        t0 = time.time()
        raw = self.ask(prompt)
        return {"raw": raw, "prompt": prompt, "latency": round(time.time() - t0, 2),
                "parsed": extract_json(raw)}

    def describe(self) -> dict:
        return {"name": self.name, "kind": self.kind, "label": self.label,
                "model": self.model, "effort": self.effort}


def _run(cmd: list[str], timeout: int, workdir: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_SESSION")}
    try:
        return subprocess.run(cmd, cwd=workdir, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise DriverError(f"timeout after {timeout}s")
    except FileNotFoundError:
        raise DriverError(f"command not found: {cmd[0]}")


class ClaudeCLI(Player):
    kind, label = "claude-cli", "Claude (Claude Code CLI)"

    def ask(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="poker-claude-") as wd:
            cmd = ["claude", "-p", prompt, "--tools", "", "--strict-mcp-config",
                   "--no-session-persistence", "--output-format", "json",
                   "--system-prompt", SYSTEM_PROMPT]
            if self.model:
                cmd += ["--model", self.model]
            if self.effort:
                cmd += ["--effort", self.effort]
            p = _run(cmd, self.timeout, wd)
        out = p.stdout.strip()
        try:
            data = json.loads(out)
            if data.get("is_error"):
                raise DriverError(str(data.get("result") or data)[:400])
            return data.get("result", "")
        except json.JSONDecodeError:
            if p.returncode != 0:
                raise DriverError((p.stderr or out)[-400:])
            return out


class CodexCLI(Player):
    kind, label = "codex-cli", "Codex (OpenAI Codex CLI)"

    def ask(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="poker-codex-") as wd:
            last = os.path.join(wd, "last.txt")
            cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral",
                   "--sandbox", "read-only", "-o", last,
                   "-c", f'model_reasoning_effort="{self.effort or "medium"}"']
            if self.model:
                cmd += ["-m", self.model]
            cmd.append(SYSTEM_PROMPT + "\n\n---\n\n" + prompt)
            p = _run(cmd, self.timeout, wd)
            text = open(last).read() if os.path.exists(last) else ""
        if not text.strip():
            raise DriverError((p.stderr or p.stdout)[-400:] or f"exit {p.returncode}")
        return text


class GeminiCLI(Player):
    kind, label = "gemini-cli", "Gemini (Gemini CLI)"

    def ask(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="poker-gemini-") as wd:
            cmd = ["gemini", "-p", SYSTEM_PROMPT + "\n\n---\n\n" + prompt, "-o", "json",
                   "--approval-mode", "plan", "--skip-trust"]
            if self.model:
                cmd += ["-m", self.model]
            p = _run(cmd, self.timeout, wd)
        out = p.stdout.strip()
        try:
            return json.loads(out).get("response", "")
        except json.JSONDecodeError:
            raise DriverError((p.stderr or out)[-400:] or f"exit {p.returncode}")


class GeminiAPI(Player):
    kind, label = "gemini-api", "Gemini (API key)"

    def ask(self, prompt: str) -> str:
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise DriverError("GEMINI_API_KEY is not set")
        model = self.model or "gemini-flash-latest"
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            raise DriverError(f"HTTP {e.code}: {e.read().decode()[:300]}")
        except urllib.error.URLError as e:
            raise DriverError(str(e))
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise DriverError(json.dumps(data)[:300])


class HouseBot(Player):
    """Simple rule-based bot: for testing, or to fill an empty seat."""
    kind, label = "house-bot", "House bot (rules)"

    def __init__(self, *a, delay: float = 0.4, **kw):
        super().__init__(*a, **kw)
        self.delay = delay
        self.rng = random.Random()

    def ask(self, prompt: str) -> str:  # unused
        return ""

    def decide(self, view: dict) -> dict:
        time.sleep(self.delay)
        me, legal = view["me"], view["legal"]
        hole, board = me["hole"], view["board"]
        if not board:
            v = sorted((RANK_VAL[c[0]] for c in hole), reverse=True)
            s = v[0] + v[1] + (12 if v[0] == v[1] else 0) + (2 if hole[0][1] == hole[1][1] else 0)
            strength = min(1.0, max(0.0, (s - 12) / 26))
        else:
            cat = best_hand(hole + board)[0][0]
            strength = [0.15, 0.45, 0.65, 0.78, 0.85, 0.88, 0.95, 0.99, 1.0][cat]
        strength += self.rng.uniform(-0.12, 0.12)
        to_call, pot = legal["to_call"], view["pot"]
        odds = to_call / (pot + to_call) if to_call else 0
        if "raise" in legal["actions"] and strength > 0.72:
            amt = max(legal["min_raise_to"], min(legal["max_raise_to"],
                                                 int(view["current_bet"] + pot * 0.75)))
            d = {"action": "raise", "amount": amt, "reason": "Strong hand, raising for value."}
        elif to_call == 0:
            d = {"action": "check", "reason": "Nothing to call, checking."}
        elif strength > odds + 0.15:
            d = {"action": "call", "reason": f"Pot odds ({odds:.0%}) are good enough, calling."}
        else:
            d = {"action": "fold", "reason": "Too weak for the price, folding."}
        d["talk"] = ""
        return {"raw": json.dumps(d, ensure_ascii=False), "prompt": build_prompt(view),
                "latency": self.delay, "parsed": d}


class Human(Player):
    """The user, playing from the browser. Decisions arrive through `submit()`."""
    kind, label = "human", "You (human)"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.inbox: queue.Queue = queue.Queue()

    def submit(self, action: str, amount=None, talk: str = ""):
        self.inbox.put({"action": action, "amount": amount, "talk": talk})

    def wait(self) -> dict:
        while True:
            try:
                return self.inbox.get(timeout=1)
            except queue.Empty:
                continue


DRIVERS = {c.kind: c for c in (Human, ClaudeCLI, CodexCLI, GeminiAPI, GeminiCLI, HouseBot)}


def driver_status() -> list[dict]:
    out = []
    for kind, cls in DRIVERS.items():
        ok, note = True, ""
        if kind == "claude-cli":
            ok = bool(shutil.which("claude"))
            note = "uses your Claude subscription" if ok else "claude command not found"
        elif kind == "codex-cli":
            ok = bool(shutil.which("codex"))
            note = "uses your ChatGPT subscription" if ok else "codex command not found"
        elif kind == "gemini-cli":
            ok = bool(shutil.which("gemini"))
            note = ("the CLI currently rejects personal Google accounts" if ok
                    else "gemini command not found")
        elif kind == "gemini-api":
            ok = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
            note = "GEMINI_API_KEY is set" if ok else "needs GEMINI_API_KEY (aistudio.google.com)"
        elif kind == "house-bot":
            note = "simple rule-based bot, offline"
        elif kind == "human":
            note = "you play from the browser (one seat max)"
        out.append({"kind": kind, "label": cls.label, "available": ok, "note": note})
    return out


def make_player(cfg: dict) -> Player:
    cls = DRIVERS[cfg["kind"]]
    return cls(cfg["name"], model=cfg.get("model"), effort=cfg.get("effort"))
