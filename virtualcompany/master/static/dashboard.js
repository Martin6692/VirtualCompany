// Leitstelle: fragt jede Sekunde den Zustand ab und zeichnet alles neu.
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  let state = null;
  let lastLogId = 0;
  let logFilter = "";
  let speedDragging = false;
  const knownNodes = new Set();

  // --- Steuerung -------------------------------------------------------------
  document.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try { await VC.post(`/api/world/${btn.dataset.action}`); refresh(); }
      catch (e) { alert(e.message); }
    });
  });

  const speed = $("speed");
  speed.addEventListener("input", () => { speedDragging = true; $("speed-label").textContent = speed.value; });
  speed.addEventListener("change", async () => {
    speedDragging = false;
    try { await VC.post("/api/world/speed", { ticks_per_second: Number(speed.value) }); }
    catch (e) { alert(e.message); }
  });

  $("event-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const kind = $("event-kind").value;
    if (!kind) return;
    try { await VC.post("/api/events", { kind }); refresh(); }
    catch (e) { alert("Ereignis abgelehnt: " + e.message); }
  });
  $("event-kind").addEventListener("change", showEventDesc);

  $("log-filter").addEventListener("change", () => {
    logFilter = $("log-filter").value;
    lastLogId = 0;
    $("logs").innerHTML = "";
    pollLogs();
  });

  $("nodes").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-node]");
    if (!btn) return;
    const cmd = btn.dataset.cmd;
    if (cmd === "reset" && !confirm(`Knoten ${btn.dataset.node} zurücksetzen?`)) return;
    try { await VC.post(`/api/nodes/${encodeURIComponent(btn.dataset.node)}/${cmd}`); refresh(); }
    catch (e) { alert(e.message); }
  });

  function showEventDesc() {
    const t = (state?.events.types || []).find((x) => x.id === $("event-kind").value);
    $("event-desc").textContent = t ? `${t.description} (Dauer ${t.duration} Ticks)` : "";
  }

  // --- Darstellung -----------------------------------------------------------
  function goodName(id) {
    return state.market.find((g) => g.id === id)?.name || id;
  }

  function holdingsHtml(h) {
    const items = Object.entries(h || {});
    if (!items.length) return `<span class="muted">leer</span>`;
    return items.map(([g, q]) => `<span class="chip">${VC.esc(goodName(g))} ${VC.num(q)}</span>`).join(" ");
  }

  function onlineDot(e) {
    const cls = e.paused ? "paused" : e.online ? "on" : "off";
    const title = e.paused ? "angehalten" : e.online ? "online" : "offline";
    return `<span class="dot ${cls}" title="${title}"></span>`;
  }

  function renderEntities() {
    const cur = state.currency;
    const maxFirm = Math.max(1, ...state.firms.map((f) => f.balance));
    $("firms").innerHTML = state.firms.map((f) => `
      <div class="entity">
        <div class="entity-head">${onlineDot(f)}<a href="/firma/${VC.esc(f.id)}">${VC.esc(f.name)}</a>
          <span class="muted small">${VC.esc(f.node)}</span></div>
        <div class="bar"><span style="width:${Math.max(0, f.balance) / maxFirm * 100}%"></span></div>
        <div class="kv"><span>Konto</span><b>${VC.money(f.balance, cur)}</b></div>
        <div class="kv"><span>Arbeit frei</span><b>${f.labor_left} / ${f.labor_capacity}</b></div>
        <div class="small">${holdingsHtml(f.holdings)}</div>
      </div>`).join("") || `<p class="muted">keine Firmen konfiguriert</p>`;

    $("cities").innerHTML = state.cities.map((c) => `
      <div class="entity">
        <div class="entity-head">${onlineDot(c)}<a href="/stadt/${VC.esc(c.id)}">${VC.esc(c.name)}</a>
          <span class="muted small">${VC.num(c.citizens)} Bürger</span></div>
        <div class="kv"><span>Haushalte</span><b>${VC.money(c.households.balance, cur)}</b></div>
        <div class="kv"><span>Stadtkasse</span><b>${VC.money(c.treasury, cur)}</b></div>
        <div class="small">${holdingsHtml(c.households.holdings)}</div>
      </div>`).join("") || `<p class="muted">keine Städte konfiguriert</p>`;
  }

  function renderMoney() {
    const m = state.money, cur = state.currency;
    const rows = m.system.map((s) => `<div class="kv"><span>${VC.esc(s.name)}</span><b>${VC.money(s.balance, cur)}</b></div>`);
    rows.push(`<div class="kv"><span>Im Umlauf</span><b>${VC.money(m.circulation, cur)}</b></div>`);
    const ok = m.total === 0 && !m.problems.length;
    rows.push(`<div class="kv"><span>Ledger-Prüfung</span><b class="${ok ? "good" : "bad"}">${ok ? "in Ordnung" : "FEHLER"}</b></div>`);
    if (m.problems.length) rows.push(`<ul class="list bad small">${m.problems.map((p) => `<li>${VC.esc(p)}</li>`).join("")}</ul>`);
    $("money").innerHTML = rows.join("");
  }

  function renderMarket() {
    const df = state.events.demand_factors || {};
    const tbody = $("market");
    if (tbody.children.length !== state.market.length) {
      tbody.innerHTML = state.market.map((g) => `
        <tr data-good="${VC.esc(g.id)}"><td>${VC.esc(g.name)} <span class="muted small">/${VC.esc(g.unit)}</span></td>
          <td class="num price"></td><td class="num bid"></td><td class="num ask"></td>
          <td class="num vol"></td><td class="num dem"></td>
          <td><canvas class="spark" width="140" height="28"></canvas></td></tr>`).join("");
    }
    state.market.forEach((g, i) => {
      const tr = tbody.children[i];
      const trend = g.last_price > g.base_price * 1.05 ? "up" : g.last_price < g.base_price * 0.95 ? "down" : "";
      tr.querySelector(".price").innerHTML = `<span class="${trend}">${VC.money(g.last_price)}</span>`;
      tr.querySelector(".bid").textContent = g.best_bid === null ? "–" : `${VC.money(g.best_bid)} (${VC.num(g.bid_qty)})`;
      tr.querySelector(".ask").textContent = g.best_ask === null ? "–" : `${VC.money(g.best_ask)} (${VC.num(g.ask_qty)})`;
      tr.querySelector(".vol").textContent = VC.num(g.volume);
      const f = df[g.id] ?? 1;
      tr.querySelector(".dem").innerHTML = f === 1 ? "–" : `<span class="${f > 1 ? "up" : "down"}">×${f.toLocaleString("de-DE")}</span>`;
      VC.sparkline(tr.querySelector("canvas"), g.history);
    });
  }

  function renderEvents() {
    const sel = $("event-kind");
    if (!sel.options.length) {
      sel.innerHTML = state.events.types.map((t) => `<option value="${VC.esc(t.id)}">${VC.esc(t.title)}</option>`).join("");
      showEventDesc();
    }
    $("events-active").innerHTML = state.events.active.map((e) =>
      `<li><b>${VC.esc(e.title)}</b> <span class="muted small">bis Tick ${e.end_tick}</span>` +
      e.notes.map((n) => `<div class="small muted">${VC.esc(n)}</div>`).join("") + `</li>`).join("")
      || `<li class="muted">keine</li>`;
    $("events-recent").innerHTML = state.events.recent.map((e) =>
      `<li>${VC.esc(e.title)} <span class="small">Tick ${e.start_tick}–${e.end_tick}</span></li>`).join("")
      || `<li>noch keine</li>`;
  }

  function renderNodes() {
    $("nodes").innerHTML = state.nodes.map((n) => `
      <li class="node">
        ${onlineDot(n)}<b>${VC.esc(n.id)}</b> <span class="muted small">${VC.esc(n.role)}</span>
        <span class="muted small">${n.last_seen === null ? "nie gesehen" : `vor ${n.last_seen}s`}</span>
        <span class="node-actions">
          ${n.paused
            ? `<button data-node="${VC.esc(n.id)}" data-cmd="resume">weiter</button>`
            : `<button data-node="${VC.esc(n.id)}" data-cmd="pause">anhalten</button>`}
          <button data-node="${VC.esc(n.id)}" data-cmd="reset">zurücksetzen</button>
        </span>
        ${n.agents.length ? `<div class="small muted">${n.agents.map(VC.esc).join(", ")}</div>` : ""}
      </li>`).join("");

    const filter = $("log-filter");
    state.nodes.forEach((n) => {
      if (!knownNodes.has(n.id)) {
        knownNodes.add(n.id);
        filter.insertAdjacentHTML("beforeend", `<option value="${VC.esc(n.id)}">${VC.esc(n.id)}</option>`);
      }
    });
    if (!knownNodes.has("master")) {
      knownNodes.add("master");
      filter.insertAdjacentHTML("beforeend", `<option value="master">master</option>`);
    }
  }

  function renderMachines() {
    const lb = state.labor || {};
    $("labor").textContent = `Arbeitsmarkt: ${lb.employed ?? 0} von ${lb.citizens ?? 0} Bürgern in Arbeit ` +
      `(Arbeitslosigkeit ${Math.round((lb.unemployment ?? 0) * 100)} %), Durchschnittslohn ` +
      `${VC.money((lb.avg_wage ?? 0) * 24 / 3, state.currency)} am Tag, ${lb.openings ?? 0} offene Stellen.`;
    const free = state.free_slots || [];
    const body = $("machines");
    // Auswahlfelder nicht neu zeichnen, solange eines geöffnet ist
    if (body.querySelector("select:focus")) return;
    body.innerHTML = (state.machines || []).map((m) => {
      const hw = m.hardware || {};
      const hwText = [hw.cpu, hw.cores ? `${hw.cores} Kerne` : "", hw.ram_gb ? `${hw.ram_gb} GB RAM` : "", hw.gpu]
        .filter(Boolean).join(" · ");
      const options = [`<option value="">– nicht zugeteilt –</option>`]
        .concat([m.node, ...free].filter(Boolean).map((n) =>
          `<option value="${VC.esc(n)}" ${n === m.node ? "selected" : ""}>${VC.esc(n)}</option>`)).join("");
      return `<tr><td>${m.online ? "🟢" : "⚪"} ${VC.esc(m.hostname || m.machine)}<div class="small muted">${VC.esc(m.machine)}</div></td>
        <td class="small">${VC.esc(hwText || "–")}</td>
        <td>${VC.esc(m.node || "–")} <span class="muted small">${VC.esc(m.role)}</span></td>
        <td><select data-machine="${VC.esc(m.machine)}" aria-label="Platz zuteilen">${options}</select></td></tr>`;
    }).join("") || `<tr><td colspan="4" class="muted">Noch kein Rechner hat sich gemeldet.</td></tr>`;
    body.querySelectorAll("select").forEach((sel) => {
      sel.onchange = () => VC.post(`/api/machines/${encodeURIComponent(sel.dataset.machine)}/assign`,
        { node: sel.value || null }).catch((e) => alert(e.message));
    });
  }

  function renderIdeas() {
    $("ideas").innerHTML = state.ideas.map((i) => `
      <li><span class="${i.accepted ? "good" : "bad"}">${i.accepted ? "✔" : "✘"}</span>
        <b>${VC.esc(i.title)}</b> <span class="muted small">${VC.esc(i.account)}, Tick ${i.tick}</span>
        <div class="small muted">${VC.esc(i.reason)}${i.cost ? ` – ${VC.money(i.cost, state.currency)}` : ""}</div></li>`).join("")
      || `<li class="muted">noch keine Ideen</li>`;
  }

  function renderHeader() {
    $("simtime").textContent = VC.simTime(state.sim_time);
    $("tick").textContent = `Tick ${state.tick}`;
    const st = $("status");
    st.textContent = state.running ? "läuft" : "pausiert";
    st.className = "badge " + (state.running ? "running" : "paused");
    if (!speedDragging && document.activeElement !== speed) {
      speed.value = state.ticks_per_second;
      $("speed-label").textContent = state.ticks_per_second;
    }
  }

  async function refresh() {
    state = await VC.getJSON("/api/state");
    renderHeader();
    renderEntities();
    renderMoney();
    renderMarket();
    renderEvents();
    renderNodes();
    renderMachines();
    renderIdeas();
  }

  async function pollLogs() {
    const url = `/api/logs?since=${lastLogId}` + (logFilter ? `&node=${encodeURIComponent(logFilter)}` : "");
    const entries = await VC.getJSON(url);
    if (!entries.length) return;
    lastLogId = entries[entries.length - 1].id;
    const ol = $("logs");
    ol.insertAdjacentHTML("afterbegin", entries.reverse().map(VC.logLine).join(""));
    while (ol.children.length > 400) ol.lastElementChild.remove();
  }

  const showError = (e) => document.body.classList.toggle("offline", !!e);
  VC.every(1000, refresh, showError);
  VC.every(1000, pollLogs);
})();
