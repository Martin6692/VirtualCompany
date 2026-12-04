// Gemeinsame Hilfsfunktionen für Leitstelle und Kiosk-Ansichten (reines JavaScript, keine Bibliotheken).
"use strict";

const VC = (() => {
  const nf = new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });
  const DAYS = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
  const pad = (x) => String(x).padStart(2, "0");

  // --- Formate ---------------------------------------------------------------
  function money(cents, currency) {
    if (cents === null || cents === undefined || Number.isNaN(cents)) return "–";
    return nf.format(cents / 100) + (currency ? " " + currency : "");
  }
  // Ganze Währungseinheiten für große Zahlen (Achsen, Kacheln)
  function moneyShort(cents, currency) {
    if (cents === null || cents === undefined || Number.isNaN(cents)) return "–";
    return nf0.format(cents / 100) + (currency ? " " + currency : "");
  }
  function num(n) { return n === null || n === undefined || Number.isNaN(n) ? "–" : nf0.format(n); }
  function dec(n) { return n === null || n === undefined || Number.isNaN(n) ? "–" : nf1.format(n); }
  function pct(r) { return r === null || r === undefined || Number.isNaN(r) ? "–" : Math.round(r * 100) + " %"; }

  function simTime(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "–";
    return `${DAYS[d.getDay()]} ${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${String(d.getFullYear()).padStart(4, "0")} ` +
           `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  // Weltzeit eines Ticks aus dem aktuellen Stand (iso/tick) und Minuten je Tick
  function tickDate(iso, nowTick, tick, mpt) {
    const d = new Date(iso);
    return new Date(d.getTime() + (tick - nowTick) * (mpt || 60) * 60000);
  }
  function shortTime(d) { return `${DAYS[d.getDay()]} ${pad(d.getHours())}:${pad(d.getMinutes())}`; }

  // Zeitstempel (ISO-Text oder Sekunden/Millisekunden seit 1970) -> Date oder null
  function parseTs(ts) {
    if (ts === null || ts === undefined || ts === "") return null;
    const d = typeof ts === "number" ? new Date(ts < 1e12 ? ts * 1000 : ts) : new Date(ts);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  function clock(ts) {
    const d = parseTs(ts);
    return d ? `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` : "–";
  }
  function dateTime(ts) {
    const d = parseTs(ts);
    return d ? `${pad(d.getDate())}.${pad(d.getMonth() + 1)}. ${pad(d.getHours())}:${pad(d.getMinutes())}` : "–";
  }
  // "vor 5 s", "vor 3 min" ...
  function ago(seconds) {
    if (seconds === null || seconds === undefined) return "nie";
    if (seconds < 90) return `vor ${Math.round(seconds)} s`;
    if (seconds < 5400) return `vor ${Math.round(seconds / 60)} min`;
    if (seconds < 172800) return `vor ${Math.round(seconds / 3600)} h`;
    return `vor ${Math.round(seconds / 86400)} Tagen`;
  }
  function agoTs(ts) {
    const d = parseTs(ts);
    return d ? ago(Math.max(0, (Date.now() - d.getTime()) / 1000)) : "–";
  }
  function bytes(n) {
    if (n === null || n === undefined) return "–";
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${nf1.format(n / 1024)} kB`;
    return `${nf1.format(n / 1048576)} MB`;
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // --- Netz ------------------------------------------------------------------
  async function getJSON(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    return r.json();
  }

  async function request(method, url, body) {
    const opts = { method };
    if (body !== undefined) { opts.headers = { "Content-Type": "application/json" }; opts.body = JSON.stringify(body); }
    const r = await fetch(url, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) {
      const err = new Error(data.error || (r.status === 404 ? "Vom Master noch nicht unterstützt" : `Fehler ${r.status}`));
      err.status = r.status;
      throw err;
    }
    return data;
  }
  const post = (url, body) => request("POST", url, body || {});
  const del = (url) => request("DELETE", url);

  // Wiederholt fn alle ms Millisekunden; Fehler werden gemeldet, die Schleife läuft weiter.
  function every(ms, fn, onError) {
    const run = async () => {
      try { await fn(); if (onError) onError(null); }
      catch (e) { if (onError) onError(e); }
      setTimeout(run, ms);
    };
    run();
  }

  // --- DOM -------------------------------------------------------------------
  // innerHTML nur bei Änderung ersetzen und den Fokus (Element mit data-fk) erhalten.
  function setHtml(el, html) {
    if (!el || el._html === html) return;
    const active = document.activeElement;
    const fk = active && el.contains(active) ? active.dataset.fk : null;
    el._html = html;
    el.innerHTML = html;
    if (fk) {
      const again = [...el.querySelectorAll("[data-fk]")].find((x) => x.dataset.fk === fk);
      if (again) again.focus({ preventScroll: true });
    }
  }
  function setText(el, text) { if (el && el.textContent !== text) el.textContent = text; }

  function toast(text, kind) {
    let box = document.getElementById("toasts");
    if (!box) {
      box = document.createElement("div");
      box.id = "toasts";
      box.setAttribute("role", "status");
      box.setAttribute("aria-live", "polite");
      document.body.appendChild(box);
    }
    const t = document.createElement("div");
    t.className = "toast " + (kind || "");
    t.textContent = text;
    box.appendChild(t);
    setTimeout(() => t.remove(), kind === "error" ? 8000 : 4000);
  }

  // Bestätigungsdialog (<dialog>, Escape bricht ab). phrase: Text, der zur Bestätigung getippt werden muss.
  function confirmDialog({ title, text, confirmLabel = "Bestätigen", danger = false, phrase = "" }) {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog");
      if (danger) dlg.className = "danger";
      dlg.setAttribute("aria-labelledby", "dlg-title");
      dlg.innerHTML = `<form method="dialog">
        <h2 id="dlg-title">${esc(title)}</h2>
        <div class="dlg-text">${text}</div>
        ${phrase ? `<label class="field" style="margin-top:.8rem">Zur Bestätigung „${esc(phrase)}“ eingeben
          <input id="dlg-phrase" autocomplete="off" spellcheck="false"></label>` : ""}
        <div class="actions">
          <button type="submit" value="no" class="btn ghost" id="dlg-no">Abbrechen</button>
          <button type="submit" value="yes" class="btn ${danger ? "danger solid" : "primary"}" id="dlg-yes"
                  ${phrase ? "disabled" : ""}>${esc(confirmLabel)}</button>
        </div></form>`;
      document.body.appendChild(dlg);
      const yes = dlg.querySelector("#dlg-yes");
      const input = dlg.querySelector("#dlg-phrase");
      if (input) input.addEventListener("input", () => { yes.disabled = input.value.trim() !== phrase; });
      const opener = document.activeElement;
      dlg.addEventListener("close", () => {
        const ok = dlg.returnValue === "yes";
        dlg.remove();
        if (opener && opener.focus) opener.focus();
        resolve(ok);
      });
      dlg.showModal();
      (input || dlg.querySelector("#dlg-no")).focus();
    });
  }

  // --- Diagramme (SVG, ohne Bibliothek) --------------------------------------
  const DASHES = ["", "7 4", "2 4", "9 3 2 3", "1 5", "12 4"];
  const svgNS = "http://www.w3.org/2000/svg";

  function niceScale(min, max, count) {
    if (!Number.isFinite(min) || !Number.isFinite(max)) { min = 0; max = 1; }
    if (min === max) { const d = Math.abs(min) * 0.1 || 1; min -= d; max += d; }
    const raw = (max - min) / (count || 4);
    const mag = 10 ** Math.floor(Math.log10(raw));
    const n = raw / mag;
    const step = (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * mag;
    const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
    return { lo, hi, step, ticks };
  }

  // Achsenbeschriftung für Geldwerte in Cent
  function axisMoney(v, step) { return step >= 100 ? nf0.format(v / 100) : nf.format(v / 100); }

  /* o: { label, x: [tick...], series: [{name, values, color?, dash?}], fmtX(i), fmtY(v, step), fmtTip(v),
          height, zero, area, ref: {value, label}, emptyText } */
  function lineChart(el, o) {
    el._o = o;
    el.setAttribute("role", "img");
    if (!el._init) {
      el._init = true;
      el.tabIndex = 0;
      el._ro = new ResizeObserver(() => { if (el.clientWidth !== el._w) drawChart(el); });
      el._ro.observe(el);
      el.addEventListener("pointermove", (ev) => {
        const g = el._geo; if (!g) return;
        const r = el.getBoundingClientRect();
        const i = Math.round(((ev.clientX - r.left - g.ml) / g.pw) * (g.n - 1));
        showAt(el, Math.max(0, Math.min(g.n - 1, i)));
      });
      el.addEventListener("pointerleave", () => { if (document.activeElement !== el) hideTip(el); });
      el.addEventListener("blur", () => hideTip(el));
      el.addEventListener("focus", () => { if (el._geo) showAt(el, el._geo.n - 1); });
      el.addEventListener("keydown", (ev) => {
        const g = el._geo; if (!g) return;
        const cur = el._idx ?? g.n - 1;
        const next = { ArrowLeft: cur - 1, ArrowRight: cur + 1, Home: 0, End: g.n - 1 }[ev.key];
        if (next === undefined) return;
        ev.preventDefault();
        showAt(el, Math.max(0, Math.min(g.n - 1, next)));
      });
    }
    drawChart(el);
  }

  function hideTip(el) {
    el._idx = null;
    const c = el.querySelector(".cross"), t = el.querySelector(".tip");
    if (c) c.setAttribute("visibility", "hidden");
    if (t) t.hidden = true;
    el.querySelectorAll(".dotm").forEach((d) => d.setAttribute("visibility", "hidden"));
  }

  function showAt(el, i) {
    const g = el._geo, o = el._o; if (!g || !o) return;
    el._idx = i;
    const x = g.ml + (g.n === 1 ? g.pw / 2 : (i / (g.n - 1)) * g.pw);
    const c = el.querySelector(".cross");
    c.setAttribute("x1", x); c.setAttribute("x2", x); c.setAttribute("visibility", "visible");
    const fmt = o.fmtTip || ((v) => num(v));
    let rows = `<div class="muted">${esc(o.fmtX ? o.fmtX(i, true) : o.x[i])}</div>`;
    o.series.forEach((s, k) => {
      const v = s.values[i];
      const dot = el.querySelector(`.dotm[data-k="${k}"]`);
      if (v === null || v === undefined) { if (dot) dot.setAttribute("visibility", "hidden"); return; }
      if (dot) { dot.setAttribute("cx", x); dot.setAttribute("cy", g.y(v)); dot.setAttribute("visibility", "visible"); }
      rows += `<div>${o.series.length > 1 ? esc(s.name) + ": " : ""}<b>${esc(fmt(v))}</b></div>`;
    });
    const tip = el.querySelector(".tip");
    tip.innerHTML = rows; tip.hidden = false;
    const tw = tip.offsetWidth;
    tip.style.left = Math.max(0, Math.min(g.W - tw, x + 12 > g.W - tw ? x - tw - 12 : x + 12)) + "px";
    tip.style.top = "0px";
  }

  function drawChart(el) {
    const o = el._o, W = el.clientWidth;
    if (!o || !W) return;
    el._w = W;
    const n = (o.x || []).length;
    const fs = Math.max(11, parseFloat(getComputedStyle(el).fontSize) * 0.8);
    if (n < 2) {
      el._geo = null;
      el.innerHTML = `<div class="chart-empty">${esc(o.emptyText || "Der Verlauf füllt sich mit jedem Tick.")}</div>`;
      el.removeAttribute("aria-label");
      return;
    }
    const H = o.height || Math.round(Math.max(150, Math.min(260, W * 0.42)));
    let lo = Infinity, hi = -Infinity;
    o.series.forEach((s) => s.values.forEach((v) => { if (v !== null && v !== undefined) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
    if (o.ref) { lo = Math.min(lo, o.ref.value); hi = Math.max(hi, o.ref.value); }
    if (o.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    const sc = niceScale(lo, hi, H > 190 ? 5 : 4);
    const fmtY = o.fmtY || ((v) => num(v));
    const labels = sc.ticks.map((v) => fmtY(v, sc.step));
    const ml = Math.ceil(Math.max(...labels.map((t) => t.length)) * fs * 0.6) + 10, mr = 10, mt = 8, mb = fs * 1.9;
    const pw = W - ml - mr, ph = H - mt - mb;
    const X = (i) => ml + (i / (n - 1)) * pw;
    const Y = (v) => mt + ph - ((v - sc.lo) / (sc.hi - sc.lo)) * ph;
    el._geo = { n, ml, pw, W, y: Y };

    let svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true" font-size="${fs}">`;
    sc.ticks.forEach((v, k) => {
      svg += `<line class="gridline" x1="${ml}" x2="${W - mr}" y1="${Y(v)}" y2="${Y(v)}"/>` +
             `<text x="${ml - 6}" y="${Y(v) + fs * 0.35}" text-anchor="end">${esc(labels[k])}</text>`;
    });
    svg += `<line class="axis" x1="${ml}" x2="${W - mr}" y1="${mt + ph}" y2="${mt + ph}"/>`;
    const nx = Math.max(2, Math.min(7, Math.floor(pw / (fs * 8))));
    for (let k = 0; k < nx; k++) {
      const i = Math.round((k / (nx - 1)) * (n - 1));
      const anchor = k === 0 ? "start" : k === nx - 1 ? "end" : "middle";
      svg += `<text x="${X(i)}" y="${H - fs * 0.4}" text-anchor="${anchor}">${esc(o.fmtX ? o.fmtX(i) : o.x[i])}</text>`;
    }
    if (o.ref) {
      svg += `<line class="ref" x1="${ml}" x2="${W - mr}" y1="${Y(o.ref.value)}" y2="${Y(o.ref.value)}"/>`;
      if (o.ref.label) svg += `<text x="${W - mr}" y="${Y(o.ref.value) - 4}" text-anchor="end">${esc(o.ref.label)}</text>`;
    }
    o.series.forEach((s, k) => {
      const color = s.color || `var(--c${(k % 6) + 1})`;
      const dash = s.dash ?? DASHES[k % DASHES.length];
      let d = "", pen = false, firstX = 0, lastX = 0;
      s.values.forEach((v, i) => {
        if (v === null || v === undefined) { pen = false; return; }
        d += `${pen ? "L" : "M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`;
        if (!pen) firstX = X(i);
        lastX = X(i); pen = true;
      });
      if (o.area && o.series.length === 1 && d) {
        svg += `<path d="${d}L${lastX.toFixed(1)} ${mt + ph}L${firstX.toFixed(1)} ${mt + ph}Z" fill="${color}" opacity=".13"/>`;
      }
      svg += `<path class="ln" d="${d}" stroke="${color}" ${dash ? `stroke-dasharray="${dash}"` : ""}/>`;
    });
    svg += `<line class="cross" visibility="hidden" y1="${mt}" y2="${mt + ph}"/>`;
    o.series.forEach((s, k) => {
      svg += `<circle class="dotm" data-k="${k}" r="4.5" visibility="hidden" fill="var(--panel)" stroke="${s.color || `var(--c${(k % 6) + 1})`}" stroke-width="2.5"/>`;
    });
    svg += `</svg><div class="tip" hidden></div>`;
    el.innerHTML = svg;

    const last = o.series.map((s) => {
      const v = [...s.values].reverse().find((x) => x !== null && x !== undefined);
      return `${o.series.length > 1 ? s.name + " " : ""}${(o.fmtTip || num)(v)}`;
    }).join(", ");
    el.setAttribute("aria-label", `${o.label || "Diagramm"}, zuletzt ${last}. Mit den Pfeiltasten durch die Werte gehen.`);
    if (el._idx !== null && el._idx !== undefined && document.activeElement === el) showAt(el, Math.min(el._idx, n - 1));
  }

  // Kleine Verlaufslinie als SVG-Text (für Kennzahl-Kacheln und Tabellen)
  function sparkSvg(values, w = 120, h = 28) {
    const v = (values || []).filter((x) => x !== null && x !== undefined);
    if (v.length < 2) return "";
    const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const pts = v.map((x, i) => `${((i / (v.length - 1)) * (w - 2) + 1).toFixed(1)},${(h - 2 - ((x - lo) / span) * (h - 4)).toFixed(1)}`);
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">` +
           `<polyline points="${pts.join(" ")}" fill="none" stroke="currentColor" stroke-width="1.8" ` +
           `stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
  }

  function logLine(e) {
    const who = e.agent ? `${e.node}/${e.agent}` : e.node;
    const tick = e.tick === null || e.tick === undefined ? "" : `T${e.tick}`;
    return `<li class="lvl-${esc(e.level)}"><span class="t">${esc(tick)}</span>` +
           `<span class="who">${esc(who)}</span><span class="txt">${esc(e.text)}</span></li>`;
  }

  // Reiter-Bedienung per Tastatur (Pfeile, Pos1/Ende)
  function tabKeys(tablist, select) {
    tablist.addEventListener("keydown", (ev) => {
      const tabs = [...tablist.querySelectorAll('[role="tab"]')];
      const i = tabs.indexOf(document.activeElement);
      if (i < 0) return;
      const j = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length, Home: 0, End: tabs.length - 1 }[ev.key];
      if (j === undefined) return;
      ev.preventDefault();
      tabs[j].focus();
      select(tabs[j]);
    });
  }

  return { money, moneyShort, num, dec, pct, simTime, tickDate, shortTime, parseTs, clock, dateTime, ago, agoTs, bytes,
           esc, getJSON, post, del, every, setHtml, setText, toast, confirmDialog, lineChart, niceScale, axisMoney,
           sparkSvg, logLine, tabKeys, DASHES };
})();
