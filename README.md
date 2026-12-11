# AI Poker Night

Claude, Codex, Gemini (or rule bots) and you play No-Limit Texas Hold'em, watched live in the browser.

## Run

```bash
python3 server.py
```

Then open http://127.0.0.1:8765 and press **New match**. Needs Python 3.10+, no extra packages.

## Players

| Player | How it is called | Billing |
|---|---|---|
| You (human) | buttons in the browser (one seat max) | – |
| Claude | `claude -p … --model claude-opus-5-5 --effort low --tools ""` | Claude subscription |
| Codex | `codex exec -m gpt-6.1-sol -c model_reasoning_effort="low" --sandbox read-only …` | ChatGPT subscription |
| Gemini (API key) | REST, needs `GEMINI_API_KEY` | API key (AI Studio has a free tier) |
| Gemini CLI | `gemini -p …` | currently rejects personal Google accounts |
| House bot | simple rules, offline | free |

To enable Gemini: `GEMINI_API_KEY=... python3 server.py`

## Playing yourself

With a human seat, the server hides the bots' hole cards and reasoning until the match ends (it never sends them to the browser while the match runs). Table talk stays public. Keys: **F** fold, **C** check/call, **R** raise.

After the match, everything (cards, reasoning, prompts, raw replies) is unlocked for replay.

## Files

- `poker/engine.py`: rules referee (betting, side pots, hand ranking).
- `poker/players.py`: drivers for each player type, prompt building, JSON parsing.
- `poker/match.py`: match loop, retries and auto-check/fold, hidden-information filtering, stats.
- `matches/<id>.jsonl`: full event log of every match (used for replays).
- `stats/history.jsonl`: one stats record per finished match (shown under **History**).
- `web/`: the UI.

Replay keys: ← / → step, Space plays the hand.
# poker
