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

  function list(items, empty) {
    return items.length ? items.map((t) => `<li>${VC.esc(t)}</li>`).join("") : `<li class="muted">${empty}</li>`;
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
    } else {
      $("money-label").textContent = "Geld der Haushalte";
      $("balance").textContent = VC.money(e.households.balance, v.currency);
      $("balance-sub").textContent = `Stadtkasse: ${VC.money(e.treasury, v.currency)}`;
      $("holdings").innerHTML = bars(e.households.holdings, v.goods);
      $("people-label").textContent = "Bürger";
      $("people").innerHTML = `<li><span class="big">${VC.num(e.citizens)}</span> Bürger</li>`;
    }

    $("tasks").innerHTML = list((e.status && e.status.tasks) || [], "keine Meldung");
    $("events").innerHTML = list(v.events.map((x) => x.title), "keine");
    $("logs").innerHTML = v.logs.slice().reverse().map(VC.logLine).join("") ||
      `<li class="muted">noch nichts</li>`;
  }

  VC.every(1000, refresh, (e) => document.body.classList.toggle("offline", !!e));
})();
