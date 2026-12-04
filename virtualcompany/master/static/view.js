// Kiosk-Ansicht für eine Firma oder Stadt (Vollbild am Client-PC, aktualisiert sich selbst).
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const kind = document.body.dataset.kind;
  const id = document.body.dataset.id;
  const REFRESH_MS = 1000;
  const NEED_NAMES = { hunger: "Hunger", energie: "Energiebedarf", freizeit: "Freizeitwunsch", kleidung: "Kleidungsbedarf" };

  if (kind !== "firm") {
    for (const c of ["card-prices", "card-sales", "card-market"]) $(c).hidden = true;
    $("h-balance").textContent = "Geld im Verlauf";
    $("h-stock").textContent = "Vorräte der Haushalte";
    $("h-insight").textContent = "Wie geht es den Bürgern?";
  }

  let last = null;          // letzte erfolgreiche Antwort
  let lastOk = null;        // Zeitpunkt dazu
  let failing = false;

  // --- kleine Bausteine --------------------------------------------------------
  function goodName(v, g) { return v.goods[g]?.name || g; }
  function goodUnit(v, g) { return v.goods[g]?.unit || ""; }

  function meter(label, pct, text, invert) {
    const p = Math.max(0, Math.min(100, pct));
    const cls = invert ? (p > 70 ? "bad" : p > 45 ? "warn" : "good") : (p < 30 ? "bad" : p < 55 ? "warn" : "good");
    return `<div class="bar-row"><span>${VC.esc(label)}</span>` +
           `<div class="bar ${cls}" role="img" aria-label="${VC.esc(label)} ${VC.esc(text)}"><span style="width:${p}%"></span></div>` +
           `<span class="bar-value">${VC.esc(text)}</span></div>`;
  }

  function list(items, empty) {
    return items.length ? items.map((t) => `<li>${VC.esc(t)}</li>`).join("") : `<li class="muted">${VC.esc(empty)}</li>`;
  }

  function kpi(n, label, value, sub, opts = {}) {
    const el = $("k" + n);
    VC.setText(el.querySelector(".label"), label);
    const val = el.querySelector(".value");
    VC.setText(val, value);
    val.className = "value" + (opts.cls ? " " + opts.cls : "");
    VC.setText(el.querySelector(".sub"), sub || "");
    VC.setHtml(el.querySelector(".spark-box"), opts.spark ? VC.sparkSvg(opts.spark) : "");
  }

  const last24 = (arr) => (arr || []).slice(-25);
  function delta24(arr) {
    const a = last24(arr);
    return a.length >= 2 ? a[a.length - 1] - a[0] : null;
  }
  function sum24(arr) { return (arr || []).slice(-24).reduce((s, x) => s + (x || 0), 0); }
  function signed(cents, cur) { return cents === null ? "–" : (cents > 0 ? "+" : "") + VC.money(cents, cur); }
  const trendCls = (x) => (x === null || x === 0 ? "" : x > 0 ? "up" : "down");
  const arrow = (x) => (x === null || x === 0 ? "●" : x > 0 ? "▲" : "▼");

  // --- Diagramme ---------------------------------------------------------------
  // Datum ohne Zeitzonenumrechnung (Weltzeit ist "naiv")
  function worldLabel(v, tick, long) {
    const d = VC.tickDate(v.sim_time, v.tick, tick, v.minutes_per_tick);
    const p = (n) => String(n).padStart(2, "0");
    return long ? `${VC.shortTime(d)} (${p(d.getDate())}.${p(d.getMonth() + 1)}.)` : VC.shortTime(d);
  }
  const fmtX = (v, ticks) => (i, long) => worldLabel(v, ticks[i], long);

  function drawCharts(v) {
    const h = v.history;
    const cur = v.currency;
    const noHist = !h || !h.ticks;
    const note = "Verlauf noch nicht verfügbar";
    if (noHist) {
      for (const k of ["chart-balance", "chart-sales"]) VC.setHtml($(k), `<div class="na">${note}</div>`);
      VC.setHtml($("chart-prices"), `<div class="na">${note}</div>`);
      return;
    }
    const ticks = h.ticks;
    const balEl = $("chart-balance");
    if (balEl.querySelector(".na")) balEl.innerHTML = "";
    const series = [{ name: kind === "firm" ? "Kontostand" : "Haushalte", values: h.balance || [] }];
    if (kind === "city" && h.treasury) series.push({ name: "Stadtkasse", values: h.treasury });
    VC.lineChart(balEl, { label: kind === "firm" ? "Kontostand" : "Geld der Haushalte und Stadtkasse", x: ticks, series,
      fmtX: fmtX(v, ticks), fmtY: VC.axisMoney, fmtTip: (x) => VC.money(x, cur), area: series.length === 1 });

    if (kind !== "firm") return;

    // Preise: ein kleines Diagramm je Produkt, gepunktete Linie = Richtwert
    const goods = Object.keys(h.prices || {});
    const box = $("chart-prices");
    const key = goods.join("|");
    if (box._key !== key) {
      box._key = key;
      box.innerHTML = goods.map((g) => `<div><h3><span>${VC.esc(goodName(v, g))}</span><span class="muted" data-price="${VC.esc(g)}"></span></h3>` +
        `<div class="chart" data-g="${VC.esc(g)}"></div></div>`).join("") ||
        `<div class="na">Noch keine Produkte freigeschaltet</div>`;
    }
    goods.forEach((g, i) => {
      const base = v.market?.find((m) => m.id === g)?.base_price;
      const vals = h.prices[g];
      const el = box.querySelector(`.chart[data-g="${CSS.escape(g)}"]`);
      const lastP = [...vals].reverse().find((x) => x !== null);
      VC.setText(box.querySelector(`[data-price="${CSS.escape(g)}"]`), VC.money(lastP, cur));
      VC.lineChart(el, { label: `Preis ${goodName(v, g)}`, x: ticks, height: 130,
        series: [{ name: goodName(v, g), values: vals, color: `var(--c${(i % 6) + 1})`, dash: "" }],
        ref: base ? { value: base } : null, fmtX: fmtX(v, ticks), fmtY: VC.axisMoney, fmtTip: (x) => VC.money(x, cur) });
    });

    // Absatz
    const sg = Object.keys(h.sales || {});
    const salesEl = $("chart-sales");
    if (!sg.length) {
      VC.setHtml(salesEl, `<div class="na">Noch keine Produkte freigeschaltet</div>`);
      VC.setHtml($("legend-sales"), "");
    } else {
      if (salesEl.querySelector(".na")) salesEl.innerHTML = "";
      const ser = sg.map((g, i) => ({ name: goodName(v, g), values: h.sales[g], color: `var(--c${(i % 6) + 1})`,
                                      dash: VC.DASHES[i % VC.DASHES.length] }));
      VC.lineChart(salesEl, { label: "Absatz je Tick", x: ticks, series: ser, zero: true,
        fmtX: fmtX(v, ticks), fmtY: (x) => VC.num(x), fmtTip: (x) => VC.num(x) + " Stück", area: ser.length === 1 });
      VC.setHtml($("legend-sales"), ser.map((s) => `<span><svg width="26" height="8" aria-hidden="true"><line x1="0" x2="26" y1="4" y2="4" ` +
        `stroke="${s.color}" stroke-width="3" ${s.dash ? `stroke-dasharray="${s.dash}"` : ""}/></svg> ${VC.esc(s.name)}</span>`).join(""));
    }
  }

  // --- Firma -------------------------------------------------------------------
  function renderFirm(v) {
    const e = v.entity, st = e.status || {}, h = v.history || {};
    const cur = v.currency;
    const dBal = delta24(h.balance);
    const profit = st.profit_day !== undefined ? st.profit_day : dBal;
    const lab = e.labor;
    const util = st.utilization;

    kpi(1, "Kontostand", VC.money(e.balance, cur), dBal === null ? "" : `${signed(dBal, cur)} in 24 Ticks`, { spark: h.balance });
    kpi(2, "Gewinn, letzte 24 Ticks", profit === null || profit === undefined ? "–" : signed(profit, cur),
        h.revenue ? `Umsatz ${VC.money(sum24(h.revenue), cur)}` : "", { cls: trendCls(profit) });
    kpi(3, "Auslastung", util === undefined ? "–" : VC.pct(util), `Arbeitskraft frei: ${e.labor_left ?? "–"} von ${e.labor_capacity ?? "–"}`);
    kpi(4, "Beschäftigte / Stellen", lab ? `${VC.num(lab.employees)} / ${VC.num(lab.slots)}` : "–",
        lab ? `${VC.num(lab.applicants)} Bewerber am Markt` : "Arbeitsmarkt noch nicht aktiv");
    kpi(5, "Tageslohn je Beschäftigtem", lab && lab.wage ? VC.money(lab.wage * 8, cur) : "–",
        lab && lab.avg_wage ? `Ø im Betrieb ${VC.money(lab.avg_wage * 8, cur)}` : "");

    // Lager: Produkte zuerst, auch wenn leer
    const hold = e.holdings || {};
    const products = v.products || [];
    const ids = [...new Set([...products, ...Object.keys(hold)])];
    const max = Math.max(1, ...ids.map((g) => hold[g] || 0));
    VC.setHtml($("holdings"), ids.length ? ids.map((g) => {
      const q = hold[g] || 0;
      const cls = products.includes(g) && q === 0 ? "bad" : "";
      return `<div class="bar-row"><span>${VC.esc(goodName(v, g))}${products.includes(g) ? ' <span class="muted small">(Produkt)</span>' : ""}</span>` +
             `<div class="bar ${cls}" role="img" aria-label="${VC.esc(goodName(v, g))}: ${q}"><span style="width:${(q / max) * 100}%"></span></div>` +
             `<span class="bar-value">${VC.num(q)} ${VC.esc(goodUnit(v, g))}</span></div>`;
    }).join("") : `<p class="empty">Das Lager ist leer.</p>`);

    // Markt der eigenen Produkte
    const mk = (v.market || []).filter((m) => products.includes(m.id));
    const orders = e.open_orders || [];
    VC.setHtml($("market"), mk.length ? mk.map((m) => {
      const dev = m.last_price - m.base_price;
      const mine = orders.filter((o) => o.good === m.id && o.side === "sell");
      const myPrice = st.prices?.[m.id] ?? (mine.length ? Math.min(...mine.map((o) => o.limit)) : null);
      const myQty = mine.reduce((s, o) => s + o.remaining, 0);
      return `<tr><td data-label="Produkt"><strong>${VC.esc(m.name)}</strong></td>` +
        `<td class="num" data-label="Preis"><span class="${trendCls(dev)}" title="Richtwert ${VC.money(m.base_price, cur)}">${arrow(dev)} ${VC.money(m.last_price, cur)}</span></td>` +
        `<td class="num" data-label="Gebot">${m.best_bid === null ? "–" : `${VC.money(m.best_bid, cur)} <span class="muted small">(${VC.num(m.bid_qty)})</span>`}</td>` +
        `<td class="num" data-label="Angebot">${m.best_ask === null ? "–" : `${VC.money(m.best_ask, cur)} <span class="muted small">(${VC.num(m.ask_qty)})</span>`}</td>` +
        `<td class="num" data-label="Umsatz">${VC.num(m.volume)} ${VC.esc(m.unit)}</td>` +
        `<td class="num" data-label="Mein Verkaufspreis">${myPrice === null ? "–" : VC.money(myPrice, cur)}${myQty ? ` <span class="muted small">(${VC.num(myQty)})</span>` : ""}</td></tr>`;
    }).join("") : `<tr><td colspan="6" class="empty">Noch keine Produkte am Markt.</td></tr>`);

    // Geschäftslage
    let rows = "";
    if (util !== undefined) rows += meter("Auslastung", util * 100, VC.pct(util), false);
    for (const [g, ratio] of Object.entries(st.sell_through || {})) {
      rows += meter(`Absatz ${goodName(v, g)}`, ratio * 100, VC.pct(ratio), false);
    }
    if (st.goals?.length) rows += `<h3>Ziele des Chefs</h3><ul class="list">${list(st.goals, "")}</ul>`;
    if (st.brain) rows += `<p class="muted small">Der Chef denkt mit: ${VC.esc(st.brain)}</p>`;
    VC.setHtml($("insight"), rows || `<p class="na">noch nicht verfügbar</p>`);
  }

  // --- Stadt -------------------------------------------------------------------
  function renderCity(v) {
    const e = v.entity, st = e.status || {}, stats = st.stats, h = v.history || {};
    const cur = v.currency;
    kpi(1, "Geld der Haushalte", VC.money(e.households.balance, cur), "", { spark: h.balance });
    kpi(2, "Stadtkasse", VC.money(e.treasury, cur), "", { spark: h.treasury });
    kpi(3, "Bürger", VC.num(e.citizens), "");
    kpi(4, "In Arbeit", stats ? VC.num(stats.employed) : "–", stats && e.citizens ? `${VC.pct(stats.employed / e.citizens)} der Bürger` : "");
    kpi(5, "Stimmung", stats ? `${Math.round(stats.mood)} / 100` : "–", stats?.desperate ? `${VC.num(stats.desperate)} leiden große Not` : "");

    const hold = e.households.holdings || {};
    const ids = Object.keys(hold);
    const max = Math.max(1, ...ids.map((g) => hold[g]));
    VC.setHtml($("holdings"), ids.length ? ids.map((g) =>
      `<div class="bar-row"><span>${VC.esc(goodName(v, g))}</span><div class="bar"><span style="width:${(hold[g] / max) * 100}%"></span></div>` +
      `<span class="bar-value">${VC.num(hold[g])} ${VC.esc(goodUnit(v, g))}</span></div>`).join("") : `<p class="empty">Die Vorräte sind leer.</p>`);

    let rows = "";
    if (stats) {
      rows += meter("Stimmung", stats.mood, `${Math.round(stats.mood)} von 100`, false);
      for (const [n, lvl] of Object.entries(stats.needs || {})) rows += meter(NEED_NAMES[n] || n, lvl, `${Math.round(lvl)} %`, true);
    }
    VC.setHtml($("insight"), rows || `<p class="na">noch nicht verfügbar</p>`);
  }

  // --- Personen und Chat ---------------------------------------------------------
  let selected = null, selectedCard = null, chatBuilt = false;
  const initials = (n) => String(n || "?").trim().split(/\s+/).slice(0, 2).map((s) => s[0]).join("").toUpperCase();

  let lastEntity = null;
  function renderPeople(e) {
    lastEntity = e;
    const all = e.status?.people || [];
    const fq = $("person-filter").value.trim().toLowerCase();
    const people = fq ? all.filter((p) => `${p.name} ${p.role} ${p.activity}`.toLowerCase().includes(fq)) : all;
    const total = kind === "city" ? e.citizens : all.length;
    VC.setText($("person-count"), all.length ? `${people.length} von ${VC.num(total)} Personen gezeigt${kind === "city" && total > all.length ? "; weitere über die Bürger-Nummer" : ""}` : "");
    $("people-card").hidden = !people.length && kind !== "city";
    $("citizen-form").hidden = kind !== "city";
    VC.setHtml($("persons"), people.map((p) => `
      <li><button type="button" class="person ${p.agent === selected ? "on" : ""}" data-agent="${VC.esc(p.agent)}" data-fk="p-${VC.esc(p.agent)}"
        aria-pressed="${p.agent === selected}">
        <span class="avatar" aria-hidden="true">${VC.esc(initials(p.name))}</span>
        <span class="who"><strong>${VC.esc(p.name)} <span class="muted">${VC.esc(p.role)}</span></strong>
        <span class="act">${VC.esc(p.activity)}</span></span></button></li>`).join("") ||
      `<li class="empty">${fq ? "Niemand passt zur Suche." : "Noch niemand gemeldet. Die Personen erscheinen, sobald die Welt läuft."}</li>`);
    $("persons").querySelectorAll(".person").forEach((b) => {
      b.onclick = () => select(people.find((p) => p.agent === b.dataset.agent));
    });
    if (selected) {
      const card = people.find((p) => p.agent === selected) || selectedCard;
      if (card) { selectedCard = card; VC.setText($("chat-activity"), `Gerade: ${card.activity}`); }
    }
  }

  function select(card) {
    if (!card) return;
    selected = card.agent; selectedCard = card;
    $("chat").hidden = false; $("chat-hint").hidden = true;
    VC.setText($("chat-name"), card.name);
    VC.setText($("chat-role"), card.role);
    VC.setText($("chat-activity"), `Gerade: ${card.activity}`);
    $("chat-log")._html = null;
    $("chat-log").innerHTML = "";
    $("chat-input").focus();
    $("persons").querySelectorAll(".person").forEach((b) => {
      const on = b.dataset.agent === selected;
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
    });
  }

  async function refreshChat(node) {
    if (!selected) return;
    const c = await VC.getJSON(`/api/chat?node=${encodeURIComponent(node)}&agent=${encodeURIComponent(selected)}`);
    const log = $("chat-log");
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
    VC.setHtml(log, c.messages.map((m) => `<div class="msg ${VC.esc(m.role)}">${VC.esc(m.text)}` +
      (m.source === "regeln" ? ` <span class="muted">(Kurzantwort)</span>` : "") + `</div>`).join("") +
      (c.pending ? `<div class="msg muted">denkt nach …</div>` : ""));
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
      refreshChat(node).catch(() => {});
    };
    $("person-filter").oninput = () => { if (lastEntity) renderPeople(lastEntity); };
    $("citizen-form").onsubmit = (ev) => {
      ev.preventDefault();
      const no = parseInt($("citizen-no").value, 10);
      if (no > 0) select({ agent: `b.${id}.${no}`, name: `Bürger Nr. ${no}`, role: "wird gesucht …", activity: "…" });
    };
  }

  // --- KI-Konsole: nur Anzeige, läuft von selbst mit ------------------------------
  async function renderConsole(node) {
    const box = $("console");
    const { entries } = await VC.getJSON(`/api/console/${encodeURIComponent(node)}`);
    const out = entries.map((c) => {
      const time = new Date(c.ts * 1000).toLocaleTimeString("de-DE");
      const end = c.state === "running" ? `▌  … rechnet seit ${c.seconds ?? 0} s`
        : c.state === "error" ? `\n✖ Fehler: ${c.error || "unbekannt"}` : `\n✔ fertig nach ${c.seconds} s`;
      return `── ${time}  ${c.who}\n> ${c.prompt || ""}\n< ${c.text || ""}${end}`;
    });
    if (!entries.some((c) => c.state === "running")) out.push("· kein Modell rechnet gerade (Alltag läuft nach Regeln)");
    const text = out.join("\n");
    if (box.textContent !== text) box.textContent = text;
    box.scrollTop = box.scrollHeight;
  }

  // --- Meldungen -----------------------------------------------------------------
  function banner(text, cls) {
    const b = $("banner");
    b.hidden = !text;
    if (text) { VC.setText(b, text); b.className = "banner " + (cls || ""); }
  }

  function updateBanner(v) {
    if (failing) {
      banner(`Keine Verbindung zum Master. Angezeigt wird der Stand von ${VC.clock(lastOk)}. Neuer Versuch läuft …`, "");
      return;
    }
    const e = v.entity;
    const phaseText = { lobby: "Die Welt wartet auf den Start in der Leitstelle.", paused: "Die Welt ist angehalten.",
      ending: "Die Simulation wird beendet.", ended: "Die Simulation ist beendet." }[v.phase];
    if (phaseText) banner(phaseText, v.phase === "lobby" ? "info" : "warn");
    else if (!v.running) banner("Die Welt ist angehalten.", "warn");
    else if (!e.online) banner("Dieser Platz ist nicht besetzt oder der Rechner antwortet nicht. Die Zahlen können veraltet sein.", "warn");
    else banner("");
  }

  // --- Hauptschleife ---------------------------------------------------------------
  async function refresh() {
    const v = await VC.getJSON(`/api/view/${kind}/${encodeURIComponent(id)}`);
    last = v; lastOk = Date.now(); failing = false;
    const e = v.entity;
    document.title = `${e.name} – ${v.name}`;
    VC.setText($("title"), e.name);
    VC.setText($("simtime"), VC.simTime(v.sim_time));
    VC.setText($("state"), `Tick ${v.tick} · ${v.running ? "läuft" : "pausiert"}`);
    const nb = $("node-badge");
    const nodeState = e.paused ? ["paused", "angehalten"] : e.online ? ["online", "online"] : ["offline", "offline"];
    nb.className = "badge " + nodeState[0];
    VC.setText(nb, `${e.node} · ${nodeState[1]}`);

    (kind === "firm" ? renderFirm : renderCity)(v);
    drawCharts(v);

    buildChat(e.node);
    renderConsole(e.node).catch(() => {});
    renderPeople(e);
    VC.setHtml($("tasks"), list(e.status?.tasks || [], "keine Meldung"));
    VC.setHtml($("events"), v.events.length ? v.events.map((x) =>
      `<li><strong>${VC.esc(x.title)}</strong> <span class="muted small">bis Tick ${x.end_tick}</span>` +
      (x.description ? `<div class="small muted">${VC.esc(x.description)}</div>` : "") +
      (x.notes || []).map((n) => `<div class="small">${VC.esc(n)}</div>`).join("") + `</li>`).join("")
      : `<li class="muted">Keine besonderen Ereignisse.</li>`);
    VC.setHtml($("logs"), v.logs.slice().reverse().map(VC.logLine).join("") || `<li class="muted">noch nichts</li>`);
    updateBanner(v);
    document.body.classList.remove("offline");
    await refreshChat(e.node);
  }

  VC.every(REFRESH_MS, refresh, (err) => {
    if (err) {
      console.error("Aktualisierung fehlgeschlagen:", err);
      if (last) { failing = true; document.body.classList.add("offline"); updateBanner(last); }
      else { banner("Keine Verbindung zum Master. Neuer Versuch läuft …", ""); document.body.classList.add("offline"); }
    }
  });

  // Vollbild per Knopf oder Taste F
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen?.().catch(() => {});
  }
  $("fullscreen").addEventListener("click", toggleFullscreen);
  document.addEventListener("keydown", (ev) => {
    if ((ev.key === "f" || ev.key === "F") && !/^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName) && !ev.ctrlKey && !ev.metaKey) toggleFullscreen();
  });
  document.addEventListener("fullscreenchange", () => VC.setText($("fullscreen"), document.fullscreenElement ? "Vollbild beenden" : "Vollbild"));
})();
