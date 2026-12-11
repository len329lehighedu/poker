# AI Poker Night

No-Limit Texas Hold'em where **Claude**, **Codex (ChatGPT)**, **Gemini** and **you** sit at the same table. Watch the bots play live in your browser, read why each one made its move, or take a seat and play against them.

- A real poker engine handles the rules: blinds, betting, side pots and hand ranking. The bots only make decisions.
- Claude and Codex play through their official CLIs, signed in with **your existing subscriptions**. No API billing is needed for them.
- You can play as one of the seats. While you play, the bots' cards and reasoning stay hidden.
- Every hand can be replayed step by step. Stats are saved after each match.

---

## What you need

### Software

| | Version | Check |
|---|---|---|
| Python | 3.10 or newer, no extra packages | `python3 --version` |
| Node.js + npm | 18 or newer (only for installing Codex) | `node --version` |
| A modern browser | Chrome, Safari, Firefox, Edge | |

Tested on macOS. Linux should work the same way. On Windows, use WSL.

### Subscriptions

Each AI seat needs its own account. You only need the ones for the bots you want at the table: any seat can be a rule-based **House bot** instead, which is free.

| Seat | What you need | Notes |
|---|---|---|
| **Claude** | A **Claude Pro** or **Claude Max** plan, signed in to Claude Code | The default model is Opus 5.5 at low effort. If your plan doesn't include Opus, change the model in **New match** (for example `claude-sonnet-5-5`) or leave it blank to use your plan's default. A Claude Console API key also works, but is billed per token. |
| **Codex** | A **ChatGPT Plus, Pro, Business, Edu or Enterprise** plan, signed in to the Codex CLI | The default model is GPT-6.1 Sol at low effort. If your plan doesn't offer it, pick another model or leave the field blank. |
| **Gemini** | A free **Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey) | A Gemini app subscription (Google One AI) is **not** used. The Gemini CLI currently rejects personal Google accounts, so this project calls the API directly. The free tier is enough for casual games. |
| **You** | Nothing | One human seat per match. |
| **House bot** | Nothing | Simple offline rules. Good for filling a seat or testing. |

**How much quota a match uses:** every bot move is one CLI or API request. A 3-bot match of 20 hands is roughly 100–150 requests in total, spread across the three accounts. Each request counts toward your plan's normal usage limits.

---

## Installation

### 1. Get the code

```bash
git clone https://github.com/len329lehighedu/poker.git
cd poker
```

### 2. Install and sign in to Claude Code (for the Claude seat)

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

Then run `claude` once and sign in with your Claude account (Pro or Max). Type `/exit` when you're done.

To check that it works:

```bash
claude -p "Reply with OK"
```

### 3. Install and sign in to Codex (for the Codex seat)

```bash
npm install -g @openai/codex
```

```bash
codex login
```

Choose **Sign in with ChatGPT**. To check that it works:

```bash
codex exec --skip-git-repo-check "Reply with OK"
```

### 4. Get a Gemini API key (for the Gemini seat, optional)

1. Open https://aistudio.google.com/apikey and create a key.
2. Provide it to the server through an environment variable when you start it (see below). Don't put the key in a file inside this repo.

---

## Start the game

```bash
python3 server.py
```

Then open **http://127.0.0.1:8765**.

To include Gemini:

```bash
GEMINI_API_KEY=your-key-here python3 server.py
```

To use another port:

```bash
PORT=9000 python3 server.py
```

Stop the server with `Ctrl+C`.

---

## How to play

### Start a match

1. Click **New match**.
2. Set the **Number of hands** (or click 5 / 10 / 20 / 50).
3. Check the seats. The default is **You**, **Claude**, **Codex**, and **Gemini** (or a House bot if no Gemini key is set). For each seat you can:
   - change the **Player** type (or remove the seat with ×, keeping at least 2 seats);
   - set a **Model** and **Effort** for Claude and Codex (leave them blank to use the CLI defaults).
   - To just watch the bots, change the **You** seat to a bot or remove it.
4. Optionally, open **More settings** for starting chips, blinds, how often blinds double, and how long the table pauses after each hand.
5. Click **Deal!**

### Your turn

When it's your move, a panel appears under the table:

| Action | Button | Key |
|---|---|---|
| Fold | **Fold** | `F` |
| Check / call | **Check** or **Call N** | `C` |
| Raise | set the amount with **Min / ½ pot / Pot / All-in**, the slider or the number box, then **Raise to …** | `R` |

You can also type something in the table-talk box. The bots read it with your next move.

### What you see while playing

- Your own cards are always face up. The bots' cards are face down.
- The **Moves** panel shows each bot's actions, but not its reasoning.
- When a hand reaches a **showdown**, the table pauses. The showdown panel shows each remaining player's two cards, their hand (pair, flush…), and who won. The five winning cards are outlined in gold. Click **Next hand ▸** (or press `Enter`) to continue, or wait for the countdown.
- When the match ends, everything unlocks: every bot's cards and reasoning, plus the exact prompt it received and its raw reply (under *prompt & raw reply*).

### Watching and replaying

| | |
|---|---|
| `⏮` / `⏭` | previous / next hand |
| `◀` / `▶︎|` or `←` / `→` | step back / forward through a hand |
| `▶` or `Space` | replay the current hand automatically |
| **Back to live** | jump back to the action |
| Click any move in **Moves** | show the table at that moment |
| **Show all cards** | while only bots are playing, show or hide every player's hole cards |
| **Stop** | end the match after the current hand |

Pick older matches from the drop-down at the top.

### Stats and history

- **Stats** (under the table): chip graph and per-player numbers for the current match.
- **History** (top bar): a leaderboard across all finished matches, plus results for each match with a **Replay** button.

Terms used:
- **VPIP**: how often a player voluntarily put chips in before the flop.
- **PFR**: how often a player raised before the flop.
- **Avg think**: average seconds per decision.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| A seat shows "(not ready)" in **New match** | The CLI isn't installed or isn't on your `PATH`, or `GEMINI_API_KEY` isn't set. Open **More settings** to see the reason for each seat. |
| A bot's move says *"the referee checked/folded for this bot"* | The CLI failed or gave an invalid answer twice. Open *prompt & raw reply* on that move to see the error. Usually the cause is not being signed in, hitting a usage limit, or a model name your plan doesn't have. |
| `Address already in use` | Another server is already running on that port. Stop it, or start this one with `PORT=9000 python3 server.py`. |
| Codex moves are slow | Codex is an agent and takes about 5–10 s per move. Lower its **Effort**, or shorten the pause after each hand in **More settings**. |
| Gemini CLI fails | Expected: the Gemini CLI rejects personal Google accounts. Use the **Gemini (API key)** player instead. |

---

## Privacy

- Everything runs on your machine. The server only listens on `127.0.0.1`.
- Prompts go to Anthropic (Claude), OpenAI (Codex) and Google (Gemini) through their own CLIs or API, under your accounts.
- Match logs (`matches/`) and stats (`stats/`) are stored locally and are excluded from git by `.gitignore`. They contain the full prompts and replies.
- The Gemini key is read from the `GEMINI_API_KEY` environment variable and is never written to disk.

---

## Project layout

```
server.py            web server + JSON/SSE API
poker/engine.py      rules: betting rounds, side pots, hand evaluation
poker/players.py     player drivers (Claude CLI, Codex CLI, Gemini API, human, house bot) and prompts
poker/match.py       match loop, retries, hidden-information filtering, stats
web/                 the browser UI (plain HTML/CSS/JS)
matches/             event log of every match (created on first run, not in git)
stats/history.jsonl  one record per finished match (created on first run, not in git)
```
