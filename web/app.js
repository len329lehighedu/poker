"use strict";
// ---- state -------------------------------------------------------------
const S = {
  events: [],        // all events of the loaded match
  hands: [],         // [{no, start, end}] indexes into events
  cursor: -1,        // event index being shown
  follow: true,      // stick to latest event
  matchId: null,
  live: false,       // the loaded match is the server's running one
  es: null,
  playTimer: null,
  drivers: [],
  sent: false,       // human move sent, waiting for the server
};
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SUIT = { s: "♠", h: "♥", d: "♦", c: "♣" };
const STREET = { preflop: "Preflop", flop: "Flop", turn: "Turn", river: "River" };
const ACT = { fold: "Fold", check: "Check", call: "Call", raise: "Raise", bet: "Bet", small_blind: "SB", big_blind: "BB" };
const KIND_COLOR = { human: "var(--you)", "claude-cli": "var(--claude)", "codex-cli": "var(--codex)", "gemini-api": "var(--gemini)", "gemini-cli": "var(--gemini)", "house-bot": "var(--house)" };
const KIND_HEX = { human: "#e8c45a", "claude-cli": "#d97757", "codex-cli": "#10a37f", "gemini-api": "#4f8ef7", "gemini-cli": "#4f8ef7", "house-bot": "#9aa3ad" };
const MODEL_NAME = { "claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5", "claude-fable-5-2": "Fable 5.2", "gpt-6.1-sol": "GPT-6.1 Sol", "gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6.2-astra": "GPT-6.2 Astra" };
const KIND_SHORT = { human: "Human", "claude-cli": "Claude Code", "codex-cli": "Codex CLI", "gemini-api": "Gemini API", "gemini-cli": "Gemini CLI", "house-bot": "Rule bot" };
const fmt = (n) => Number(n || 0).toLocaleString("en-US");

const matchStart = () => S.events.find((e) => e.type === "match_start");
const players = () => matchStart()?.players || [];
const config = () => matchStart()?.config || {};
const humanSeat = () => players().findIndex((p) => p.kind === "human");
const hiddenMode = () => S.live && !!matchStart()?.hidden_mode;
const colorOf = (i) => KIND_COLOR[players()[i]?.kind] || "var(--house)";
const hexOf = (i) => KIND_HEX[players()[i]?.kind] || "#9aa3ad";
function modelLabel(p) {
  if (p.kind === "human") return "Human";
  const m = p.model ? MODEL_NAME[p.model] || p.model : "default model";
  return `${KIND_SHORT[p.kind] || p.kind} · ${m}${p.effort ? " · " + p.effort : ""}`;
}
function shortModel(p) {
  if (p.kind === "human") return "You";
  if (p.kind === "house-bot") return "Rule bot";
  return p.model ? MODEL_NAME[p.model] || p.model : KIND_SHORT[p.kind];
}
const nameTag = (i) => `<span class="pname" style="color:${colorOf(i)}">${esc(players()[i]?.name)}</span>`;

function cardHTML(c, cls = "") {
  if (!c) return `<div class="card slot ${cls}"></div>`;
  if (c === "back") return `<div class="card back ${cls}"></div>`;
  const red = c[1] === "h" || c[1] === "d";
  const r = c[0] === "T" ? "10" : c[0];
  return `<div class="card ${red ? "red" : ""} ${cls}"><span class="r">${r}</span><span class="s">${SUIT[c[1]]}</span></div>`;
}

// ---- indexing ----------------------------------------------------------
function reindex() {
  S.hands = [];
  S.events.forEach((e, i) => {
    if (e.type === "hand_start") S.hands.push({ no: e.hand_no, start: i, end: null });
    if (e.type === "hand_end" && S.hands.length) S.hands[S.hands.length - 1].end = i;
  });
}
function handAt(idx) {
  for (let k = S.hands.length - 1; k >= 0; k--) if (S.hands[k].start <= idx) return S.hands[k];
  return null;
}

// ---- loading ------------------------------------------------------------
async function loadMatches(selectId) {
  const r = await fetch("/api/matches").then((x) => x.json());
  const sel = $("matchSelect");
  sel.innerHTML = r.matches.map((m) => `<option value="${m}">${m === r.live && r.running ? "● " : ""}Match ${m}</option>`).join("") || `<option value="">(no matches yet)</option>`;
  const id = selectId || r.live || r.matches[0];
  if (id) { sel.value = id; await openMatch(id, r.live === id && r.running); }
  return r;
}

async function openMatch(id, isLive) {
  stopPlay();
  if (S.es) { S.es.close(); S.es = null; }
  S.matchId = id; S.events = []; S.cursor = -1; S.follow = true; S.live = false;
  if (isLive) {
    S.live = true;
    connectLive(id);
  } else {
    S.events = await fetch(`/api/match/${id}`).then((x) => x.json());
    reindex();
    S.cursor = S.events.length - 1;
    render();
  }
}

