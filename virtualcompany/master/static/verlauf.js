"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const get = async (u) => { const r = await fetch(u, { cache: "no-store" }); if (!r.ok) throw new Error(u); return r.json(); };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
  const eur = (c) => (c / 100).toLocaleString("de-DE", { maximumFractionDigits: 0 }) + " €";
  const color = (i) => `var(--c${(i % 6) + 1})`;

  function net(s) {
    const nodes = s.nodes || [], n = Math.max(nodes.length, 1), w = Math.max(900, n * 220), h = 270;
    let out = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Master und Clients">`;
    nodes.forEach((c, i) => {
      const m = (s.machines || []).find((v) => v.node === c.id);
      const on = c.online || !!(m && m.online);
      const x = (i + 0.5) * w / n, col = on ? "var(--good)" : "var(--bad)";
      out += `<line x1="${w / 2}" y1="70" x2="${x}" y2="150" stroke="${col}" stroke-width="2" ${on ? "" : 'stroke-dasharray="6 5"'}/>` +
        `<rect x="${x - 100}" y="150" width="200" height="110" rx="10" fill="var(--panel-2)" stroke="${col}"/>` +
        `<text x="${x}" y="172" text-anchor="middle">${esc(c.id)} · ${c.role === "city" ? "Stadt" : "Firma"}</text>` +
        `<text class="m" x="${x}" y="190" text-anchor="middle">${esc(m ? m.hostname : "kein Rechner")} · ${on ? "online" : "offline"}</text>` +
        (c.agents || []).slice(0, 3).map((a, k) => `<text class="m" x="${x}" y="${210 + k * 16}" text-anchor="middle">${esc(a)}</text>`).join("");
    });
    out += `<rect x="${w / 2 - 190}" y="8" width="380" height="62" rx="10" fill="var(--panel-3)" stroke="var(--accent)"/>` +
      `<text x="${w / 2}" y="33" text-anchor="middle">Master</text>` +
      `<text class="m" x="${w / 2}" y="54" text-anchor="middle">Hauptbuch · Markt · Arbeitsmarkt · Zentralbank · Leitstelle</text></svg>`;
    $("net").innerHTML = out;
  }

  function chart(d) {
    const names = Object.keys(d.series).filter((g) => g !== "Zentralbank");
    if (d.ticks.length < 2) { $("chart").innerHTML = '<p class="muted">Der Verlauf beginnt, sobald die Welt läuft.</p>'; $("legend").innerHTML = ""; return; }
    const w = 1300, h = 320, l = 110, max = Math.max(1, ...names.flatMap((g) => d.series[g]));
    const t0 = d.ticks[0], t1 = d.ticks[d.ticks.length - 1];
    const x = (t) => l + (t - t0) / Math.max(1, t1 - t0) * (w - l - 10), y = (v) => h - 30 - v / max * (h - 45);
    let out = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Geld je Gruppe">`;
    [0, .5, 1].forEach((f) => { out += `<line x1="${l}" x2="${w}" y1="${y(max * f)}" y2="${y(max * f)}" stroke="var(--line)"/><text class="m" x="${l - 8}" y="${y(max * f) + 4}" text-anchor="end">${eur(max * f)}</text>`; });
    names.forEach((g, i) => { out += `<polyline fill="none" stroke="${color(i)}" stroke-width="2" stroke-dasharray="${["0", "8 4", "3 3"][Math.floor(i / 2) % 3]}" points="${d.ticks.map((t, k) => x(t) + "," + y(d.series[g][k])).join(" ")}"/>`; });
    $("chart").innerHTML = out + `<text class="m" x="${l}" y="${h - 8}">Tick ${t0}</text><text class="m" x="${w - 10}" y="${h - 8}" text-anchor="end">Tick ${t1}</text></svg>`;
    $("legend").innerHTML = names.map((g, i) => `<span><i style="background:${color(i)}"></i>${esc(g)}: ${eur(d.series[g][d.series[g].length - 1])}</span>`).join("");
  }

  const table = (head, rows) => rows.length
    ? `<table><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr>${rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table>`
    : '<p class="muted">noch keine</p>';

  let logs = [], last = 0;
  async function poll() {
    try {
      const [s, d, fresh, tx] = await Promise.all([get("/api/state"), get("/api/system"), get("/api/logs?since=" + last), get("/api/transactions?limit=15")]);
      // Nach einem Neustart des Masters beginnen die Nummern wieder vorn
      const probe = fresh.length ? fresh : await get("/api/logs");
      if (!fresh.length && probe.length && probe[probe.length - 1].id < last) { logs = []; last = 0; }
      logs = logs.concat(fresh).slice(-100);
      if (logs.length) last = logs[logs.length - 1].id;
      net(s); chart(d);
      $("flows").innerHTML = table(["Von", "An", "Betrag", "Buchungen"], d.flows.slice(0, 12).map((f) => [f.src, f.dst, eur(f.amount), f.count]));
      $("tx").innerHTML = table(["Tick", "Von", "An", "Betrag", "Zweck"], tx.map((t) => [t.tick, t.src, t.dst, eur(t.amount), t.memo || t.kind]));
      $("events").innerHTML = logs.slice().reverse().map((e) => `<li><span class="muted">T${esc(e.tick)} ${esc(e.node)}${e.agent ? "/" + esc(e.agent) : ""}</span> ${esc(String(e.text).slice(0, 220))}</li>`).join("");
      $("status").textContent = "Tick " + s.tick + " · " + s.phase;
    } catch (e) { $("status").textContent = "Master nicht erreichbar"; }
    setTimeout(poll, 4000);
  }
  poll();
})();
