// Playwright-Rauchtest der Oberflächen gegen einen laufenden Master (Aufruf aus tests/test_ui_browser.py).
//   node tests/ui_smoke.js <url> [--shots <ordner>] [--actions]
// Gibt am Ende eine JSON-Zeile {"failures": [...], "checks": n} aus. Kein Netz außer <url>.
const { chromium } = require("playwright");

const args = process.argv.slice(2);
const base = args[0];
const opt = (name) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null; };
const shots = opt("--shots");
const actions = args.includes("--actions");
const failures = [];
let checks = 0;
const check = (ok, what) => { checks++; if (!ok) failures.push(what); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function newPage(browser, width, scheme) {
  const ctx = await browser.newContext({ viewport: { width, height: width < 600 ? 800 : 900 }, deviceScaleFactor: 1, colorScheme: scheme || "light" });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") failures.push(`console.${m.type()} (${width}px): ${m.text()}`); });
  page.on("pageerror", (e) => failures.push(`pageerror (${width}px): ${e.message}`));
  page.on("requestfailed", (r) => failures.push(`Anfrage fehlgeschlagen: ${r.url()}`));
  page.on("response", (r) => { if (r.status() >= 400 && !r.url().includes("/api/chat")) failures.push(`HTTP ${r.status()}: ${r.url()}`); });
  // Nichts außerhalb des Masters laden
  await page.route("**/*", (route) => (route.request().url().startsWith(base) ? route.continue() : (failures.push(`externe Anfrage: ${route.request().url()}`), route.abort())));
  return page;
}

const overflow = (page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
// Welche Bilder in docs/screenshots landen (klein halten): Variante -> Seiten
const WANT = {
  "desktop-hell": ["uebersicht", "rechner", "vermoegen", "gericht", "katalog", "kiosk-firma", "kiosk-stadt"],
  "desktop-dunkel": ["uebersicht", "rechner", "kiosk-firma"],
  "handy-hell": ["uebersicht", "rechner", "kiosk-stadt"],
  "handy-dunkel": ["uebersicht", "kiosk-firma"],
};
const shot = async (page, tag, name) => {
  if (shots && (WANT[tag] || []).includes(name)) await page.screenshot({ path: `${shots}/${tag}-${name}.png`, fullPage: false });
};

async function tabsAndKiosks(browser, width, scheme, tag) {
  const page = await newPage(browser, width, scheme);
  await page.goto(base + "/");
  const tabs = await page.$$eval("[data-tab]", (els) => els.map((e) => e.dataset.tab));
  check(tabs.length >= 14, `Reiter: ${tabs.length}`);
  for (const t of tabs) {
    await page.click(`[data-tab="${t}"]`);
    await sleep(900);
    const txt = await page.$eval("main .panel:not([hidden])", (e) => e.innerText);
    check(!/Noch nicht verfügbar|NaN|undefined|\[object/.test(txt), `${tag} Reiter ${t}: Platzhaltertext oder NaN`);
    check((await overflow(page)) <= 0, `${tag} Reiter ${t}: horizontaler Überlauf`);
    await shot(page, tag, t);
  }
  for (const u of ["/firma/1", "/stadt/1"]) {
    await page.goto(base + u);
    await sleep(1800);
    const txt = await page.evaluate(() => document.body.innerText);
    check(!/NaN|undefined|\[object/.test(txt), `${tag} ${u}: NaN/undefined im Text`);
    check((await overflow(page)) <= 0, `${tag} ${u}: horizontaler Überlauf`);
    await shot(page, tag, `kiosk-${u.slice(1, 6)}`);
  }
  await page.context().close();
}

async function runActions(browser) {
  const page = await newPage(browser, 1280);
  await page.goto(base + "/#rechner");
  await sleep(1500);
  const queued = async () => (await page.$$('#queue .entity:has(button[data-m="reject"])')).length;
  const q0 = await queued();
  check(q0 >= 2, `Warteschlange hat ${q0} Rechner`);
  // Freigeben (nächster freier Platz)
  await page.click('#queue button[data-m="approve"]');
  await sleep(1800);
  check((await queued()) === q0 - 1, "Freigeben: Rechner verlässt die Warteschlange");
  // Ablehnen mit Dialog
  await page.click('#queue button[data-m="reject"]');
  await page.click("#dlg-yes");
  await sleep(1800);
  check((await queued()) === q0 - 2, "Ablehnen: Rechner verlässt die Warteschlange");
  // Umsetzen: Platz freigeben
  const rows = (await page.$$("#machines tbody tr")).length;
  check(rows >= 3, `zugeteilte Rechner: ${rows}`);
  await page.selectOption('#machines select[data-machine]', "__none");
  await page.click('#machines button[data-m="assign"]');
  await page.click("#dlg-yes");
  await sleep(1800);
  check((await queued()) >= 1, "Umsetzen: Rechner wartet wieder");
  check(/lobby|Wartet/i.test(await page.$eval("#phase", (e) => e.textContent)), "Phase Lobby vor dem Start");
  // Lobby -> Start
  await page.click("#btn-start");
  await sleep(2500);
  check((await page.$eval("#phase", (e) => e.textContent)).includes("Läuft"), "Start: Phase Läuft");
  // Weltgeschwindigkeit: Regler schickt /api/sim/speed, Anzeige folgt dem Master, Fehler werden angezeigt
  await page.click('[data-tab="uebersicht"]');
  const setMpwh = (v) => page.evaluate((val) => {
    const el = document.getElementById("mpwh");
    el.value = val; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true }));
  }, String(v));
  const sent = page.waitForResponse((r) => r.url().endsWith("/api/sim/speed") && r.request().method() === "POST");
  await setMpwh(4);
  const resp = await (await sent).json();
  check(resp.ok === true && Math.abs(resp.minutes_per_world_hour - 4) < 0.01, "Weltgeschwindigkeit: Master übernimmt 4 min je Weltstunde");
  await sleep(1800);
  check(Math.abs(Number(await page.$eval("#mpwh", (e) => e.value)) - 4) < 0.01, "Weltgeschwindigkeit: Regler zeigt den Wert des Masters");
  check((await page.$eval("#mpwh-label", (e) => e.textContent)).includes("4"), "Weltgeschwindigkeit: Anzeige zeigt 4");
  check(((await page.$eval("#mpwh-error", (e) => e.textContent)) || "") === "", "Weltgeschwindigkeit: kein Fehler bei gültigem Wert");
  await page.route("**/api/sim/speed", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: false, error: "Testfehler vom Master" }) }));
  await setMpwh(8);
  await sleep(800);
  check((await page.$eval("#mpwh-error", (e) => e.textContent)).includes("Testfehler vom Master"), "Weltgeschwindigkeit: Fehler des Masters wird angezeigt");
  await page.unroute("**/api/sim/speed");
  await setMpwh(1);
  await sleep(1200);
  check(((await page.$eval("#mpwh-error", (e) => e.textContent)) || "") === "", "Weltgeschwindigkeit: Fehler verschwindet beim nächsten Setzen");
  // Spielstand anlegen, laden, löschen
  await page.click('[data-tab="spielstaende"]');
  await page.fill("#save-name", "Rauchtest");
  await page.click('#save-form button[type="submit"]');
  await sleep(3000);
  const row = page.locator("#saves tbody tr").filter({ has: page.locator("strong", { hasText: /^Rauchtest$/ }) });
  const hasSave = async () => (await row.count()) === 1;
  check(await hasSave(), "Spielstand angelegt");
  await row.locator('button[data-do="load"]').click();
  await page.click("#dlg-yes");
  await sleep(3000);
  await page.click('[data-tab="spielstaende"]');
  await row.locator('button[data-do="del"]').click();
  await page.click("#dlg-yes");
  await sleep(1800);
  check(!(await hasSave()), "Spielstand gelöscht");
  // Warnungen wegklicken
  await page.click('[data-tab="warnungen"]');
  await sleep(1200);
  const w0 = (await page.$$("#warnings li")).length;
  if (w0) {
    await page.click("#warn-clear");
    await sleep(2200);
    check((await page.$$("#warnings li")).length === 0, "Alle Warnungen weggeklickt");
  }
  // Ereignis auslösen
  await page.click('[data-tab="ereignisse"]');
  await sleep(800);
  await page.click('#event-form button[type="submit"]');
  await sleep(1800);
  check((await page.$$("#events-active li:not(.empty)")).length >= 1, "Ereignis ausgelöst und aktiv");
  // Bank: Leitzins
  await page.click('[data-tab="bank"]');
  await sleep(800);
  await page.fill("#bank-rate", "3,5");
  await page.click('#bank-rate-form button[type="submit"]');
  await sleep(2000);
  check((await page.$eval("#bank-kpis", (e) => e.innerText)).includes("3,50"), "Leitzins von Hand gesetzt");
  // Stadt-Kiosk: Bürger fragen (nach dem Laden ist die Welt pausiert: weiterlaufen lassen)
  await page.click("#btn-start");
  await sleep(2500);
  await page.goto(base + "/stadt/1");
  await sleep(2500);
  check((await page.$$("#persons .person")).length >= 1, "Bürgerliste gefüllt");
  await page.fill("#citizen-no", "42");
  await page.click('#citizen-form button[type="submit"]');
  await page.fill("#chat-input", "Wie geht es dir?");
  await page.click('#chat-form button[type="submit"]');
  await sleep(3500);
  check((await page.$$("#chat-log .msg.agent")).length >= 1, "Bürger antwortet im Chat");
  await page.context().close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    await tabsAndKiosks(browser, 1280, "light", "desktop-hell");
    if (shots) await tabsAndKiosks(browser, 1280, "dark", "desktop-dunkel");
    await tabsAndKiosks(browser, 390, "light", "handy-hell");
    if (shots) await tabsAndKiosks(browser, 390, "dark", "handy-dunkel");
    if (actions) await runActions(browser);
  } catch (e) {
    failures.push(`Ausnahme: ${e.message}`);
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify({ failures: [...new Set(failures)], checks }));
})();