function connectLive(id) {
  const es = new EventSource(`/api/live?from=${S.events.length}&id=${id}`);
  S.es = es;
  es.addEventListener("idle", () => { es.close(); S.live = false; openMatch(id, false); });
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    if (ev.seq !== S.events.length) return;  // duplicate after reconnect
    S.events.push(ev);
    if (ev.type === "hand_start" || ev.type === "hand_end") reindex();
    if (ev.type === "thinking" || ev.type === "action" || ev.type === "human_error") S.sent = false;
    if (ev.type === "human_error") $("ctlError").textContent = ev.message;
    if (S.follow) S.cursor = S.events.length - 1;
    if (ev.type === "match_end") {
      // match over: reload the full, unredacted log so everything can be reviewed
      es.close(); S.live = false; loadMatches(id);
    }
    scheduleRender();
  };
  es.onerror = () => { if (es.readyState === 2) S.live = false; };
}

let renderQueued = false;
function scheduleRender() { if (!renderQueued) { renderQueued = true; requestAnimationFrame(() => { renderQueued = false; render(); }); } }

// ---- derive table state at cursor ----------------------------------------
function tableState(idx) {
  const h = handAt(idx);
  if (!h) return null;
  const hs = S.events[h.start];
  let table = hs.table, last = {}, thinking = null, result = null;
  for (let i = h.start; i <= idx; i++) {
    const e = S.events[i];
    if (e.table) table = e.table;
    if (e.type === "street") last = {};
    if (e.type === "action") { last[e.seat] = e; thinking = null; }
    if (e.type === "thinking") thinking = e;
    if (e.type === "hand_end") result = e;
  }
  return { hs, table, last, thinking, result, h };
}

// ---- rendering ------------------------------------------------------------
function seatXY(i, n) {
  // the human sits at the bottom; everyone else clockwise from there
  const hs = Math.max(0, humanSeat());
  const k = (i - hs + n) % n;
  const a = Math.PI / 2 + (2 * Math.PI * k) / n;
  return { x: 50 + 47 * Math.cos(a), y: 50 + 47 * Math.sin(a) };
}

function render() {
  renderHeader();
  const ps = players();
  const st = S.cursor >= 0 ? tableState(S.cursor) : null;
  renderTable(ps, st);
  renderShowdown(ps, st);
  renderControls();
  renderNav(st);
  renderFeed(st);
  if ($("statsPanel").open) { renderChart(); renderStats(); }
}

function renderHeader() {
  const end = S.events.find((e) => e.type === "match_end");
  const pill = $("statusPill");
  if (S.live && !end) { pill.textContent = "● Live"; pill.className = "pill running"; }
  else if (end) { pill.textContent = "Finished"; pill.className = "pill done"; }
  else { pill.textContent = S.events.length ? "Incomplete" : "—"; pill.className = "pill"; }
  $("stopBtn").hidden = !(S.live && !end);
  $("liveBtn").hidden = !S.live || S.follow;
  const hidden = hiddenMode();
  $("godToggle").hidden = hidden;
  $("lockNote").hidden = !hidden;
}

function renderTable(ps, st) {
  const n = ps.length || 3;
  const god = $("godView").checked && !hiddenMode();
  const seatsEl = $("seats");
  if (!st) {
    seatsEl.innerHTML = ps.map((p, i) => seatHTML(p, i, n, null)).join("");
    $("board").innerHTML = [0, 1, 2, 3, 4].map(() => cardHTML(null)).join("");
    $("pot").innerHTML = ps.length ? "Waiting for the deal…" : "Press <b>New match</b> to start";
    return;
  }
  const { table, result } = st;
  const board = table.board || [];
  const winners = new Set(result ? result.winners : []);
  const bestCards = new Set();
  if (result) result.results.showdown.forEach((sd) => { if (winners.has(sd.seat)) sd.best.forEach((c) => bestCards.add(c)); });
  $("board").innerHTML = [0, 1, 2, 3, 4].map((k) => {
    const c = board[k];
    const cls = c && bestCards.size ? (bestCards.has(c) ? "best" : "dim") : "";
    return cardHTML(c, cls);
  }).join("");
  if (result) {
    const total = result.results.pots.reduce((a, p) => a + p.amount, 0);
    $("pot").innerHTML = `🏆 ${result.winners.map((w) => esc(ps[w].name)).join(" & ")} wins <b>${fmt(total)}</b>`;
  } else {
    $("pot").innerHTML = `${STREET[table.street] || ""} · Pot <b>${fmt(table.pot)}</b>`;
  }

  let html = ps.map((p, i) => seatHTML(p, i, n, st, god, winners, bestCards)).join("");
  const b = seatXY(table.button, n);
  html += `<div class="dealer" style="left:${50 + (b.x - 50) * 0.62 + 6}%;top:${50 + (b.y - 50) * 0.62}%">D</div>`;
  table.seats.forEach((s, i) => {
    if (!s.bet || result) return;
    const q = seatXY(i, n);
    html += `<div class="bet" style="left:${50 + (q.x - 50) * 0.55}%;top:${50 + (q.y - 50) * (q.y < 50 ? 0.3 : 0.5)}%"><span class="chip"></span>${fmt(s.bet)}</div>`;
  });
  seatsEl.innerHTML = html;
}

