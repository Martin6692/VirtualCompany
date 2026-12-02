// Leitstelle: Reiter, Steuerung, Rechner, Markt, Spielstände, Warnungen, Logs.
// Alles fragt jede Sekunde /api/state ab. Fehlende Felder (Backend noch nicht fertig) zeigen "noch nicht verfügbar".
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const esc = VC.esc;
  const TABS = ["uebersicht", "rechner", "firmen", "markt", "arbeit", "vermoegen", "katalog", "gericht", "bank", "ereignisse", "zentral", "spielstaende", "warnungen", "logs"];
  const PHASES = { lobby: "Wartet auf Start", running: "Läuft", paused: "Pausiert", ending: "Wird beendet", ended: "Beendet" };

  let S = null;                // letzter Zustand
  let tab = "uebersicht";
  let speedDragging = false;
  let mpwhDragging = false;
  let selectedGood = null;
  const pendingNode = {};      // Rechner -> gewählter Platz (bleibt beim Neuzeichnen erhalten)

  const na = (what) => `<div class="na">${esc(what || "Noch nicht verfügbar.")} Der Master liefert diese Angabe noch nicht.</div>`;
  const has = (k) => S && S[k] !== undefined && S[k] !== null;

  function phase() {
    if (!S) return null;
    return S.phase || (S.running ? "running" : "paused");
  }

  // --- Aktionen ----------------------------------------------------------------
  async function act(fn, okText) {
    try { await fn(); if (okText) VC.toast(okText, "ok"); await refresh(); }
    catch (e) { VC.toast(e.message || String(e), "error"); }
  }

  const actions = {
    async start() {
      const p = phase();
      if (p === "lobby") {
        await act(async () => {
          try { await VC.post("/api/sim/start"); }
          catch (e) { if (e.status === 404) await VC.post("/api/world/start"); else throw e; }
        }, "Simulation gestartet");
      } else {
        await act(() => VC.post("/api/world/start"), "Welt läuft");
      }
    },
    pause: () => act(() => VC.post("/api/world/pause"), "Welt angehalten"),
    step: () => act(() => VC.post("/api/world/step")),
    async stop() {
      const ok = await VC.confirmDialog({
        title: "Simulation beenden?", danger: true, phrase: "BEENDEN", confirmLabel: "Beenden und Clients löschen",
        text: `<p>Alle Clients schicken ihre Daten zum Master, <strong>löschen danach alles bei sich</strong> und fahren herunter.
               Clients, die nicht antworten, erscheinen als Warnung.</p><p>Das lässt sich nicht rückgängig machen.</p>`,
      });
      if (ok) await act(() => VC.post("/api/sim/stop"), "Beenden eingeleitet");
    },
  };

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-act]");
    if (b && actions[b.dataset.act]) { actions[b.dataset.act](); return; }
    const sp = ev.target.closest("[data-speed]");
    if (sp) act(() => VC.post("/api/world/speed", { ticks_per_second: Number(sp.dataset.speed) }));
  });

  const speed = $("speed");
  speed.addEventListener("input", () => { speedDragging = true; $("speed-label").textContent = speed.value; });
  speed.addEventListener("change", async () => {
    speedDragging = false;
    await act(() => VC.post("/api/world/speed", { ticks_per_second: Number(speed.value) }));
  });

  // Weltgeschwindigkeit (Echtminuten je Weltstunde) live setzen; Fehler stehen unter dem Regler
  const mpwh = $("mpwh");
  mpwh.addEventListener("input", () => { mpwhDragging = true; $("mpwh-label").textContent = VC.dec(Number(mpwh.value)); });
  mpwh.addEventListener("change", async () => {
    mpwhDragging = false;
    const err = $("mpwh-error");
    err.textContent = "";
    try {
      const r = await VC.post("/api/sim/speed", { minutes_per_world_hour: Number(mpwh.value) });
      VC.toast(`Weltgeschwindigkeit: ${VC.dec(r.minutes_per_world_hour)} Echtminuten je Weltstunde`, "ok");
      await refresh();
    } catch (e) {
      err.textContent = `Weltgeschwindigkeit nicht gesetzt: ${e.message || e}`;
      VC.toast(e.message || String(e), "error");
    }
  });

  // Knoten (Pause, Weiter, Zurücksetzen)
  $("nodes").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-node]");
    if (!btn) return;
    const { node, cmd } = btn.dataset;
    if (cmd === "reset") {
      const ok = await VC.confirmDialog({ title: `Knoten ${node} zurücksetzen?`, danger: true, confirmLabel: "Zurücksetzen",
        text: `<p>Der Knoten <strong>${esc(node)}</strong> beginnt bei null (Gedächtnis und Zustand dieses Knotens gehen verloren).</p>` });
      if (!ok) return;
    }
    act(() => VC.post(`/api/nodes/${encodeURIComponent(node)}/${cmd}`));
  });

  // Ereignisse
  $("event-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const kind = $("event-kind").value;
    if (!kind) return;
    const dur = parseInt($("event-duration").value, 10);
    act(() => VC.post("/api/events", dur > 0 ? { kind, duration: dur } : { kind }), "Ereignis ausgelöst");
  });
  $("event-kind").addEventListener("change", showEventDesc);
  function showEventDesc() {
    const t = (S?.events?.types || []).find((x) => x.id === $("event-kind").value);
    $("event-desc").textContent = t ? `${t.description} (Standarddauer ${t.duration} Ticks)` : "";
  }

  // Spielstände
  $("save-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const name = $("save-name").value.trim();
    if (!name) return;
    act(async () => { await VC.post("/api/saves", { name }); $("save-name").value = ""; }, "Spielstand gespeichert");
  });
  $("saves").addEventListener("click", async (ev) => {
    const b = ev.target.closest("button[data-save]");
    if (!b) return;
    const sv = (S.saves || []).find((x) => String(x.id) === b.dataset.save);
    if (!sv) return;
    if (b.dataset.do === "load") {
      const ok = await VC.confirmDialog({ title: `Spielstand „${sv.name}“ laden?`, danger: true, confirmLabel: "Laden",
        text: `<p>Die Welt springt zurück auf Tick ${esc(sv.tick)}. <strong>Alles, was seitdem passiert ist, geht verloren.</strong>
               Die Clients laden ihren Stand neu.</p>` });
      if (ok) act(() => VC.post(`/api/saves/${encodeURIComponent(sv.id)}/load`), "Spielstand wird geladen");
    } else {
      const ok = await VC.confirmDialog({ title: `Spielstand „${sv.name}“ löschen?`, danger: true, confirmLabel: "Löschen",
        text: `<p>Dieser Spielstand wird endgültig gelöscht.</p>` });
      if (ok) act(() => VC.del(`/api/saves/${encodeURIComponent(sv.id)}`), "Spielstand gelöscht");
    }
  });

  // Warnungen
  async function dismiss(id) { await VC.post(`/api/warnings/${encodeURIComponent(id)}/dismiss`); }
  $("warnings").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-dismiss]");
    if (b) act(() => dismiss(b.dataset.dismiss));
  });
  $("ov-warnings").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-dismiss]");
    if (b) act(() => dismiss(b.dataset.dismiss));
  });
  $("warn-clear").addEventListener("click", () => act(async () => {
    for (const w of S.warnings || []) await dismiss(w.id);
  }));
  $("warn-btn").addEventListener("click", () => selectTab("warnungen", true));

  // Rechner
  function machineId(m) { return m.machine || m.mac; }
  function machineName(m) { return m.hostname || m.mac || m.machine; }
  function machineStatus(m) {
    if (m.status === "waiting" && m.rejected) return "rejected";   // abgelehnt: wartet ohne Rolle weiter
    if (m.status) return m.status;
    if (!m.node) return "waiting";
    return m.online ? "online" : "offline";
  }
  const STATUS_TXT = { waiting: "wartet", rejected: "abgelehnt", approved: "freigegeben", online: "online", offline: "offline" };

  $("panel-rechner").addEventListener("change", (ev) => {
    const sel = ev.target.closest("select[data-machine]");
    if (sel) pendingNode[sel.dataset.machine] = sel.value;
  });
  $("panel-rechner").addEventListener("click", async (ev) => {
    const b = ev.target.closest("button[data-m]");
    if (!b) return;
    const id = b.dataset.machine;
    const m = (S.machines || []).find((x) => machineId(x) === id);
    if (!m) return;
    const name = machineName(m);
    const val = pendingNode[id] ?? "";
    if (b.dataset.m === "approve") {
      act(() => VC.post(`/api/machines/${encodeURIComponent(id)}/approve`, val ? { node: val } : {}), `${name} freigegeben`);
    } else if (b.dataset.m === "reject") {
      const ok = await VC.confirmDialog({ title: `Rechner ${name} ablehnen?`, confirmLabel: "Ablehnen", danger: true,
        text: `<p>Der Rechner bekommt keinen Platz. Er bleibt als „abgelehnt“ in der Liste und lässt sich später doch noch freigeben.</p>` });
      if (ok) act(() => VC.post(`/api/machines/${encodeURIComponent(id)}/reject`), `${name} abgelehnt`);
    } else if (b.dataset.m === "assign") {
      const target = val === "__none" ? null : val;
      if (val === "" ) { VC.toast("Bitte erst einen Platz wählen.", "error"); return; }
      const ok = await VC.confirmDialog({ title: `Rechner ${name} umsetzen?`, danger: true, confirmLabel: "Umsetzen",
        text: target
          ? `<p>${esc(name)} wechselt auf den Platz <strong>${esc(target)}</strong>. Seine bisherige Rolle ruht, bis ein anderer Rechner sie übernimmt; der Client lädt den Stand vom Master neu.</p>`
          : `<p>${esc(name)} gibt seinen Platz <strong>${esc(m.node || "")}</strong> frei und wartet danach auf eine neue Zuteilung.</p>` });
      if (ok) { delete pendingNode[id]; act(() => VC.post(`/api/machines/${encodeURIComponent(id)}/assign`, { node: target }), "Rechner umgesetzt"); }
    }
  });

  // Markt: Zeile wählen
  function pickGood(tr) { if (tr) { selectedGood = tr.dataset.good; renderMarket(); } }
  $("market").addEventListener("click", (ev) => pickGood(ev.target.closest("tr[data-good]")));
  $("market").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pickGood(ev.target.closest("tr[data-good]")); }
  });

  // --- Reiter ------------------------------------------------------------------
  function selectTab(name, focus) {
    if (!TABS.includes(name)) name = "uebersicht";
    tab = name;
    TABS.forEach((t) => {
      const on = t === name;
      const b = $("tab-" + t);
      b.setAttribute("aria-selected", on);
      b.tabIndex = on ? 0 : -1;
      $("panel-" + t).hidden = !on;
    });
    if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
    if (focus) $("tab-" + name).focus();
    $("tab-" + name).scrollIntoView({ block: "nearest", inline: "nearest" });
    if (S) render();
    if (name === "logs") pollLogs();
  }
  $("tabs").addEventListener("click", (ev) => { const b = ev.target.closest("[data-tab]"); if (b) selectTab(b.dataset.tab); });
  VC.tabKeys($("tabs"), (b) => selectTab(b.dataset.tab));
  window.addEventListener("hashchange", () => selectTab(location.hash.slice(1)));

  // --- Darstellung: Kopf ---------------------------------------------------------
  function renderHeader() {
    VC.setText($("simtime"), VC.simTime(S.sim_time));
    VC.setText($("tick"), `Tick ${S.tick}`);
    const p = phase();
    const ph = $("phase");
    ph.className = "badge " + p;
    VC.setText(ph, PHASES[p] || p);
    const n = has("warnings") ? S.warnings.length : null;
    const wn = $("warn-n");
    VC.setText(wn, n === null ? "?" : String(n));
    wn.className = "n" + (n ? "" : " zero");
    $("warn-btn").setAttribute("aria-label", n === null ? "Warnungen, noch nicht verfügbar" : `${n} Warnungen, zu den Warnungen`);
    const tn = $("n-warnungen"); tn.hidden = !n; tn.textContent = n || "";
    const nCases = (S.insolvency?.vacant || []).length + Object.keys(S.insolvency?.distress || {}).length;
    const gn = $("n-gericht"); gn.hidden = !nCases; gn.textContent = nCases || "";
    const waiting = (S.machines || []).filter((m) => machineStatus(m) === "waiting").length;
    const rn = $("n-rechner"); rn.hidden = !waiting; rn.textContent = waiting || "";
    $("btn-start").disabled = ["running", "ending", "ended"].includes(p);
    $("btn-pause").disabled = p !== "running";
    $("btn-stop").disabled = ["ending", "ended"].includes(p);
    $("btn-start").textContent = p === "paused" ? "▶ Weiter" : "▶ Start";
    if (!speedDragging && document.activeElement !== speed) {
      speed.value = S.ticks_per_second;
      VC.setText($("speed-label"), VC.dec(S.ticks_per_second));
    }
  }

  // --- Übersicht -----------------------------------------------------------------
  function kpi(label, value, sub, cls) {
    return `<div class="kpi ${cls || ""}"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div>` +
           `<div class="sub">${esc(sub || "")}</div></div>`;
  }

  function checkpointHtml(compact) {
    const c = S.checkpoint;
    if (!c) return na("Sicherungsstand");
    let h = `<div class="kv"><span>Letzter Stichtag</span><b>${c.last_tick === null || c.last_tick === undefined ? "noch keiner" : "Tick " + VC.num(c.last_tick)}</b></div>`;
    h += `<div class="kv"><span>Gesichert</span><b>${c.last_time ? `${esc(VC.dateTime(c.last_time))} (${esc(VC.agoTs(c.last_time))})` : "–"}</b></div>`;
    h += `<div class="kv"><span>Rhythmus</span><b>alle ${esc(c.interval_minutes ?? "?")} Minuten</b></div>`;
    const pend = Array.isArray(c.pending) ? c.pending : (c.pending ? [true] : []);
    h += `<div class="kv"><span>Läuft gerade</span><b>${pend.length ? `<span class="badge warn">ja, es fehlen: ${esc(pend.filter((x) => x !== true).join(", ") || "Clients")}</span>` : "nein"}</b></div>`;
    return h;
  }

  function renderOverview() {
    const m = S.money, cur = S.currency, p = phase();
    const ledgerOk = m.total === 0 && !m.problems.length;
    const ms = S.machines;
    const online = ms ? ms.filter((x) => machineStatus(x) === "online").length : null;
    const waiting = ms ? ms.filter((x) => machineStatus(x) === "waiting").length : 0;
    VC.setHtml($("ov-kpis"),
      kpi("Phase", PHASES[p] || p, S.name) +
      kpi("Weltzeit", VC.simTime(S.sim_time), `Tick ${VC.num(S.tick)}`) +
      kpi("Tempo", `${VC.dec(S.ticks_per_second)} Ticks/s`, S.running ? "läuft" : "steht") +
      kpi("Rechner online", ms ? `${online} / ${ms.length}` : "–", ms ? (waiting ? `${waiting} warten auf Freigabe` : "keiner wartet") : "noch nicht verfügbar", waiting ? "alert" : "") +
      kpi("Geld im Umlauf", VC.moneyShort(m.circulation, cur), "ohne Zentralbank und Staat") +
      kpi("Ledger-Prüfung", ledgerOk ? "in Ordnung" : "FEHLER", ledgerOk ? "Summe aller Salden ist 0" : `${m.problems.length} Problem(e)`, ledgerOk ? "" : "alert"));

    if (S.think?.minutes_per_world_hour && !mpwhDragging && document.activeElement !== mpwh) {
      $("mpwh").value = S.think.minutes_per_world_hour; VC.setText($("mpwh-label"), VC.dec(S.think.minutes_per_world_hour));
    }
    $("speed-hint").textContent = S.minutes_per_tick
      ? `1 Tick = ${S.minutes_per_tick} Weltminuten. Eine Weltstunde dauert so ${VC.dec((60 / S.minutes_per_tick) / S.ticks_per_second)} Sekunden.` : "";

    // Geldkreislauf
    const firms = S.firms.reduce((s, f) => s + f.balance, 0);
    const hh = S.cities.reduce((s, c) => s + c.households.balance, 0);
    const tr = S.cities.reduce((s, c) => s + c.treasury, 0);
    const total = Math.max(1, firms + hh + tr);
    const seg = [["Firmen", firms, "var(--c1)"], ["Haushalte", hh, "var(--c3)"], ["Stadtkassen", tr, "var(--c2)"]];
    let h = m.system.map((s) => `<div class="kv"><span>${esc(s.name)}</span><b>${VC.money(s.balance, cur)}</b></div>`).join("");
    h += `<div class="kv"><span>Im Umlauf</span><b>${VC.money(m.circulation, cur)}</b></div>`;
    h += `<div class="segbar" role="img" aria-label="Verteilung des Geldes" style="margin:.6rem 0 .3rem">` +
         seg.map((s) => `<span style="width:${(s[1] / total) * 100}%;background:${s[2]}"></span>`).join("") + `</div>`;
    h += `<div class="legend">${seg.map((s) => `<span><span class="sw" style="background:${s[2]}"></span>${s[0]} ${VC.moneyShort(s[1], cur)}</span>`).join("")}</div>`;
    h += `<div class="kv" style="margin-top:.6rem"><span>Ledger-Prüfung</span><b class="${ledgerOk ? "good" : "bad"}">${ledgerOk ? "✔ in Ordnung" : "✘ FEHLER"}</b></div>`;
    if (m.problems.length) h += `<ul class="list bad small">${m.problems.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
    VC.setHtml($("money"), h);

    VC.setHtml($("ov-checkpoint"), checkpointHtml(true));

    const w = S.warnings;
    VC.setHtml($("ov-warnings"), !w ? na("Warnungen") : w.length
      ? `<ul class="list">${w.slice(0, 3).map(warningItem).join("")}</ul>` + (w.length > 3 ? `<p class="muted small">… und ${w.length - 3} weitere</p>` : "")
      : `<p class="empty">Keine Warnungen. ✔</p>`);

    VC.setHtml($("nodes"), S.nodes.map((n) => `
      <li><div class="node-row">
        <span class="dot ${n.paused ? "paused" : n.online ? "on" : "off"}" title="${n.paused ? "angehalten" : n.online ? "online" : "offline"}"></span>
        <b>${esc(n.id)}</b> <span class="muted small">${esc(n.role)} · ${n.last_seen === null ? "nie gesehen" : VC.ago(n.last_seen)}</span>
        <span class="actions">${n.paused
          ? `<button type="button" class="btn sm" data-node="${esc(n.id)}" data-cmd="resume" data-fk="n-${esc(n.id)}-r">weiter</button>`
          : `<button type="button" class="btn sm" data-node="${esc(n.id)}" data-cmd="pause" data-fk="n-${esc(n.id)}-p">anhalten</button>`}
          <button type="button" class="btn sm danger" data-node="${esc(n.id)}" data-cmd="reset" data-fk="n-${esc(n.id)}-x">zurücksetzen</button></span></div>
        ${n.agents.length ? `<div class="small muted">${n.agents.map(esc).join(", ")}</div>` : ""}</li>`).join(""));
  }

  function warningItem(w) {
    return `<li><div class="node-row"><span class="badge ${esc(w.level === "warn" ? "warn" : w.level)}">${esc({ info: "Info", warn: "Warnung", error: "Fehler" }[w.level] || w.level)}</span>
      <span>${esc(w.text)}</span></div>
      <div class="node-row small muted" style="margin-top:.2rem">${w.node ? `<span>${esc(w.node)}</span>` : ""}<span>${esc(VC.dateTime(w.ts))} (${esc(VC.agoTs(w.ts))})</span>
        <span class="actions"><button type="button" class="btn sm" data-dismiss="${esc(w.id)}" data-fk="w-${esc(w.id)}">Wegklicken</button></span></div></li>`;
  }

  // --- Rechner ---------------------------------------------------------------------
  function hwText(hw) {
    hw = hw || {};
    return [hw.cpu, hw.cores ? `${hw.cores} Kerne` : "", hw.ram_gb ? `${hw.ram_gb} GB RAM` : "", hw.gpu ? `GPU: ${hw.gpu}` : ""].filter(Boolean).join(" · ") || "–";
  }
  // Denkbudget: LLM-Entscheidungen je Weltstunde (gleiche Formel wie common/thinkbudget.decisions_per_world_hour)
  function budgetOf(hw) {
    const t = S.think || {};
    if (t.budget_per_hour > 0) return t.budget_per_hour;
    const tps = (hw || {}).tokens_per_s;
    if (!tps || !(t.minutes_per_world_hour > 0)) return null;
    return Math.floor(t.minutes_per_world_hour * 60 * 0.8 * tps / 120);
  }
  function measureText(hw) {
    hw = hw || {};
    const bits = [hw.tokens_per_s ? `${VC.dec(hw.tokens_per_s)} Token/s` : "", hw.ram_free_gb !== undefined ? `${VC.dec(hw.ram_free_gb)} GB frei` : ""].filter(Boolean);
    return bits.length ? bits.join(" · ") + (hw.bench_source ? ` (${hw.bench_source})` : "") : "keine Messung";
  }

  function renderThink() {
    const ms = (S.machines || []).filter((m) => !["waiting", "rejected"].includes(machineStatus(m)));
    const t = S.think || {};
    const known = ms.map((m) => budgetOf(m.hardware)).filter((b) => b !== null);
    const sum = known.reduce((a, b) => a + b, 0);
    const tps = ms.reduce((a, m) => a + ((m.hardware || {}).tokens_per_s || 0), 0);
    VC.setHtml($("think-kpis"),
      kpi("Rechner mit Rolle", String(ms.length), `${(S.machines || []).length - ms.length} warten`) +
      kpi("Rechenleistung", tps ? `${VC.dec(tps)} Token/s` : "–", "Summe der Messwerte") +
      kpi("Denkbudget", known.length ? `${VC.num(sum)} / Weltstunde` : "–", known.length ? "LLM-Entscheidungen aller Rechner" : "noch keine Messwerte") +
      kpi("Weltstunde", t.minutes_per_world_hour ? `${VC.dec(t.minutes_per_world_hour)} min` : "–", "Echtzeit je Weltstunde"));
    $("think-hint").textContent = t.budget_per_hour > 0
      ? `Festes Budget aus der Konfiguration: ${t.budget_per_hour} Entscheidungen je Weltstunde und Rechner.`
      : "Aus der Messung abgeleitet: Token/s × Echtzeit je Weltstunde × 80 % Auslastung ÷ 120 Token je Entscheidung. Wichtiges (Chat mit Menschen) wird zuerst gedacht, der Alltag läuft per Regeln.";
  }

  function renderMachines() {
    renderThink();
    if (!has("machines")) {
      VC.setHtml($("queue"), na("Rechnerliste")); VC.setHtml($("machines"), "");
      return;
    }
    const ms = S.machines;
    const free = S.free_slots || [];
    const queue = ["waiting", "rejected"];
    const waiting = ms.filter((m) => machineStatus(m) === "waiting").concat(ms.filter((m) => machineStatus(m) === "rejected"));
    const rest = ms.filter((m) => !queue.includes(machineStatus(m)));
    const opts = (cur, none) => [`<option value="">${none}</option>`]
      .concat(free.map((n) => `<option value="${esc(n)}" ${n === cur ? "selected" : ""}>${esc(n)}</option>`)).join("");

    VC.setHtml($("queue"), waiting.length ? `<div class="grid">${waiting.map((m) => {
      const id = esc(machineId(m));
      return `<div class="entity"><div class="entity-head"><span class="badge ${m.rejected ? "bad" : "waiting"}">${m.rejected ? "abgelehnt" : "wartet"}</span> ${esc(machineName(m))}
          <span class="muted">${esc(VC.ago(m.seen))}</span></div>
        <div class="small muted mono">${esc(m.mac || m.machine)}</div>
        <p class="small">${esc(hwText(m.hardware))}</p>
        <p class="small muted">Messung: ${esc(measureText(m.hardware))}${budgetOf(m.hardware) !== null ? ` · Denkbudget ${VC.num(budgetOf(m.hardware))}/Weltstunde` : ""}</p>
        <label class="field">Platz zuteilen
          <select data-machine="${id}" data-fk="q-${id}-sel">${opts(pendingNode[machineId(m)], "nächster freier Platz")}</select></label>
        <div class="row" style="margin-top:.6rem">
          <button type="button" class="btn good" data-m="approve" data-machine="${id}" data-fk="q-${id}-a">Freigeben</button>
          ${m.rejected ? "" : `<button type="button" class="btn danger" data-m="reject" data-machine="${id}" data-fk="q-${id}-r">Ablehnen</button>`}</div></div>`;
    }).join("")}</div>` : `<p class="empty">Kein neuer Rechner wartet auf Freigabe.</p>`);

    VC.setHtml($("machines"), rest.length ? `<table class="table stack-sm"><thead><tr>
      <th>Rechner</th><th>Hardware</th><th>Messwerte</th><th>Status</th><th>Platz und Rolle</th><th>Zuletzt gesehen</th><th>Sicherung</th><th>Umsetzen</th></tr></thead><tbody>` +
      rest.map((m) => {
        const id = esc(machineId(m)), st = machineStatus(m);
        const choice = pendingNode[machineId(m)] ?? "";
        const o = [`<option value="">– wählen –</option>`]
          .concat(free.map((n) => `<option value="${esc(n)}" ${n === choice ? "selected" : ""}>${esc(n)}</option>`))
          .concat([`<option value="__none" ${choice === "__none" ? "selected" : ""}>Platz freigeben</option>`]).join("");
        const cp = m.checkpoint_tick === null || m.checkpoint_tick === undefined ? "–"
          : `Tick ${VC.num(m.checkpoint_tick)}${m.checkpoint_age !== undefined && m.checkpoint_age !== null ? ` (${VC.ago(m.checkpoint_age)})` : ""}`;
        return `<tr><td data-label="Rechner"><strong>${esc(machineName(m))}</strong><div class="small muted mono">${esc(m.mac || m.machine)}</div></td>
          <td data-label="Hardware" class="small">${esc(hwText(m.hardware))}</td>
          <td data-label="Messwerte" class="small">${esc(measureText(m.hardware))}${budgetOf(m.hardware) !== null ? `<div class="muted">Denkbudget ${VC.num(budgetOf(m.hardware))}/Weltstunde</div>` : ""}</td>
          <td data-label="Status"><span class="badge ${esc(st)}">${esc(STATUS_TXT[st] || st)}</span></td>
          <td data-label="Platz">${esc(m.node || "–")} <span class="muted small">${esc(m.role || "")}</span></td>
          <td data-label="Zuletzt gesehen" class="nowrap">${esc(VC.ago(m.seen))}</td>
          <td data-label="Sicherung" class="small">${esc(cp)}</td>
          <td class="actions"><div class="row" style="flex-wrap:nowrap"><select data-machine="${id}" data-fk="m-${id}-sel" aria-label="Platz für ${esc(machineName(m))}">${o}</select>
            <button type="button" class="btn sm" data-m="assign" data-machine="${id}" data-fk="m-${id}-b">Umsetzen</button></div></td></tr>`;
      }).join("") + `</tbody></table>` : `<p class="empty">Noch kein Rechner zugeteilt.</p>`);
  }

  // --- Firmen und Städte ----------------------------------------------------------
  function dot(e) { return `<span class="dot ${e.paused ? "paused" : e.online ? "on" : "off"}" title="${e.paused ? "angehalten" : e.online ? "online" : "offline"}"></span>`; }
  function goodName(id) { return S.market.find((g) => g.id === id)?.name || id; }
  function chips(h) {
    const items = Object.entries(h || {});
    return items.length ? items.map(([g, q]) => `<span class="chip">${esc(goodName(g))} ${VC.num(q)}</span>`).join("") : `<span class="muted small">Lager leer</span>`;
  }

  function renderFirms() {
    const cur = S.currency;
    VC.setHtml($("firms"), S.firms.map((f) => {
      const st = f.status || {}, lab = f.labor;
      return `<a class="entity" href="/firma/${esc(f.id)}" aria-label="${esc(f.name)}, Kiosk-Ansicht öffnen">
        <div class="entity-head">${dot(f)}${esc(f.name)}<span class="muted">${esc(f.node)}</span></div>
        <div class="kv"><span>Konto</span><b>${VC.money(f.balance, cur)}</b></div>
        <div class="kv"><span>Gewinn, 24 Ticks</span><b class="${(st.profit_day || 0) < 0 ? "bad" : "good"}">${st.profit_day === undefined ? "–" : VC.money(st.profit_day, cur)}</b></div>
        <div class="kv"><span>Auslastung</span><b>${st.utilization === undefined ? "–" : VC.pct(st.utilization)}</b></div>
        <div class="kv"><span>Beschäftigte / Stellen</span><b>${lab ? `${lab.employees} / ${lab.slots}` : "–"}</b></div>
        <div class="kv"><span>Arbeit frei</span><b>${f.labor_left} / ${f.labor_capacity}</b></div>
        <div>${chips(f.holdings)}</div></a>`;
    }).join("") || `<p class="empty">Keine Firmen konfiguriert.</p>`);

    VC.setHtml($("cities"), S.cities.map((c) => {
      const stats = (c.status || {}).stats;
      return `<a class="entity" href="/stadt/${esc(c.id)}" aria-label="${esc(c.name)}, Kiosk-Ansicht öffnen">
        <div class="entity-head">${dot(c)}${esc(c.name)}<span class="muted">${VC.num(c.citizens)} Bürger</span></div>
        <div class="kv"><span>Haushalte</span><b>${VC.money(c.households.balance, cur)}</b></div>
        <div class="kv"><span>Stadtkasse</span><b>${VC.money(c.treasury, cur)}</b></div>
        <div class="kv"><span>Stimmung</span><b>${stats ? `${Math.round(stats.mood)} / 100` : "–"}</b></div>
        <div class="kv"><span>In Arbeit</span><b>${stats ? VC.num(stats.employed) : "–"}</b></div>
        <div>${chips(c.households.holdings)}</div></a>`;
    }).join("") || `<p class="empty">Keine Städte konfiguriert.</p>`);

    VC.setHtml($("ideas"), S.ideas.map((i) => `
      <li><span class="${i.accepted ? "good" : "bad"}">${i.accepted ? "✔ angenommen" : "✘ abgelehnt"}</span>
        <b>${esc(i.title)}</b> <span class="muted small">${esc(i.account)}, Tick ${i.tick}</span>
        <div class="small muted">${esc(i.reason)}${i.cost ? ` – ${VC.money(i.cost, cur)}` : ""}</div></li>`).join("") || `<li class="empty">Noch keine Ideen.</li>`);
  }

  // --- Markt -------------------------------------------------------------------------
  function worldLabel(tick, long) {
    const d = VC.tickDate(S.sim_time, S.tick, tick, S.minutes_per_tick || 60);
    return long ? `${VC.shortTime(d)} (${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}.)` : VC.shortTime(d);
  }

  function renderMarket() {
    const df = S.events?.demand_factors || {};
    const cur = S.currency;
    if (!selectedGood || !S.market.some((g) => g.id === selectedGood)) selectedGood = S.market[0]?.id;
    VC.setHtml($("market"), S.market.map((g) => {
      const dev = g.last_price - g.base_price;
      const cls = g.last_price > g.base_price * 1.05 ? "up" : g.last_price < g.base_price * 0.95 ? "down" : "";
      const f = df[g.id] ?? 1;
      const ph = (g.history || []).map((h) => h[1]);
      return `<tr data-good="${esc(g.id)}" class="${g.id === selectedGood ? "sel" : ""}" tabindex="0" role="button" aria-pressed="${g.id === selectedGood}" data-fk="g-${esc(g.id)}">
        <td><strong>${esc(g.name)}</strong> <span class="muted small">/${esc(g.unit)}</span></td>
        <td class="num"><span class="${cls}">${dev > 0 ? "▲" : dev < 0 ? "▼" : "●"} ${VC.money(g.last_price, cur)}</span></td>
        <td class="num muted">${VC.money(g.base_price, cur)}</td>
        <td class="num">${g.best_bid === null ? "–" : `${VC.money(g.best_bid, cur)} <span class="muted small">(${VC.num(g.bid_qty)})</span>`}</td>
        <td class="num">${g.best_ask === null ? "–" : `${VC.money(g.best_ask, cur)} <span class="muted small">(${VC.num(g.ask_qty)})</span>`}</td>
        <td class="num">${VC.num(g.volume)}</td>
        <td class="num">${f === 1 ? "–" : `<span class="${f > 1 ? "up" : "down"}">×${VC.dec(f)}</span>`}</td>
        <td style="width:9rem;color:var(--accent)">${VC.sparkSvg(ph, 120, 26)}</td></tr>`;
    }).join(""));

    const g = S.market.find((x) => x.id === selectedGood);
    if (!g) return;
    VC.setText($("good-title"), `Verlauf: ${g.name}`);
    const hist = g.history || [];
    const ticks = hist.map((h) => h[0]);
    const fx = (i, long) => worldLabel(ticks[i], long);
    VC.lineChart($("good-chart"), { label: `Preis ${g.name}`, x: ticks, series: [{ name: g.name, values: hist.map((h) => h[1]) }],
      ref: { value: g.base_price, label: "Richtwert" }, fmtX: fx, fmtY: VC.axisMoney, fmtTip: (v) => VC.money(v, cur), area: true });
    VC.lineChart($("good-vol"), { label: `Umsatz ${g.name}`, x: ticks, height: 130, zero: true,
      series: [{ name: "Menge", values: hist.map((h) => h[2]), color: "var(--c3)", dash: "" }],
      fmtX: fx, fmtY: (v) => VC.num(v), fmtTip: (v) => `${VC.num(v)} ${g.unit}` });
  }

  // --- Arbeitsmarkt -----------------------------------------------------------------
  function renderLabor() {
    const lb = S.labor;
    if (!lb) { VC.setHtml($("labor-kpis"), na("Arbeitsmarkt")); VC.setHtml($("labor-table"), ""); return; }
    const cur = S.currency;
    VC.setHtml($("labor-kpis"),
      kpi("In Arbeit", `${VC.num(lb.employed)} / ${VC.num(lb.citizens)}`, "Bürger") +
      kpi("Arbeitslosigkeit", VC.pct(lb.unemployment), "") +
      kpi("Tageslohn Ø", VC.money((lb.avg_wage || 0) * 8, cur), "je Beschäftigtem") +
      kpi("Offene Stellen", VC.num(lb.openings), "") +
      kpi("Eingestellt", VC.num(lb.hired), `entlassen ${VC.num(lb.fired)}, gekündigt ${VC.num(lb.quit)}`) +
      kpi("Lohn nicht gezahlt", VC.num(lb.unpaid), "Fälle", lb.unpaid ? "alert" : ""));
    VC.setHtml($("labor-table"), `<table class="table stack-sm"><thead><tr><th>Firma</th><th class="num">Beschäftigte</th><th class="num">Stellen</th>
      <th class="num">Gebotener Lohn / Tag</th><th class="num">Ø Lohn / Tag</th><th class="num">Bewerber am Markt</th></tr></thead><tbody>` +
      S.firms.map((f) => { const l = f.labor;
        return `<tr><td data-label="Firma"><a href="/firma/${esc(f.id)}">${esc(f.name)}</a></td>
          <td class="num" data-label="Beschäftigte">${l ? l.employees : "–"}</td><td class="num" data-label="Stellen">${l ? l.slots : "–"}</td>
          <td class="num" data-label="Gebotener Lohn / Tag">${l && l.wage ? VC.money(l.wage * 8, cur) : "–"}</td>
          <td class="num" data-label="Ø Lohn / Tag">${l && l.avg_wage ? VC.money(l.avg_wage * 8, cur) : "–"}</td>
          <td class="num" data-label="Bewerber">${l ? l.applicants : "–"}</td></tr>`; }).join("") + `</tbody></table>`);
  }

  // --- Ereignisse -------------------------------------------------------------------
  function renderEvents() {
    const ev = S.events;
    if (!ev) { VC.setHtml($("events-active"), na("Ereignisse")); return; }
    const sel = $("event-kind");
    const sig = ev.types.map((t) => t.id).join("|");
    if (sel._sig !== sig) {
      sel._sig = sig;
      sel.innerHTML = ev.types.map((t) => `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("");
      showEventDesc();
    }
    VC.setHtml($("events-active"), ev.active.map((e) =>
      `<li><b>${esc(e.title)}</b> <span class="muted small">bis Tick ${e.end_tick} (noch ${Math.max(0, e.end_tick - S.tick)})</span>` +
      (e.notes || []).map((n) => `<div class="small muted">${esc(n)}</div>`).join("") + `</li>`).join("") || `<li class="empty">Kein Ereignis aktiv.</li>`);
    VC.setHtml($("events-recent"), ev.recent.map((e) =>
      `<li><b>${esc(e.title)}</b> <span class="muted small">Tick ${e.start_tick} bis ${e.end_tick}</span><div class="small muted">${esc(e.description)}</div></li>`).join("")
      || `<li class="empty">Noch keine Ereignisse.</li>`);
  }


  // --- Vermögen (/api/wealth) ----------------------------------------------------------
  let wealthAt = 0, wealthBusy = false;
  function wealthTable(rows, cols) {
    return rows.length ? `<table class="table stack-sm"><thead><tr><th class="num">#</th>${cols.map((c) => `<th${c.num ? ' class="num"' : ""}>${esc(c.h)}</th>`).join("")}</tr></thead><tbody>` +
      rows.map((r, i) => `<tr><td class="num" data-label="Rang">${i + 1}</td>${cols.map((c) => `<td${c.num ? ' class="num"' : ""} data-label="${esc(c.h)}">${c.f(r)}</td>`).join("")}</tr>`).join("") + `</tbody></table>`
      : `<p class="empty">Noch keine Daten.</p>`;
  }
  async function renderWealth() {
    const sel = $("wealth-city");
    if (sel.options.length !== S.cities.length + 1) {
      const cur = sel.value;
      sel.innerHTML = `<option value="">alle Städte</option>` + S.cities.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("");
      sel.value = cur;
    }
    if (wealthBusy || Date.now() - wealthAt < 3000) return;
    wealthBusy = true;
    try {
      const q = `top=${encodeURIComponent($("wealth-top").value)}` + (sel.value ? `&city=${encodeURIComponent(sel.value)}` : "");
      const w = await VC.getJSON(`/api/wealth?${q}`);
      wealthAt = Date.now();
      const cur = S.currency;
      VC.setHtml($("wealth-kpis"),
        kpi("Vermögen der Bürger", VC.moneyShort(w.total, cur), "Haushaltskonten und Taschen") +
        kpi("Familien", VC.num(w.households), `${VC.num(w.persons)} Personen`) +
        kpi("Auf Haushaltskonten", VC.moneyShort(w.in_household_accounts, cur), "") +
        kpi("In den Taschen", VC.moneyShort(w.in_pockets, cur), "") +
        kpi("Ø je Familie", w.households ? VC.moneyShort(Math.round(w.total / w.households), cur) : "–", ""));
      const city = (id) => S.cities.find((c) => id.startsWith(c.id + ":"))?.name || "";
      VC.setHtml($("wealth-families"), wealthTable(w.richest_families, [
        { h: "Familie", f: (r) => `<strong>${esc(r.name || r.id)}</strong> <span class="muted small">${esc(city(r.id))}</span>` },
        { h: "Mitglieder", num: true, f: (r) => VC.num(r.members) },
        { h: "Vermögen", num: true, f: (r) => VC.money(r.total, cur) }]));
      VC.setHtml($("wealth-persons"), wealthTable(w.richest_persons, [
        { h: "Person", f: (r) => `<strong>${esc(r.name)}</strong> <span class="muted small">${esc(city(r.id))}</span>` },
        { h: "Vermögen", num: true, f: (r) => VC.money(r.balance, cur) }]));
    } catch (e) { VC.setHtml($("wealth-kpis"), na("Vermögensübersicht")); }
    finally { wealthBusy = false; }
  }
  $("wealth-city").addEventListener("change", () => { wealthAt = 0; renderWealth(); });
  $("wealth-top").addEventListener("change", () => { wealthAt = 0; renderWealth(); });

  // --- Katalog und Patente ---------------------------------------------------------------
  let matKey = "", matBusy = false, matTimer = null;
  function firmName(id) { return S.firms.find((f) => f.id === id)?.name || id; }
  function renderCatalog() {
    const cur = S.currency, cat = S.catalog, pats = S.patents;
    VC.setHtml($("cat-kpis"), cat
      ? kpi("Materialien", VC.num(cat.materials), `${VC.num(cat.active)} im Spiel, ${VC.num(cat.custom)} von Firmen erfunden`) +
        kpi("Kategorien", VC.num(Object.keys(cat.categories).length), "") +
        kpi("Patente", pats ? VC.num(pats.length) : "–", pats ? `${pats.filter((p) => p.licensees.length).length} mit Lizenznehmern` : "") +
        kpi("Mit Wettbewerb", VC.num((cat.competition || []).length), "Produkte mit mehreren Herstellern")
      : na("Materialkatalog"));
    VC.setHtml($("patents"), !pats ? na("Patentregister") : pats.length
      ? `<table class="table stack-sm"><thead><tr><th>Produkt</th><th>Inhaber</th><th class="num">Angemeldet</th><th class="num">Läuft ab</th><th class="num">Lizenzgebühr</th><th>Lizenznehmer</th></tr></thead><tbody>` +
        pats.map((p) => `<tr><td data-label="Produkt"><strong>${esc(goodName(p.product))}</strong></td><td data-label="Inhaber">${esc(firmName(p.owner))}</td>
          <td class="num" data-label="Angemeldet">Tick ${VC.num(p.filed)}</td><td class="num" data-label="Läuft ab">Tick ${VC.num(p.expires)} <span class="muted small">(in ${VC.num(Math.max(0, p.expires - S.tick))})</span></td>
          <td class="num" data-label="Lizenzgebühr">${p.license_fee ? VC.money(p.license_fee, cur) : "frei"}</td>
          <td data-label="Lizenznehmer">${p.licensees.length ? p.licensees.map((l) => esc(firmName(l))).join(", ") : "–"}</td></tr>`).join("") + `</tbody></table>`
      : `<p class="empty">Noch kein Patent angemeldet.</p>`);
    const comp = cat?.competition || [];
    VC.setHtml($("competition"), comp.length
      ? `<table class="table stack-sm"><thead><tr><th>Produkt</th><th>Hersteller</th><th class="num">Marktpreis</th><th class="num">Referenz</th><th class="num">Abweichung</th></tr></thead><tbody>` +
        comp.map((c) => `<tr><td data-label="Produkt"><strong>${esc(goodName(c.product))}</strong></td><td data-label="Hersteller">${c.producers.map((x) => esc(firmName(x))).join(", ")}</td>
          <td class="num" data-label="Marktpreis">${c.price ? VC.money(c.price, cur) : "–"}</td><td class="num" data-label="Referenz">${c.reference ? VC.money(c.reference, cur) : "–"}</td>
          <td class="num" data-label="Abweichung">${c.deviation === null || c.deviation === undefined ? "–" : (c.deviation > 0 ? "+" : "") + VC.pct(c.deviation)}</td></tr>`).join("") + `</tbody></table>`
      : `<p class="empty">Kein Produkt wird von mehreren Firmen hergestellt.</p>`);
    if (cat) {
      const sel = $("mat-cat");
      const names = Object.keys(cat.categories).sort();
      if (sel.options.length !== names.length + 1) {
        const c0 = sel.value;
        sel.innerHTML = `<option value="">alle</option>` + names.map((n) => `<option value="${esc(n)}">${esc(n)} (${cat.categories[n]})</option>`).join("");
        sel.value = c0;
      }
      loadMaterials();
    }
  }
  async function loadMaterials() {
    const key = `${$("mat-q").value.trim()}|${$("mat-cat").value}`;
    if (key === matKey || matBusy) return;
    matBusy = true; matKey = key;
    try {
      const d = await VC.getJSON(`/api/catalog?limit=60&q=${encodeURIComponent($("mat-q").value.trim())}&category=${encodeURIComponent($("mat-cat").value)}`);
      const cur = S.currency;
      VC.setHtml($("materials"), d.items.length
        ? `<p class="muted small">${d.items.length} von ${d.total} Treffern</p><table class="table stack-sm"><thead><tr><th>Material</th><th>Kategorie</th><th class="num">Referenzpreis</th><th>Zutaten je Durchlauf</th><th>Im Spiel</th></tr></thead><tbody>` +
          d.items.map((m) => `<tr><td data-label="Material"><strong>${esc(m.name)}</strong> <span class="muted small">/${esc(m.unit)}</span></td><td data-label="Kategorie">${esc(m.category)}</td>
            <td class="num" data-label="Referenzpreis">${VC.money(m.price, cur)}</td>
            <td data-label="Zutaten" class="small">${Object.entries(m.inputs || {}).map(([g, q]) => `${q}× ${esc(g)}`).join(", ") || "Rohstoff"}</td>
            <td data-label="Im Spiel">${m.active ? '<span class="badge online">aktiv</span>' : '<span class="muted">nein</span>'}</td></tr>`).join("") + `</tbody></table>`
        : `<p class="empty">Nichts gefunden.</p>`);
    } catch (e) { matKey = ""; VC.setHtml($("materials"), na("Materialkatalog")); }
    finally { matBusy = false; }
  }
  $("mat-q").addEventListener("input", () => { clearTimeout(matTimer); matTimer = setTimeout(loadMaterials, 250); });
  $("mat-cat").addEventListener("change", loadMaterials);

  // --- Gericht (Insolvenz) -------------------------------------------------------------------
  function renderCourt() {
    const ins = S.insolvency, cur = S.currency;
    if (!ins) { VC.setHtml($("court-kpis"), na("Insolvenzgericht")); return; }
    const distress = Object.entries(ins.distress || {});
    VC.setHtml($("court-kpis"),
      kpi("Verfahren", VC.num(ins.cases.length), "die letzten zehn") +
      kpi("Firmen in Not", VC.num(distress.length), "Prüfung alle 24 Ticks", distress.length ? "alert" : "") +
      kpi("Freie Firmenplätze", VC.num(ins.vacant.length), "warten auf eine Neugründung", ins.vacant.length ? "alert" : "") +
      kpi("Mindestkapital", VC.money(ins.min_capital, cur), "für eine Neugründung"));
    VC.setHtml($("court-distress"), distress.length ? `<ul class="list">${distress.map(([f, n]) =>
      `<li><b>${esc(firmName(f))}</b> <span class="muted small">${esc(n)} Prüfung(en) in Folge zahlungsunfähig</span></li>`).join("")}</ul>` : `<p class="empty">Keine Firma in Not. ✔</p>`);
    VC.setHtml($("court-vacant"), ins.vacant.length ? `<ul class="list">${ins.vacant.map((v) =>
      `<li><b>${esc(v.firm)}</b> <span class="muted small">Platz ${esc(v.node || "?")} seit Tick ${esc(v.since)}, früher ${esc(v.former || "–")}</span></li>`).join("")}</ul>` : `<p class="empty">Alle Plätze sind besetzt.</p>`);
    VC.setHtml($("court-cases"), ins.cases.length ? ins.cases.map((c) => `<details class="case"><summary><b>${esc(c.name)}</b>
      <span class="muted small">Tick ${esc(c.tick)} · ${esc(c.reason)}${c.estate !== undefined ? ` · Masse ${VC.money(c.estate, cur)}` : ""}</span></summary>
      <ol class="small">${(c.steps || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ol></details>`).join("") : `<p class="empty">Noch kein Verfahren.</p>`);
  }

  // --- Zentralfirmen -----------------------------------------------------------------
  async function renderCentral() {
    let c;
    try { c = await VC.getJSON("/api/central"); } catch (e) { VC.setHtml($("central"), na("Zentralfirmen")); return; }
    if (!c.enabled) { VC.setHtml($("central"), `<p class="empty">Zentralfirmen sind ausgeschaltet.</p>`); return; }
    const eur = (v) => (v / 100).toLocaleString("de-DE", { minimumFractionDigits: 2 }) + " €";
    VC.setHtml($("central"), `<p class="muted small">Stimmung ${c.mood} · nächstes Ereignis in ca. ${c.next_event_in_s == null ? "?" : Math.round(c.next_event_in_s / 60)} min</p>
      <table class="table stack-sm"><thead><tr><th>Firma</th><th>Dienst</th><th class="num">Kontostand</th><th class="num">Tagesgebühr</th><th class="num">Ereignisse</th><th>Letzte Meldung</th></tr></thead><tbody>` +
      c.firms.map((f) => `<tr><td data-label="Firma">${esc(f.name)}</td><td data-label="Dienst">${esc(f.service)}</td>
        <td class="num" data-label="Kontostand">${eur(f.balance)}</td><td class="num" data-label="Tagesgebühr">${eur(f.fee)}</td>
        <td class="num" data-label="Ereignisse">${f.events}</td><td data-label="Letzte Meldung">${esc(f.last_news || "–")}</td></tr>`).join("") + `</tbody></table>`);
  }

  // --- Spielstände ------------------------------------------------------------------
  function renderSaves() {
    VC.setHtml($("checkpoint"), checkpointHtml(false));
    if (!has("saves")) { VC.setHtml($("saves"), na("Spielstände")); return; }
    const kinds = { auto: "automatisch", manual: "manuell" };
    VC.setHtml($("saves"), S.saves.length ? `<table class="table stack-sm"><thead><tr><th>Name</th><th>Art</th><th class="num">Tick</th><th>Weltzeit</th><th>Erstellt</th><th class="num">Größe</th><th></th></tr></thead><tbody>` +
      S.saves.map((sv) => `<tr><td data-label="Name"><strong>${esc(sv.name)}</strong>${sv.carried && sv.carried.length ? `<div class="small muted" title="Diese Knoten waren beim Stichtag nicht erreichbar; ihr letzter Stand wurde übernommen">übernommen: ${esc(sv.carried.join(", "))}</div>` : ""}</td>
        <td data-label="Art"><span class="badge ${sv.kind === "manual" ? "info" : ""}">${esc(kinds[sv.kind] || sv.kind)}</span></td>
        <td class="num" data-label="Tick">${VC.num(sv.tick)}</td><td data-label="Weltzeit">${esc(VC.simTime(sv.sim_time))}</td>
        <td data-label="Erstellt">${esc(VC.dateTime(sv.created))}</td><td class="num" data-label="Größe">${esc(VC.bytes(sv.size))}</td>
        <td class="actions"><div class="row" style="flex-wrap:nowrap"><button type="button" class="btn sm" data-save="${esc(sv.id)}" data-do="load" data-fk="s-${esc(sv.id)}-l">Laden</button>
          <button type="button" class="btn sm danger" data-save="${esc(sv.id)}" data-do="del" data-fk="s-${esc(sv.id)}-d">Löschen</button></div></td></tr>`).join("") +
      `</tbody></table>` : `<p class="empty">Noch keine Spielstände.</p>`);
  }

  function renderWarnings() {
    const w = S.warnings;
    $("warn-clear").hidden = !w || !w.length;
    VC.setHtml($("warnings"), !w ? na("Warnungen") : w.length ? `<ul class="list">${w.map(warningItem).join("")}</ul>` : `<p class="empty">Keine Warnungen. ✔</p>`);
  }

  // --- Logs ---------------------------------------------------------------------------
  let logEntries = [], lastLogId = 0, logNode = "";
  const knownNodes = new Set(["master"]);

  function renderLogs() {
    const lvl = $("log-level").value, q = $("log-search").value.trim().toLowerCase();
    const rank = { debug: 0, info: 1, warning: 2, error: 3 };
    const min = lvl === "warning" ? 2 : lvl === "error" ? 3 : 0;
    const rows = logEntries.filter((e) => rank[e.level] >= min && (!q || `${e.node} ${e.agent || ""} ${e.text}`.toLowerCase().includes(q)));
    VC.setHtml($("logs"), rows.slice().reverse().slice(0, 400).map(VC.logLine).join("") || `<li class="muted">Keine Einträge.</li>`);
  }
  async function pollLogs() {
    const url = `/api/logs?since=${lastLogId}` + (logNode ? `&node=${encodeURIComponent(logNode)}` : "");
    const entries = await VC.getJSON(url);
    if (!entries.length) return;
    lastLogId = entries[entries.length - 1].id;
    logEntries = logEntries.concat(entries).slice(-1000);
    renderLogs();
  }
  $("log-node").addEventListener("change", () => { logNode = $("log-node").value; logEntries = []; lastLogId = 0; renderLogs(); pollLogs(); });
  $("log-level").addEventListener("change", renderLogs);
  $("log-search").addEventListener("input", renderLogs);

  // --- Hauptschleife ---------------------------------------------------------------------
  function render() {
    renderHeader();
    for (const n of S.nodes) {
      if (!knownNodes.has(n.id)) knownNodes.add(n.id);
    }
    const ln = $("log-node");
    if (ln.options.length !== knownNodes.size + 1) {
      const cur = ln.value;
      ln.innerHTML = `<option value="">alle</option>` + [...knownNodes].sort().map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
      ln.value = cur;
    }
    ({ uebersicht: renderOverview, rechner: renderMachines, firmen: renderFirms, markt: renderMarket, arbeit: renderLabor, vermoegen: renderWealth, katalog: renderCatalog, gericht: renderCourt, bank: () => VCBank.render(S),
       ereignisse: renderEvents, zentral: renderCentral, spielstaende: renderSaves, warnungen: renderWarnings, logs: renderLogs })[tab]();
  }

  async function refresh() {
    S = await VC.getJSON("/api/state");
    render();
  }

  const banner = $("banner");
  VC.every(1000, async () => { await refresh(); if (tab === "logs") await pollLogs(); }, (e) => {
    document.body.classList.toggle("offline", !!e);
    banner.hidden = !e;
    if (e) { console.error(e); VC.setText(banner, "Keine Verbindung zur Leitstelle. Angezeigt wird der letzte bekannte Stand; neuer Versuch läuft …"); }
  });

  selectTab(location.hash.slice(1) || "uebersicht");
})();
