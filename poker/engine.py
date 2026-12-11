"""No-Limit Texas Hold'em engine (N players, side pots, run-outs).

The engine is the referee: players only return decisions; the engine validates
them, moves chips and decides winners.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter
from dataclasses import dataclass, field

RANKS = "23456789TJQKA"
SUITS = "shdc"
RANK_VAL = {r: i + 2 for i, r in enumerate(RANKS)}
CATEGORY_NAMES = [
    "High card", "One pair", "Two pair", "Three of a kind", "Straight",
    "Flush", "Full house", "Four of a kind", "Straight flush",
]


def new_deck(rng: random.Random) -> list[str]:
    deck = [r + s for r in RANKS for s in SUITS]
    rng.shuffle(deck)
    return deck


def _rank5(cards: tuple[str, ...]) -> tuple:
    vals = sorted((RANK_VAL[c[0]] for c in cards), reverse=True)
    suits = [c[1] for c in cards]
    flush = len(set(suits)) == 1
    uniq = sorted(set(vals), reverse=True)
    straight_high = 0
    if len(uniq) == 5:
        if uniq[0] - uniq[4] == 4:
            straight_high = uniq[0]
        elif uniq == [14, 5, 4, 3, 2]:
            straight_high = 5
    counts = Counter(vals)
    groups = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    ordered = [v for v, _ in groups]
    shape = [n for _, n in groups]
    if straight_high and flush:
        return (8, straight_high)
    if shape == [4, 1]:
        return (7, *ordered)
    if shape == [3, 2]:
        return (6, *ordered)
    if flush:
        return (5, *vals)
    if straight_high:
        return (4, straight_high)
    if shape == [3, 1, 1]:
        return (3, *ordered)
    if shape == [2, 2, 1]:
        return (2, *ordered)
    if shape == [2, 1, 1, 1]:
        return (1, *ordered)
    return (0, *vals)


def best_hand(cards: list[str]) -> tuple[tuple, list[str]]:
    """Best 5-card hand out of 5-7 cards: (score, the five cards)."""
    best = None
    for combo in itertools.combinations(cards, 5):
        score = _rank5(combo)
        if best is None or score > best[0]:
            best = (score, list(combo))
    return best


def hand_name(score: tuple) -> str:
    return CATEGORY_NAMES[score[0]]


@dataclass
class Seat:
    name: str
    stack: int
    hole: list[str] = field(default_factory=list)
    folded: bool = False
    all_in: bool = False
    bet: int = 0            # chips put in on this street
    contributed: int = 0    # chips put in during this hand
    acted: bool = False
    in_hand: bool = False


class IllegalAction(Exception):
    pass


class Hand:
    """One hand of hold'em. Drive it with `legal_actions()` and `apply()`."""

    STREETS = ["preflop", "flop", "turn", "river"]

    def __init__(self, seats: list[Seat], button: int, sb: int, bb: int,
                 rng: random.Random, emit):
        self.seats = seats
        self.button = button
        self.sb, self.bb = sb, bb
        self.rng = rng
        self.pending: list[tuple[str, dict]] = []  # street events, flushed by the match
        self.emit = lambda t, d: self.pending.append((t, d))
        self.board: list[str] = []
        self.street = "preflop"
        self.current_bet = 0
        self.min_raise = bb
        self.history: dict[str, list[dict]] = {s: [] for s in self.STREETS}
        self.to_act: int | None = None
        self.restricted: set[int] = set()  # may only call/fold (incomplete raise)
        self.finished = False

        for s in seats:
            s.hole, s.folded, s.all_in = [], False, False
            s.bet = s.contributed = 0
            s.acted = False
            s.in_hand = s.stack > 0
        self.deck = new_deck(rng)

    # ---- helpers -------------------------------------------------------
    def active_idx(self) -> list[int]:
        return [i for i, s in enumerate(self.seats) if s.in_hand]

    def next_idx(self, i: int, pred) -> int | None:
        n = len(self.seats)
        for k in range(1, n + 1):
            j = (i + k) % n
            if pred(self.seats[j]):
                return j
        return None

    def live(self) -> list[int]:
        return [i for i, s in enumerate(self.seats) if s.in_hand and not s.folded]

    def can_act(self, s: Seat) -> bool:
        return s.in_hand and not s.folded and not s.all_in

    def pot_total(self) -> int:
        return sum(s.contributed for s in self.seats)

    def _put(self, i: int, amount: int):
        s = self.seats[i]
        amount = min(amount, s.stack)
        s.stack -= amount
        s.bet += amount
        s.contributed += amount
        if s.stack == 0:
            s.all_in = True
        return amount

    # ---- flow ----------------------------------------------------------
    def start(self):
        active = self.active_idx()
        heads_up = len(active) == 2
        if heads_up:
            sb_i = self.button
            bb_i = self.next_idx(sb_i, lambda s: s.in_hand)
        else:
            sb_i = self.next_idx(self.button, lambda s: s.in_hand)
            bb_i = self.next_idx(sb_i, lambda s: s.in_hand)
        self.sb_i, self.bb_i = sb_i, bb_i
        for _ in range(2):
            for i in self._order_from(self.next_idx(self.button, lambda s: s.in_hand)):
                self.seats[i].hole.append(self.deck.pop())
        a = self._put(sb_i, self.sb)
        self._log(sb_i, "small_blind", a)
        a = self._put(bb_i, self.bb)
        self._log(bb_i, "big_blind", a)
        self.current_bet = max(self.seats[sb_i].bet, self.seats[bb_i].bet)
        self.min_raise = self.bb
        self.to_act = self.next_idx(bb_i, self.can_act)
        self._advance_if_needed()

    def _order_from(self, start: int) -> list[int]:
        n = len(self.seats)
        return [(start + k) % n for k in range(n) if self.seats[(start + k) % n].in_hand]

    def _log(self, i, action, amount=0, **extra):
        entry = {"seat": i, "name": self.seats[i].name, "action": action,
                 "amount": amount, "to": self.seats[i].bet, **extra}
        self.history[self.street].append(entry)
        return entry

    def legal_actions(self) -> dict:
        i = self.to_act
        s = self.seats[i]
        to_call = min(self.current_bet - s.bet, s.stack)
        acts = {"to_call": to_call, "actions": []}
        if to_call > 0:
            acts["actions"] += ["fold", "call"]
        else:
            acts["actions"].append("check")
        max_to = s.bet + s.stack
        min_to = self.current_bet + self.min_raise
        others_can_act = any(self.can_act(self.seats[j]) for j in self.live() if j != i)
        if (i not in self.restricted and max_to > self.current_bet and others_can_act):
            acts["actions"].append("raise")
            acts["min_raise_to"] = min(min_to, max_to)
            acts["max_raise_to"] = max_to
        return acts

    def apply(self, action: str, amount: int | None = None) -> dict:
        """Apply an action for the player to act. Raises IllegalAction."""
        i = self.to_act
        s = self.seats[i]
        legal = self.legal_actions()
        action = (action or "").lower().strip()
        if action in ("bet", "all_in", "allin", "all-in", "shove"):
            if action != "bet":
                amount = legal.get("max_raise_to", s.bet + s.stack)
                if "raise" not in legal["actions"]:
                    action = "call" if legal["to_call"] > 0 else "check"
                else:
                    action = "raise"
            else:
                action = "raise"
        if action == "check" and legal["to_call"] > 0:
            raise IllegalAction(f"cannot check, {legal['to_call']} to call")
        if action == "call" and legal["to_call"] == 0:
            action = "check"
        if action not in legal["actions"]:
            raise IllegalAction(f"'{action}' not legal; legal: {legal['actions']}")

        if action == "fold":
            s.folded = True
            entry = self._log(i, "fold")
        elif action == "check":
            entry = self._log(i, "check")
        elif action == "call":
            put = self._put(i, legal["to_call"])
            entry = self._log(i, "call", put, all_in=s.all_in)
        else:  # raise
            try:
                amount = int(amount)
            except (TypeError, ValueError):
                raise IllegalAction("raise needs an integer 'amount' (raise-to total)")
            lo, hi = legal["min_raise_to"], legal["max_raise_to"]
            if amount > hi:
                amount = hi
            if amount < lo:
                raise IllegalAction(f"raise-to must be between {lo} and {hi}")
            raise_size = amount - self.current_bet
            full = raise_size >= self.min_raise
            self._put(i, amount - s.bet)
            kind = "bet" if self.current_bet == 0 else "raise"
            if full:
                self.min_raise = raise_size
                self.restricted = set()
                for j in self.live():
                    if j != i:
                        self.seats[j].acted = False
            else:  # incomplete all-in raise: doesn't reopen betting for those who acted
                for j in self.live():
                    if j != i and self.seats[j].acted:
                        self.restricted.add(j)
                        self.seats[j].acted = False
            self.current_bet = amount
            entry = self._log(i, kind, amount, all_in=s.all_in)
        s.acted = True
        self.restricted.discard(i)
        self.to_act = self.next_idx(i, self.can_act)
        self._advance_if_needed()
        return entry

    def _round_done(self) -> bool:
        for j in self.live():
            s = self.seats[j]
            if s.all_in:
                continue
            if not s.acted or s.bet != self.current_bet:
                return False
        return True

    def _advance_if_needed(self):
        while not self.finished:
            if len(self.live()) == 1:
                self._finish()
                return
            actors = [j for j in self.live() if not self.seats[j].all_in]
            if self._round_done() or (len(actors) <= 1 and all(
                    self.seats[j].bet >= self.current_bet for j in actors)):
                if self.street == "river":
                    self._finish()
                    return
                self._next_street()
                continue
            # find next actor that still needs to act
            j = self.to_act
            while j is not None and (not self.can_act(self.seats[j]) or (
                    self.seats[j].acted and self.seats[j].bet == self.current_bet)):
                j = self.next_idx(j, self.can_act)
            self.to_act = j
            return

    def _next_street(self):
        # return uncalled portion is handled at showdown via side pots
        for s in self.seats:
            s.bet = 0
            s.acted = False
        self.restricted = set()
        self.current_bet = 0
        self.min_raise = self.bb
        idx = self.STREETS.index(self.street) + 1
        self.street = self.STREETS[idx]
        self.deck.pop()  # burn
        n = 3 if self.street == "flop" else 1
        for _ in range(n):
            self.board.append(self.deck.pop())
        self.emit("street", {"street": self.street, "board": list(self.board),
                             "pot": self.pot_total()})
        self.to_act = self.next_idx(self.button, self.can_act)

    def _finish(self):
        self.finished = True
        self.to_act = None
        live = self.live()
        results = {"pots": [], "showdown": [], "board": list(self.board)}
        if len(live) == 1:
            w = live[0]
            total = self.pot_total()
            self.seats[w].stack += total
            results["pots"].append({"amount": total, "winners": [w], "eligible": [w]})
            results["uncontested"] = True
            return self._close(results)

        # run out the board if needed (all-in)
        while len(self.board) < 5:
            self.deck.pop()
            n = 3 if not self.board else 1
            for _ in range(n):
                self.board.append(self.deck.pop())
            self.street = self.STREETS[min(3, len(self.board) - 2)]
            self.emit("street", {"street": self.street, "board": list(self.board),
                                 "pot": self.pot_total(), "runout": True})
        results["board"] = list(self.board)

        scores = {}
        for j in live:
            score, five = best_hand(self.seats[j].hole + self.board)
            scores[j] = score
            results["showdown"].append({"seat": j, "hole": self.seats[j].hole,
                                        "best": five, "hand": hand_name(score)})
        # side pots
        contribs = {i: s.contributed for i, s in enumerate(self.seats) if s.contributed > 0}
        levels = sorted(set(contribs.values()))
        prev = 0
        for lvl in levels:
            layer = [i for i, c in contribs.items() if c >= lvl]
            amount = (lvl - prev) * len(layer)
            prev = lvl
            eligible = [i for i in layer if i in scores]
            if amount == 0:
                continue
            if not eligible:  # everyone eligible folded -> give to best live hand
                eligible = list(scores)
            top = max(scores[i] for i in eligible)
            winners = [i for i in eligible if scores[i] == top]
            share, rem = divmod(amount, len(winners))
            for w in winners:
                self.seats[w].stack += share
            for w in self._order_from(self.next_idx(self.button, lambda s: True)):
                if rem == 0:
                    break
                if w in winners:
                    self.seats[w].stack += 1
                    rem -= 1
            # merge with previous pot if same winners/eligible
            if results["pots"] and results["pots"][-1]["eligible"] == sorted(eligible) \
                    and results["pots"][-1]["winners"] == winners:
                results["pots"][-1]["amount"] += amount
            else:
                results["pots"].append({"amount": amount, "winners": winners,
                                        "eligible": sorted(eligible),
                                        "hand": hand_name(top)})
        return self._close(results)

    def _close(self, results):
        self.results = results
        return results