function seatHTML(p, i, n, st, god, winners = new Set(), bestCards = new Set()) {
  const { x, y } = seatXY(i, n);
  const color = colorOf(i);
  const initial = esc((p.name || "?")[0].toUpperCase());
  const you = p.kind === "human" ? "you" : "";
  if (!st) {
    return `<div class="seat ${you}" style="left:${x}%;top:${y}%"><div class="hole"></div>
      <div class="plate"><div class="avatar" style="background:${color}">${initial}</div>
      <div class="name">${esc(p.name)}</div><div class="stack">${fmt(config().stack)}</div><div class="model">${esc(shortModel(p))}</div></div></div>`;
  }
  const s = st.table.seats[i];
  const holes = st.hs.holes || {};
  const hole = holes[i] || holes[String(i)] || [];
  const sd = st.result ? st.result.results.showdown.find((d) => d.seat === i) : null;
  const cards = sd ? sd.hole : hole;
  const showFace = god || sd || p.kind === "human";
  const cls = ["seat", you];
  if (!s.in_hand) cls.push("out");
  else if (s.folded) cls.push("folded");
  if (st.thinking && st.thinking.seat === i && !st.result) cls.push("acting");
  if (winners.has(i)) cls.push("winner");
  const nCards = s.in_hand ? 2 : 0;
  const holeHTML = (cards.length ? cards : Array(nCards).fill(null)).map((c) =>
    cardHTML(showFace && c ? c : "back", `small ${sd && bestCards.size && bestCards.has(c) ? "best" : ""}`)).join("");
  let status = "";
  if (s.all_in && s.in_hand && !s.folded) status = `<span class="tag allin">ALL-IN</span>`;
  else if (!s.in_hand) status = `<span class="tag">Out</span>`;
  let bubble = "";
  const below = y > 50;  // bottom seats get the bubble on the side
  const bpos = below ? `bottom:6px;left:calc(100% + 10px) !important;transform:none` : `top:calc(100% + 6px)`;
  if (st.thinking && st.thinking.seat === i && !st.result) {
    const live = S.live && S.cursor === S.events.length - 1;
    const label = p.kind === "human" ? "your move" : "thinking";
    bubble = `<div class="bubble" style="left:50%;${bpos}"><span class="thinking"><span class="dots"><span></span><span></span><span></span></span> ${label}${live ? ` <span data-since="${st.thinking.t}">0s</span>` : ""}</span></div>`;
  } else if (st.last[i] && !st.result && !st.last[i].forced) {
    const a = st.last[i];
    const amt = a.action === "raise" || a.action === "bet" ? ` ${fmt(a.to)}` : a.action === "call" ? ` ${fmt(a.amount)}` : "";
    bubble = `<div class="bubble" style="left:50%;${bpos}"><div class="act">${ACT[a.action] || a.action}${amt}</div>${a.talk ? `<div class="talk">“${esc(a.talk)}”</div>` : ""}</div>`;
  } else if (sd) {
    bubble = `<div class="bubble ${winners.has(i) ? "win" : ""}" style="left:50%;${bpos}"><div class="act">${esc(sd.hand)}</div></div>`;
  }
  return `<div class="${cls.join(" ")}" style="left:${x}%;top:${y}%">
    ${below ? `<div class="hole">${holeHTML}</div>` : ""}
    <div class="plate">
      <div class="avatar" style="background:${color}">${initial}</div>
      <div class="name">${esc(p.name)} ${status}</div>
      <div class="stack">${fmt(s.stack)}</div>
      <div class="model">${esc(shortModel(p))}</div>
    </div>
    ${below ? "" : `<div class="hole">${holeHTML}</div>`}
    ${bubble}
  </div>`;
}

