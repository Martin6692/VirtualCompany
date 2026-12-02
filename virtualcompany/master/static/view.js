// Vereinfachte Kiosk-Ansicht für eine Firma oder Stadt (Vollbild am Client).
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const kind = document.body.dataset.kind;
  const id = document.body.dataset.id;

  function bars(holdings, goods) {
    const items = Object.entries(holdings || {});
    if (!items.length) return `<p class="muted">Lager ist leer</p>`;
    const max = Math.max(...items.map(([, q]) => q));
    return items.map(([g, q]) => `
      <div class="bar-row">
        <span class="bar-label">${VC.esc(goods[g]?.name || g)}</span>
        <div class="bar"><span style="width:${(q / max) * 100}%"></span></div>
        <span class="bar-value">${VC.num(q)} ${VC.esc(goods[g]?.unit || "")}</span>
      </div>`).join("");
  }

  // Anzeige in Prozent (0-100); bei "invert" ist ein hoher Wert schlecht (z. B. Hunger)
  function meter(label, pct, text, invert) {
    const p = Math.max(0, Math.min(100, pct));
    const cls = invert ? (p > 70 ? "bad" : p > 45 ? "warn" : "") : (p < 30 ? "bad" : p < 55 ? "warn" : "");
    return `
      <div class="bar-row">
        <span class="bar-label">${VC.esc(label)}</span>
        <div class="bar ${cls}"><span style="width:${p}%"></span></div>
        <span class="bar-value">${VC.esc(text)}</span>
      </div>`;
  }

  const NEED_NAMES = { hunger: "Hunger", energie: "Energiebedarf", freizeit: "Freizeitwunsch", kleidung: "Kleidungsbedarf" };

  function insight(show, label, html) {
    $("insight-card").hidden = !show;
    if (show) { $("insight-label").textContent = label; $("insight").innerHTML = html; }
  }

  function list(items, empty) {
    return items.length ? items.map((t) => `<li>${VC.esc(t)}</li>`).join("") : `<li class="muted">${empty}</li>`;
  }

  // --- Personen und Chat ---
  let selected = null;       // Kennung der gewählten Person
  let selectedCard = null;
  let chatBuilt = false;

  function renderPeople(e) {
    const people = (e.status && e.status.people) || [];
    $("people-card").hidden = !people.length;
    $("citizen-form").hidden = kind !== "city";
    $("persons").innerHTML = people.map((p) => `
      <li class="person ${p.agent === selected ? "on" : ""}" data-agent="${VC.esc(p.agent)}">
        <div><strong>${VC.esc(p.name)}</strong> <span class="muted">${VC.esc(p.role)}</span></div>
        <div class="muted">${VC.esc(p.activity)}</div>
      </li>`).join("");
    document.querySelectorAll("#persons .person").forEach((li) => {
      li.onclick = () => select(people.find((p) => p.agent === li.dataset.agent));
    });
    if (selected) {
      const card = people.find((p) => p.agent === selected) || selectedCard;
      if (card) { selectedCard = card; $("chat-activity").textContent = `Gerade: ${card.activity}`; }
    }
  }

  function select(card) {
    if (!card) return;
    selected = card.agent;
    selectedCard = card;
    $("chat").hidden = false;
    $("chat-name").textContent = card.name;
    $("chat-role").textContent = card.role;
    $("chat-activity").textContent = `Gerade: ${card.activity}`;
    $("chat-log").innerHTML = "";
    $("chat-input").focus();
    document.querySelectorAll("#persons .person").forEach((li) => li.classList.toggle("on", li.dataset.agent === selected));
  }

  async function refreshChat(node) {
    if (!selected) return;
    const c = await VC.getJSON(`/api/chat?node=${encodeURIComponent(node)}&agent=${encodeURIComponent(selected)}`);
    const log = $("chat-log");
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
    log.innerHTML = c.messages.map((m) => `<div class="msg ${m.role}">${VC.esc(m.text)}` +
      (m.source === "regeln" ? ` <span class="muted">(Kurzantwort)</span>` : "") + `</div>`).join("") +
      (c.pending ? `<div class="msg agent muted">denkt nach …</div>` : "");
    if (atEnd) log.scrollTop = log.scrollHeight;
  }

  function buildChat(node) {
    if (chatBuilt) return;
    chatBuilt = true;
    $("chat-form").onsubmit = async (ev) => {
      ev.preventDefault();
      const q = $("chat-input").value.trim();
      if (!q || !selected) return;
      $("chat-input").value = "";
      try { await VC.post("/api/ask", { node, agent: selected, question: q }); }
      catch (err) { $("chat-log").insertAdjacentHTML("beforeend", `<div class="msg system">${VC.esc(String(err.message || err))}</div>`); }
      refreshChat(node);
    };
    $("citizen-form").onsubmit = (ev) => {
      ev.preventDefault();
      const no = parseInt($("citizen-no").value, 10);
      if (no > 0) select({ agent: `b.${id}.${no}`, name: `Bürger Nr. ${no}`, role: "wird gesucht …", activity: "…" });
    };
  }

  async function refresh() {
    const v = await VC.getJSON(`/api/view/${kind}/${encodeURIComponent(id)}`);
    const e = v.entity;
    document.title = `${e.name} – ${v.name}`;
    $("title").textContent = e.name;
    $("simtime").textContent = VC.simTime(v.sim_time);
    $("state").textContent = `Tick ${v.tick} · ${v.running ? "läuft" : "pausiert"}` +
      (e.paused ? " · angehalten" : "") + (e.online ? "" : " · Knoten offline");

    if (kind === "firm") {
      $("money-label").textContent = "Kontostand";
      $("balance").textContent = VC.money(e.balance, v.currency);
      $("balance-sub").textContent = `Arbeitskraft frei: ${e.labor_left} von ${e.labor_capacity}`;
      $("holdings").innerHTML = bars(e.holdings, v.goods);
      $("people-label").textContent = "Mitarbeiter";
      $("people").innerHTML = list(e.agents || [], "noch niemand angemeldet");
      const st = e.status || {};
      let rows = meter("Auslastung", (st.utilization || 0) * 100, `${Math.round((st.utilization || 0) * 100)} %`, false);
      for (const [g, ratio] of Object.entries(st.sell_through || {})) {
        rows += meter(`Absatz ${v.goods[g] ? v.goods[g].name : g}`, ratio * 100, `${Math.round(ratio * 100)} %`, false);
      }
      if (st.profit_day !== undefined) {
        rows += `<p class="muted">Gewinn der letzten 24 Ticks: ${VC.money(st.profit_day, v.currency)}` +
          (st.brain ? ` · Chef denkt mit: ${VC.esc(st.brain)}` : "") + `</p>`;
      }
      insight(true, "Geschäftslage", rows);
    } else {
      $("money-label").textContent = "Geld der Haushalte";
      $("balance").textContent = VC.money(e.households.balance, v.currency);
      $("balance-sub").textContent = `Stadtkasse: ${VC.money(e.treasury, v.currency)}`;
      $("holdings").innerHTML = bars(e.households.holdings, v.goods);
      $("people-label").textContent = "Bürger";
      const st = e.status || {};
      const stats = st.stats;
      $("people").innerHTML = `<li><span class="big">${VC.num(e.citizens)}</span> Bürger` +
        (stats ? `, davon <span class="big">${VC.num(stats.employed)}</span> in Arbeit` : "") + `</li>`;
      if (stats) {
        let rows = meter("Stimmung", stats.mood, `${Math.round(stats.mood)} von 100`, false);
        for (const [n, lvl] of Object.entries(stats.needs || {})) {
          rows += meter(NEED_NAMES[n] || n, lvl, `${Math.round(lvl)} %`, true);
        }
        if (stats.desperate) rows += `<p class="muted">${VC.num(stats.desperate)} Bürger leiden große Not</p>`;
        insight(true, "Wie geht es den Bürgern?", rows);
      } else {
        insight(false);
      }
    }

    buildChat(e.node);
    renderPeople(e);
    await refreshChat(e.node);
    $("tasks").innerHTML = list((e.status && e.status.tasks) || [], "keine Meldung");
    $("events").innerHTML = list(v.events.map((x) => x.title), "keine");
    $("logs").innerHTML = v.logs.slice().reverse().map(VC.logLine).join("") ||
      `<li class="muted">noch nichts</li>`;
  }

  VC.every(1000, refresh, (e) => {
    if (e) console.error("Aktualisierung fehlgeschlagen:", e);
    document.body.classList.toggle("offline", !!e);
  });
})();
