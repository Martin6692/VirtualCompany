// Reiter "Bank" der Leitstelle: Zentralbank, Kredite, Sparkonten, Eingriffe.
// Wird von dashboard.js über VCBank.render(S) eingebunden.
"use strict";
const VCBank = (() => {
  const $ = (id) => document.getElementById(id);
  const esc = VC.esc;
  const pct = (r) => (r === null || r === undefined ? "–" : (r * 100).toFixed(2).replace(".", ",") + " %");
  const STATUS = { laufend: "", gemahnt: "warn", getilgt: "info", ausgefallen: "bad" };
  let busy = false;

  async function call(url, body, okText) {
    if (busy) return;
    busy = true;
    try { await VC.post(url, body); if (okText) VC.toast(okText, "ok"); }
    catch (e) { VC.toast(e.message || String(e), "error"); }
    finally { busy = false; }
  }

  function render(S) {
    const b = S && S.bank, cur = S ? S.currency : "€";
    if (!$("panel-bank")) return;
    if (!b) { VC.setHtml($("bank-kpis"), `<div class="na">Der Master liefert noch keine Bankdaten.</div>`); return; }
    const bs = b.balance_sheet || {};
    const kpi = (l, v, s, c) => `<div class="kpi ${c || ""}"><div class="label">${esc(l)}</div><div class="value">${esc(v)}</div><div class="sub">${esc(s || "")}</div></div>`;
    VC.setHtml($("bank-kpis"),
      kpi("Leitzins", pct(b.rate), b.manual_rate !== null ? "von Hand gesetzt" : "Bankchef (" + b.strategist + ")") +
      kpi("Sparzins", pct(b.savings_rate), "") +
      kpi("Kreditvolumen", VC.money(b.loan_volume, cur), `${b.open_loans} offen, Obergrenze ${VC.money(b.cap, cur)}`) +
      kpi("Spareinlagen", VC.money(b.savings_volume, cur), "") +
      kpi("Überfällig", VC.num(b.late_loans), `${b.defaulted_loans} ausgefallen`, b.late_loans || b.defaulted_loans ? "alert" : "") +
      kpi("Preisindex", b.price_index.toFixed(3).replace(".", ","), "1 = Richtwert"));
    VC.setHtml($("bank-chef"),
      `<p>${esc(b.note)}</p><div class="kv"><span>Mindestbonität</span><b>${b.min_score}</b></div>` +
      `<div class="kv"><span>Neue Kredite</span><b>${b.frozen ? '<span class="badge bad">gesperrt</span>' : "offen"}</b></div>` +
      (b.blocked.length ? `<div class="kv"><span>Gesperrt</span><b>${b.blocked.map(esc).join(", ")}</b></div>` : ""));
    VC.setHtml($("bank-sheet"),
      [["Forderungen (Kredite)", bs.forderungen], ["Spareinlagen", bs.spareinlagen], ["Geld netto geschaffen", bs.geld_netto_geschaffen],
       ["Zinsertrag", bs.zinsertrag], ["Sparzinsen gezahlt", bs.sparzinsen_gezahlt], ["Abschreibungen", bs.abschreibungen],
       ["Gepfändet", bs.gepfaendet], ["Ergebnis", bs.ergebnis]]
        .map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><b>${VC.money(v || 0, cur)}</b></div>`).join(""));
    VC.setHtml($("bank-loans"), b.loans.length ? `<table class="table stack-sm"><thead><tr><th>Nr.</th><th>Kreditnehmer</th><th class="num">Restschuld</th>
      <th class="num">Zins</th><th class="num">Rate / Tag</th><th class="num">Bonität</th><th>Status</th></tr></thead><tbody>` +
      b.loans.map((l) => `<tr><td data-label="Nr.">#${l.id}</td><td data-label="Kreditnehmer">${esc(l.borrower)}</td>
        <td class="num" data-label="Restschuld">${VC.money(l.outstanding, cur)}</td><td class="num" data-label="Zins">${pct(l.rate)}</td>
        <td class="num" data-label="Rate">${VC.money(l.installment, cur)}</td><td class="num" data-label="Bonität">${l.score}</td>
        <td data-label="Status"><span class="badge ${STATUS[l.status] || ""}">${esc(l.status)}${l.missed ? " (" + l.missed + " verpasst)" : ""}</span></td></tr>`).join("") +
      `</tbody></table>` : `<p class="empty">Noch keine Kredite.</p>`);
    VC.setHtml($("bank-insolv"), b.insolvencies.length ? `<ul class="list">` + b.insolvencies.map((i) =>
      `<li><b>${esc(i.borrower)}</b> <span class="muted small">Tick ${i.tick}, Kredit #${i.loan}: abgeschrieben ${VC.money(i.written_off, cur)}, gepfändet ${VC.money(i.recovered, cur)}</span></li>`).join("") +
      `</ul>` : `<p class="empty">Keine Insolvenzmeldungen.</p>`);
    VC.setHtml($("bank-savings"), b.savings.length ? b.savings.map((s) =>
      `<div class="kv"><span>${esc(s.name)}</span><b>${VC.money(s.balance, cur)}</b></div>`).join("") : `<p class="empty">Keine Sparkonten.</p>`);
    VC.setText($("bank-freeze"), b.frozen ? "Kreditvergabe freigeben" : "Alle neuen Kredite sperren");
    $("bank-freeze").dataset.frozen = b.frozen ? "1" : "0";
  }

  document.addEventListener("submit", (ev) => {
    if (ev.target.id === "bank-rate-form") {
      ev.preventDefault();
      const v = parseFloat(String($("bank-rate").value).replace(",", "."));
      if (Number.isNaN(v)) return;
      call("/api/bank/rate", { rate: v / 100 }, "Leitzins gesetzt");
    } else if (ev.target.id === "bank-block-form") {
      ev.preventDefault();
      const who = $("bank-who").value.trim();
      if (who) call("/api/bank/block", { borrower: who, blocked: $("bank-who-on").value === "1" }, "Gespeichert");
    }
  });
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-bank]");
    if (!b) return;
    if (b.dataset.bank === "release") call("/api/bank/rate", { rate: null }, "Leitzins wieder beim Bankchef");
    if (b.dataset.bank === "freeze") call("/api/bank/block", { frozen: b.dataset.frozen !== "1" }, "Gespeichert");
  });

  return { render };
})();