// ---- showdown panel ---------------------------------------------------------
function renderShowdown(ps, st) {
  const box = $("showdown");
  if (!st || !st.result) { box.hidden = true; return; }
  const r = st.result;
  const res = r.results;
  const winners = new Set(r.winners);
  let rows;
  if (res.uncontested) {
    const w = r.winners[0];
    rows = `<div class="sd-title">Hand ${r.hand_no} · ${nameTag(w)} wins ${fmt(res.pots[0].amount)} — everyone else folded</div>`;
  } else {
    const order = [...res.showdown].sort((a, b) => winners.has(b.seat) - winners.has(a.seat));
    rows = `<div class="sd-title">Hand ${r.hand_no} · Showdown</div>` + order.map((d) => {
      const net = r.net[d.seat];
      const won = winners.has(d.seat);
      return `<div class="sd-row ${won ? "won" : ""}">
        <span class="sd-name">${nameTag(d.seat)}</span>
        <span class="sd-cards">${d.hole.map((c) => cardHTML(c, "small")).join("")}</span>
        <span class="sd-hand">${esc(d.hand)}</span>
        <span class="sd-net ${net > 0 ? "up" : net < 0 ? "down" : ""}">${won ? "🏆 " : ""}${net > 0 ? "+" : ""}${fmt(net)}</span>
      </div>`;
    }).join("");
  }
  // live pause before the next hand
  const lastEv = S.events[S.events.length - 1];
  let next = "";
  if (S.live && lastEv === r && r.pause > 0) {
    next = `<div class="sd-next"><span class="muted">Next hand in <span data-until="${r.t + r.pause}">${Math.max(0, Math.ceil(r.t + r.pause - Date.now() / 1000))}s</span></span>
      <button class="btn primary small" id="nextBtn">Next hand ▸</button></div>`;
  }
  box.innerHTML = rows + next;
  box.hidden = false;
  const nb = $("nextBtn");
  if (nb) nb.onclick = () => { nb.disabled = true; fetch("/api/next", { method: "POST" }); };
}

// ---- human controls ----------------------------------------------------------
let ctlKey = null;
function renderControls() {
  const box = $("controls");
  const hsI = humanSeat();
  const last = S.events[S.events.length - 1];
  const myTurn = S.live && hsI >= 0 && last && last.type === "thinking" && last.seat === hsI;
  if (!myTurn) { box.hidden = true; ctlKey = null; return; }
  if (!S.follow) { S.follow = true; S.cursor = S.events.length - 1; }
  box.hidden = false;
  const legal = last.legal;
  const tbl = last.table;
  const me = tbl.seats[hsI];
  $("foldBtn").disabled = S.sent || !legal.actions.includes("fold");
  $("callBtn").disabled = S.sent;
  $("callBtn").textContent = legal.to_call > 0 ? `Call ${fmt(legal.to_call)}${legal.to_call >= me.stack ? " (all-in)" : ""}` : "Check";
  const canRaise = legal.actions.includes("raise");
  $("raiseBox").style.visibility = canRaise ? "visible" : "hidden";
  $("raiseBtn").hidden = !canRaise;
  $("raiseBtn").disabled = S.sent;
  if (!canRaise) return;
  const key = `${last.seq}`;
  const lo = legal.min_raise_to, hi = legal.max_raise_to;
  if (ctlKey !== key) {  // set up the slider once per decision
    ctlKey = key;
    $("ctlError").textContent = "";
    const r = $("raiseRange"), a = $("raiseAmount");
    r.min = a.min = lo; r.max = a.max = hi; r.step = 1;
    r.value = a.value = lo;
    const potAfterCall = tbl.pot + legal.to_call;
    const presets = [
      ["Min", lo],
      ["½ pot", tbl.current_bet + Math.round(potAfterCall / 2)],
      ["Pot", tbl.current_bet + potAfterCall],
      ["All-in", hi],
    ];
    $("presets").innerHTML = presets.map(([l, v]) => `<button type="button" class="btn small" data-v="${Math.max(lo, Math.min(hi, v))}">${l}</button>`).join("");
  }
  updateRaiseLabel();
}
function updateRaiseLabel() {
  const v = +$("raiseAmount").value;
  $("raiseLabel").textContent = fmt(v) + (v >= +$("raiseAmount").max ? " (all-in)" : "");
}
async function sendMove(action, amount) {
  if (S.sent) return;
  S.sent = true;
  $("ctlError").textContent = "";
  const talk = $("talkInput").value.trim();
  const r = await fetch("/api/act", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, amount, talk }) });
  if (!r.ok) { S.sent = false; $("ctlError").textContent = (await r.json()).error; }
  else $("talkInput").value = "";
  render();
}
$("foldBtn").onclick = () => sendMove("fold");
$("callBtn").onclick = () => { const l = S.events[S.events.length - 1].legal; sendMove(l.to_call > 0 ? "call" : "check"); };
$("raiseBtn").onclick = () => sendMove("raise", +$("raiseAmount").value);
$("raiseRange").oninput = (e) => { $("raiseAmount").value = e.target.value; updateRaiseLabel(); };
$("raiseAmount").oninput = (e) => { $("raiseRange").value = e.target.value; updateRaiseLabel(); };
$("presets").onclick = (e) => { const b = e.target.closest("[data-v]"); if (b) { $("raiseAmount").value = $("raiseRange").value = b.dataset.v; updateRaiseLabel(); } };

