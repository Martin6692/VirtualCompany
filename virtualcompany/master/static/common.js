// Gemeinsame Hilfsfunktionen für Leitstelle und Kiosk-Ansichten.
"use strict";

const VC = (() => {
  const nf = new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf0 = new Intl.NumberFormat("de-DE");

  function money(cents, currency) {
    if (cents === null || cents === undefined) return "–";
    return nf.format(cents / 100) + (currency ? " " + currency : "");
  }

  function num(n) {
    return n === null || n === undefined ? "–" : nf0.format(n);
  }

  function simTime(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    const days = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
    const pad = (x) => String(x).padStart(2, "0");
    return `${days[d.getDay()]} ${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ` +
           `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  async function getJSON(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    return r.json();
  }

  async function post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) throw new Error(data.error || `Fehler ${r.status}`);
    return data;
  }

  // Wiederholt fn alle ms Millisekunden; Fehler werden angezeigt, Schleife läuft weiter.
  function every(ms, fn, onError) {
    const run = async () => {
      try { await fn(); if (onError) onError(null); }
      catch (e) { if (onError) onError(e); }
      setTimeout(run, ms);
    };
    run();
  }

  // Kleiner Preisverlauf in ein <canvas>
  function sparkline(canvas, points) {
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    if (!points || points.length < 2) return;
    const vals = points.map((p) => p[1]);
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = max - min || 1;
    ctx.strokeStyle = getComputedStyle(canvas).color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    vals.forEach((v, i) => {
      const x = (i / (vals.length - 1)) * (w - 2) + 1;
      const y = h - 2 - ((v - min) / span) * (h - 4);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }

  function logLine(e) {
    const who = e.agent ? `${e.node}/${e.agent}` : e.node;
    const tick = e.tick === null || e.tick === undefined ? "" : `T${e.tick}`;
    return `<li class="lvl-${esc(e.level)}"><span class="t">${esc(tick)}</span>` +
           `<span class="who">${esc(who)}</span><span class="txt">${esc(e.text)}</span></li>`;
  }

  return { money, num, simTime, esc, getJSON, post, every, sparkline, logLine };
})();