// ---- nav + feed --------------------------------------------------------------
function renderNav(st) {
  const h = st ? st.h : null;
  const total = config().hands || 0;
  $("handLabel").textContent = h ? `Hand ${h.no}${total ? " of " + total : ""} · blinds ${st.hs.sb}/${st.hs.bb}` : "Hand –";
}

function renderFeed(st) {
  const feed = $("feed");
  const h = st ? st.h : null;
  $("feedHand").textContent = h ? `Hand ${h.no}` : "";
  if (!h) { feed.innerHTML = `<div class="empty">No hands yet.</div>`; return; }
  const end = h.end ?? S.events.length - 1;
  const ps = players();
  let html = `<div class="fstreet">Preflop</div>`;
  for (let i = h.start + 1; i <= end; i++) {
    const e = S.events[i];
    const future = i > S.cursor ? "future" : "";
    if (e.type === "street") {
      const fresh = e.board.slice(-(e.street === "flop" ? 3 : 1));
      html += `<div class="fstreet ${future}">${STREET[e.street]} <span class="fcards">${fresh.map((c) => cardHTML(c, "mini")).join("")}</span></div>`;
    } else if (e.type === "action" && !e.forced) {
      html += actionRow(e, i, ps, future);
    } else if (e.type === "thinking" && i === S.events.length - 1 && S.live) {
      const who = ps[e.seat].kind === "human" ? "your move" : "thinking";
      html += `<div class="frow"><div class="ftop">${nameTag(e.seat)}<span class="thinking"><span class="dots"><span></span><span></span><span></span></span>${who}</span></div></div>`;
    } else if (e.type === "error") {
      html += `<div class="frow warn">Error: ${esc(e.message)}</div>`;
    }
  }
  const prevScroll = feed.scrollTop;
  const openDetails = new Set([...feed.querySelectorAll("details[open]")].map((d) => d.dataset.k));
  feed.innerHTML = html;
  feed.querySelectorAll("details").forEach((d) => { if (openDetails.has(d.dataset.k)) d.open = true; });
  const cur = feed.querySelector(".frow.cur") || (S.follow ? feed.lastElementChild : null);
  if (cur && (S.follow || S.playTimer)) cur.scrollIntoView({ block: "nearest" });
  else feed.scrollTop = prevScroll;
}

function actionRow(e, i, ps, future) {
  const amt = e.action === "raise" || e.action === "bet" ? fmt(e.to) : e.action === "call" ? fmt(e.amount) : "";
  const badgeCls = e.all_in ? "allin" : e.action;
  const attempts = e.attempts || [];
  const last = attempts[attempts.length - 1] || {};
  const warn = e.fallback ? `<div class="warn">No valid answer, so the referee ${e.action === "check" ? "checked" : "folded"} for this bot.</div>` : "";
  const k = `${S.matchId}-${i}`;
  const details = last.prompt ? `<details data-k="${k}"><summary>prompt &amp; raw reply · ${e.latency ? e.latency.toFixed(1) + "s" : ""}</summary>
      <pre>${esc(last.prompt)}</pre>${attempts.map((a, n) => `<pre>Reply #${n + 1}${a.error ? " (" + esc(a.error) + ")" : ""}\n${esc(a.raw || a.error || "")}</pre>`).join("")}</details>` : "";
  return `<div class="frow ${i === S.cursor ? "cur" : ""} ${future}" data-i="${i}">
    <div class="ftop">${nameTag(e.seat)}<span class="badge a-${badgeCls}">${ACT[e.action] || e.action}${amt ? " " + amt : ""}${e.all_in ? " all-in" : ""}</span></div>
    ${e.reason ? `<div class="reason">${esc(e.reason)}</div>` : ""}
    ${e.talk ? `<div class="talk">“${esc(e.talk)}”</div>` : ""}
    ${warn}${details}
  </div>`;
}

// ---- chart + stats -------------------------------------------------------------
function renderChart() {
  const ps = players();
  const cfg = config();
  const el = $("chart");
  const upto = S.events[S.cursor]?.seq ?? -1;
  const ends = S.events.filter((e) => e.type === "hand_end" && e.seq <= upto);
  if (!ps.length) { el.innerHTML = ""; return; }
  const series = ps.map((_, i) => [cfg.stack, ...ends.map((e) => e.table.seats[i].stack)]);
  const nPts = series[0].length;
  const total = cfg.stack * ps.length;
  const W = 600, H = 180, L = 44, R = 10, T = 10, B = 20;
  const xs = (k) => L + (nPts <= 1 ? 0 : (k / (nPts - 1)) * (W - L - R));
  const ys = (v) => T + (1 - v / total) * (H - T - B);
  let svg = `<svg viewBox="0 0 ${W} ${H}">`;
  [0, 0.5, 1].forEach((f) => {
    const y = ys(total * f);
    svg += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="#1c2128" stroke-width="1"/><text x="${L - 6}" y="${y + 4}" fill="#7d8794" font-size="10" text-anchor="end">${fmt(Math.round(total * f))}</text>`;
  });
  series.forEach((pts, i) => {
    const d = pts.map((v, k) => `${k ? "L" : "M"}${xs(k).toFixed(1)},${ys(v).toFixed(1)}`).join("");
    svg += `<path d="${d}" fill="none" stroke="${hexOf(i)}" stroke-width="2.5" stroke-linejoin="round"/>`;
  });
  svg += `</svg>`;
  el.innerHTML = svg;
}

const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "–");
function renderStats() {
  const ps = players();
  const upto = S.events[S.cursor]?.seq ?? -1;
  const lastEnd = [...S.events].reverse().find((e) => (e.type === "hand_end" || e.type === "match_end") && e.seq <= upto);
  const t = $("stats");
  if (!ps.length) { t.innerHTML = ""; return; }
  const stats = lastEnd ? lastEnd.stats : ps.map(() => ({}));
  const st = S.cursor >= 0 ? tableState(S.cursor) : null;
  t.innerHTML = `<tr><th>Player</th><th>Chips</th><th>Hands won</th><th>VPIP</th><th>PFR</th><th>Avg think</th></tr>` +
    ps.map((p, i) => {
      const s = stats[i] || {};
      const chips = st ? st.table.seats[i].stack : config().stack;
      return `<tr><td>${nameTag(i)}</td><td>${fmt(chips)}</td><td>${s.won ?? 0}</td>
      <td>${pct(s.vpip, s.hands)}</td><td>${pct(s.pfr, s.hands)}</td>
      <td>${s.decisions ? (s.think / s.decisions).toFixed(1) + "s" : "–"}</td></tr>`;
    }).join("");
}
$("statsPanel").addEventListener("toggle", render);

// ---- navigation ------------------------------------------------------------
function setCursor(i, keepPlay) {
  if (!keepPlay) stopPlay();
  S.cursor = Math.max(0, Math.min(S.events.length - 1, i));
  S.follow = S.live && S.cursor === S.events.length - 1;
  render();
}
const isStep = (e) => (e.type === "action" && !e.forced) || e.type === "street" || e.type === "hand_end" || e.type === "hand_start";
function step(dir) {
  let i = S.cursor + dir;
  while (i >= 0 && i < S.events.length && !isStep(S.events[i])) i += dir;
  if (i >= 0 && i < S.events.length) setCursor(i, true);
  return i >= 0 && i < S.events.length;
}
function jumpHand(dir) {
  const h = handAt(S.cursor);
  const k = h ? S.hands.indexOf(h) + dir : 0;
  if (k >= 0 && k < S.hands.length) setCursor(S.hands[k].start);
}
function togglePlay() {
  if (S.playTimer) return stopPlay();
  const h = handAt(S.cursor);
  if (h && h.end !== null && S.cursor >= h.end) setCursor(h.start);
  $("playBtn").textContent = "⏸";
  S.playTimer = setInterval(() => {
    const hh = handAt(S.cursor);
    if ((hh && hh.end !== null && S.cursor >= hh.end) || !step(1)) stopPlay();
  }, 1300);
}
function stopPlay() { if (S.playTimer) clearInterval(S.playTimer); S.playTimer = null; $("playBtn").textContent = "▶"; }

$("prevStep").onclick = () => { stopPlay(); step(-1); };
$("nextStep").onclick = () => { stopPlay(); step(1); };
$("prevHand").onclick = () => jumpHand(-1);
$("nextHand").onclick = () => jumpHand(1);
$("playBtn").onclick = togglePlay;
$("liveBtn").onclick = () => { stopPlay(); S.follow = true; S.cursor = S.events.length - 1; render(); };
$("godView").onchange = render;
$("feed").onclick = (ev) => {
  if (ev.target.closest("details")) return;
  const t = ev.target.closest("[data-i]"); if (t) setCursor(+t.dataset.i);
};
$("matchSelect").onchange = async (ev) => {
  const r = await fetch("/api/matches").then((x) => x.json());
  openMatch(ev.target.value, r.live === ev.target.value && r.running);
};
$("stopBtn").onclick = async () => { await fetch("/api/stop", { method: "POST" }); $("stopBtn").textContent = "Stopping…"; };
document.addEventListener("keydown", (ev) => {
  if (ev.target.matches("input, select, textarea") || document.querySelector("dialog[open]")) return;
  if (!$("controls").hidden) {
    const k = ev.key.toLowerCase();
    if (k === "f" && !$("foldBtn").disabled) return $("foldBtn").click();
    if (k === "c" && !$("callBtn").disabled) return $("callBtn").click();
    if (k === "r" && !$("raiseBtn").hidden && !$("raiseBtn").disabled) return $("raiseBtn").click();
  }
  if (ev.key === "Enter" && $("nextBtn")) return $("nextBtn").click();
  if (ev.key === "ArrowLeft") { stopPlay(); step(-1); }
  else if (ev.key === "ArrowRight") { stopPlay(); step(1); }
  else if (ev.key === " ") { ev.preventDefault(); togglePlay(); }
});
setInterval(() => {
  const now = Date.now() / 1000;
  document.querySelectorAll("[data-since]").forEach((el) => { el.textContent = Math.max(0, Math.round(now - +el.dataset.since)) + "s"; });
  document.querySelectorAll("[data-until]").forEach((el) => { el.textContent = Math.max(0, Math.ceil(+el.dataset.until - now)) + "s"; });
}, 250);

// ---- new match dialog -------------------------------------------------------
const DEFAULT_SEATS = [
  { name: "You", kind: "human" },
  { name: "Claude", kind: "claude-cli", model: "claude-opus-5-5", effort: "low" },
  { name: "Codex", kind: "codex-cli", model: "gpt-6.1-sol", effort: "low" },
];
function seatRow(p) {
  const opts = S.drivers.map((d) => `<option value="${d.kind}" ${d.kind === p.kind ? "selected" : ""}>${esc(d.label)}${d.available ? "" : " (not ready)"}</option>`).join("");
  const div = document.createElement("div");
  div.className = "seat-row";
  div.innerHTML = `<label>Name<input type="text" name="name" value="${esc(p.name)}" required maxlength="24"></label>
    <label>Player<select name="kind">${opts}</select></label>
    <label>Model<input type="text" name="model" value="${esc(p.model || "")}" placeholder="default"></label>
    <label>Effort<select name="effort">${["", "low", "medium", "high"].map((x) => `<option ${x === (p.effort || "") ? "selected" : ""} value="${x}">${x || "default"}</option>`).join("")}</select></label>
    <button type="button" class="rm" title="Remove seat">×</button>`;
  div.querySelector(".rm").onclick = () => { if ($("seatRows").children.length > 2) div.remove(); };
  const syncHuman = () => {
    const human = div.querySelector("[name=kind]").value === "human";
    div.querySelector("[name=model]").disabled = human;
    div.querySelector("[name=effort]").disabled = human;
  };
  div.querySelector("[name=kind]").onchange = syncHuman;
  syncHuman();
  return div;
}
async function openNewDialog() {
  S.drivers = await fetch("/api/drivers").then((x) => x.json());
  const has = (k) => S.drivers.find((d) => d.kind === k)?.available;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem("poker.settings")); } catch (e) { /* ignore */ }
  const seats = saved?.players || [...DEFAULT_SEATS, has("gemini-api") ? { name: "Gemini", kind: "gemini-api" } : { name: "House Bot", kind: "house-bot" }];
  const rows = $("seatRows");
  rows.innerHTML = "";
  seats.forEach((p) => rows.appendChild(seatRow(p)));
  const f = $("newForm");
  if (saved) ["hands", "stack", "sb", "bb", "blind_up_every", "showdown_pause", "hand_pause"].forEach((k) => { if (saved[k] != null && f.elements[k]) f.elements[k].value = saved[k]; });
  $("handsQuick").innerHTML = [5, 10, 20, 50].map((n) => `<button type="button" class="btn small" data-h="${n}">${n}</button>`).join("");
  $("driverNotes").innerHTML = S.drivers.map((d) => `<b>${esc(d.label)}</b>: ${esc(d.note)}`).join(" · ");
  $("startError").textContent = "";
  $("newDialog").showModal();
}
$("handsQuick").onclick = (e) => { const b = e.target.closest("[data-h]"); if (b) $("newForm").elements.hands.value = b.dataset.h; };
$("newBtn").onclick = openNewDialog;
$("addSeat").onclick = () => { if ($("seatRows").children.length < 6) $("seatRows").appendChild(seatRow({ name: "Bot " + ($("seatRows").children.length + 1), kind: "house-bot" })); };
$("newForm").addEventListener("submit", async (ev) => {
  if (ev.submitter && ev.submitter.value === "cancel") return;
  ev.preventDefault();
  const f = new FormData($("newForm"));
  const playersCfg = [...$("seatRows").children].map((row) => ({
    name: row.querySelector("[name=name]").value.trim() || "Bot",
    kind: row.querySelector("[name=kind]").value,
    model: row.querySelector("[name=model]").value.trim(),
    effort: row.querySelector("[name=effort]").value,
  }));
  if (playersCfg.filter((p) => p.kind === "human").length > 1) { $("startError").textContent = "Only one seat can be you."; return; }
  const body = { players: playersCfg };
  ["hands", "stack", "sb", "bb", "blind_up_every", "showdown_pause", "hand_pause"].forEach((k) => { body[k] = +f.get(k); });
  localStorage.setItem("poker.settings", JSON.stringify(body));
  const r = await fetch("/api/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json();
  if (!r.ok) { $("startError").textContent = data.error; return; }
  $("newDialog").close();
  $("stopBtn").textContent = "Stop";
  await loadMatches(data.id);
});

// ---- history ----------------------------------------------------------------
async function openHistory() {
  const hist = await fetch("/api/history").then((x) => x.json());
  const agg = {};
  hist.forEach((m) => m.players.forEach((p) => {
    const key = `${p.name}|${p.kind}|${p.model || ""}|${p.effort || ""}`;
    const a = agg[key] ||= { name: p.name, kind: p.kind, model: p.model, effort: p.effort, matches: 0, first: 0, net: 0, hands: 0, won: 0, vpip: 0, pfr: 0, think: 0, decisions: 0 };
    a.matches++; if (p.rank === 1) a.first++;
    a.net += p.net; a.hands += p.hands; a.won += p.won; a.vpip += p.vpip; a.pfr += p.pfr;
    if (p.avg_think != null) { a.think += p.avg_think * p.decisions; a.decisions += p.decisions; }
  }));
  const rows = Object.values(agg).sort((a, b) => b.net - a.net);
  const sign = (n) => `<span class="${n > 0 ? "up" : n < 0 ? "down" : ""}">${n > 0 ? "+" : ""}${fmt(n)}</span>`;
  const who = (p) => `<span style="color:${KIND_COLOR[p.kind]}">●</span> ${esc(p.name)} <span class="muted">${esc(shortModel(p))}</span>`;
  $("leaderboard").innerHTML = rows.length ? `<tr><th>Player</th><th>Matches</th><th>Wins</th><th>Total net</th><th>Hands won</th><th>VPIP</th><th>PFR</th></tr>` +
    rows.map((a) => `<tr><td>${who(a)}</td><td>${a.matches}</td><td>${a.first}</td>
      <td>${sign(a.net)}</td><td>${a.won} / ${a.hands}</td><td>${pct(a.vpip, a.hands)}</td><td>${pct(a.pfr, a.hands)}</td></tr>`).join("")
    : `<tr><td class="muted">No finished matches yet. Stats are saved at the end of every match.</td></tr>`;
  $("historyList").innerHTML = [...hist].reverse().map((m) => `<div class="hrow">
      <div class="meta"><b>${esc(m.ended)}</b><span>Winner: <b>${esc(m.winner)}</b></span>
        <span class="muted">${m.hands_played} hands</span>
        <button class="btn small ghost" data-open="${esc(m.id)}" style="margin-left:auto">Replay</button></div>
      <table class="stats"><tr><th>#</th><th>Player</th><th>Chips</th><th>Net</th><th>Hands won</th><th>VPIP</th><th>PFR</th></tr>
      ${[...m.players].sort((a, b) => a.rank - b.rank).map((p) => `<tr><td>${p.rank}</td><td>${who(p)}</td>
        <td>${fmt(p.final_stack)}</td><td>${sign(p.net)}</td><td>${p.won}</td><td>${pct(p.vpip, p.hands)}</td><td>${pct(p.pfr, p.hands)}</td></tr>`).join("")}</table>
    </div>`).join("") || `<div class="empty">Nothing here yet.</div>`;
  $("historyDialog").showModal();
}
$("historyBtn").onclick = openHistory;
$("closeHistory").onclick = () => $("historyDialog").close();
$("historyList").onclick = async (e) => {
  const b = e.target.closest("[data-open]");
  if (!b) return;
  $("historyDialog").close();
  await loadMatches(b.dataset.open);
};

// ---- boot -------------------------------------------------------------------
(async () => {
  const r = await loadMatches();
  if (!r.matches.length) { render(); openNewDialog(); }
})();
