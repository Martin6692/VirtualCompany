# Zentralbank, Kredite, Sparen

Code: `virtualcompany/master/bank.py`. Die Bank läuft nur im Master. Zielbild siehe [Grundidee](05-grundidee.md), Ledger siehe [Master-Software](02-master-software.md).

## Geldfluss im Ledger

Alles ist normale doppelte Buchführung, die Summe aller Salden bleibt 0 (`tests/test_bank.py` prüft das nach jedem Szenario).

| Vorgang | Buchung | Art |
|---|---|---|
| Kreditauszahlung (Geldschöpfung) | `system:zentralbank` → Kreditnehmer | `loan_disburse` |
| Tilgung (Geldvernichtung) | Kreditnehmer → `system:zentralbank` | `loan_repay` |
| Kreditzinsen | Kreditnehmer → `system:zentralbank` | `loan_interest` |
| Pfändung bei Ausfall (Firmen, Städte) | Kreditnehmer → `system:zentralbank` | `loan_recovery` |
| Einzahlung / Abhebung Sparkonto | Eigentümer ↔ `bank:spar:<konto>` | `savings_deposit` / `savings_withdraw` |
| Sparzinsen | `system:zentralbank` → Sparkonto | `savings_interest` |

Das (negative) Konto der Zentralbank ist die Geldmenge, die sie netto in die Welt gesetzt hat. Die Bilanz (`/api/bank`) zeigt Forderungen, Spareinlagen, netto geschaffenes Geld, Zinsertrag, gezahlte Sparzinsen, Abschreibungen und das Ergebnis. Abgeschriebene Kredite vernichten kein Geld (das Geld ist ausgegeben); sie stehen als Verlust der Bank in der Bilanz.

## Zinsen und Zeit

Zinssätze sind **Jahreszinsen**. Ein Weltjahr hat `year_days` Weltage (Standard **30**, die Welt ist verdichtet). Raten und Sparzinsen werden **einmal pro Weltag** abgerechnet (24 Ticks bei 60 Minuten pro Tick).

- **Leitzins:** Start 4 %, Grenzen 0 bis 12 %.
- **Sparzins:** 60 % des Leitzinses.
- **Kreditzins:** Leitzins + Risikoaufschlag (`(100 - Bonität)/100 × 10 %`) + Aufschlag je Art (Bürger 2 %, Firma 1 %, Stadt/Staat 0).
- **Tilgung:** Annuität, feste Rate pro Weltag, Zins fest bei Vergabe.

## Bonität und Vergabe

Kreditnehmer: **Firmen** (`firma`), **Städte** (`stadt`, Stadtkasse), **Bürger** (`buerger`, über das Haushaltskonto der Stadt) und der **Staat** (nur per Leitstelle, ohne Prüfung).

```
Deckung  = (Vermögen × 0,5 + Einkommen/Tag × Laufzeit × Anteil) / (Altschulden + Antrag)
Bonität  = min(100, Deckung × 50) − 25 × frühere Ausfälle − 10 × überfällige Kredite
```

Vermögen ist Kontostand plus Sparkonto (bei Bürgern das gemeldete Bargeld). Einkommen sind die Einnahmen der letzten bis zu drei Tage ohne Kredit-, Spar- und Startgeld (bei Bürgern der vom Master geprüfte Lohn laut Arbeitsvertrag). Anteil: 40 % (Firma, Stadt, Staat) bzw. 30 % (Bürger).

Eine Zusage braucht: Bonität ≥ Mindestbonität (Standard 40), Rate ≤ max(Einkommen × Anteil, Kontostand/10), Gesamtvolumen ≤ 60 % der Geldmenge in der Welt, höchstens 3 offene Kredite, keine überfälligen Raten, Betrag ab 10,00 €, Laufzeit 2 bis 90 Tage. Reicht es nicht für die volle Summe, bietet die Bank 75 % oder 50 % an (`partial`).

## Mahnwesen

Wird die Rate am Fälligkeitstag nicht bezahlt: Zinsen werden dem Kredit zugeschlagen, **Mahnung 1**, nach einem Weltag **Mahnung 2**, nach einem weiteren die **Insolvenzmeldung**: Restguthaben von Firmen und Städten wird gepfändet, der Rest abgeschrieben, der Kredit steht auf `ausgefallen`, ein Eintrag landet in `bank.insolvencies` (und im Log als Fehler), und der Knoten bekommt `credit_result` mit `insolvency`. Spätere Zahlung vor dem dritten Ausbleiben setzt den Kredit zurück auf `laufend`. Eine künftige Gerichtsfigur kann `World.on_insolvency(entry)` definieren; die Bank ruft sie dann auf.

## Der Bankchef

Einmal pro Weltag entscheidet der Chef über Leitzins, Mindestbonität und eine Notiz.

- **Regeln (Standard, `RuleBankStrategist`):** Preise über dem Richtwert (mittlerer Marktpreis / `base_price`) → Zins rauf, darunter → runter, stabil → Zins nähert sich dem Normalwert; Kreditvolumen nahe der Obergrenze oder hohe Ausfallquote → Zins und Mindestbonität rauf.
- **Sprachmodell (`OllamaBankStrategist`):** gleiches Muster wie bei den Firmenchefs. Läuft im Hintergrund, bekommt Lage und Regelvorschlag, darf den Zins höchstens um 1 Prozentpunkt verschieben (Grenzen 0 bis 12 %, Bonität 25 bis 70), bei Fehlern oder Unsinn gilt der Regelvorschlag. Einbinden: `world.bank.strategist = OllamaBankStrategist(client=OllamaClient(...))`. Standardmäßig ist noch keine Kommandozeilenoption verdrahtet.

## Eingriffe der Leitstelle

Reiter **Bank** (`static/bank.js`): Leitzins von Hand setzen (der Bankchef darf ihn dann nicht mehr ändern, „Freigeben“ gibt ihn zurück), einzelne Kreditnehmer sperren, alle neuen Kredite sperren.

## API

| Aufruf | Zweck |
|---|---|
| `GET /api/bank` | Stand: Zinsen, Volumen, Bilanz, Kredite, Insolvenzen, Sparkonten, Zinsverlauf (auch unter `/api/state` → `bank`) |
| `GET /api/bank/loans?status=offen\|laufend\|gemahnt\|getilgt\|ausgefallen&borrower=` | Kreditliste |
| `POST /api/bank/rate` `{"rate": 0.035}` / `{"rate": null}` | Leitzins setzen / dem Bankchef zurückgeben |
| `POST /api/bank/block` `{"frozen": true}` / `{"borrower": "firma-1", "blocked": true}` | Vergabe sperren |
| `POST /api/bank/loans` `{"account": "system:staat", "amount": 1000000, "term_days": 14}` | Kredit ohne Prüfung (Firma, Stadtkasse, Staat) |

## Nachrichten (`common/messages.py`)

- `apply_credit` (Knoten → Master): `{kind: firma|stadt|buerger, account | city+cid, amount, term_days, purpose, wealth}`. Antwort als `result` mit `approved`, `amount`, `rate`, `installment`, `score`, `loan`, `reason`. Die Auszahlung ist schon gebucht.
- `savings` (Knoten → Master): `{account, action: deposit|withdraw, amount}`. Antwort: `savings_balance`.
- `credit_result` (Master → Knoten): `{event: installment|paid_off|reminder|insolvency|savings_interest, loan, amount, outstanding, ...}`; Bürgerkredite tragen `city` und `cid`. Hook `NodeBase.on_credit_result`.

Ein Knoten darf nur für eigene Konten sprechen, wie bei allen Anfragen.

## Anbindung

- `World`: `self.bank = Bank(self)`, `bank.setup()`, `bank.step(tick)` / `bank.publish(...)` im Takt, `handle()` für `apply_credit`/`savings`, `snapshot()["bank"]`.
- **Firma** (`firm/node.py`): `_maybe_apply_credit` beantragt einen Kredit, wenn das Geld für zwei Tageslöhne plus geplante Einkäufe fehlt (Sperrfrist 48 Ticks). Kreditgeld und Tilgung zählen nicht als Gewinn, Gewinnsteuer wird nur auf den Überschuss nach Abzug der Schulden erhoben.
- **Stadt** (`city/node.py`): `request_credit(city, cid, amount, ...)` für Bürger. Raten zieht der Master vom Haushaltskonto, die Börse des Bürgers folgt über `credit_result`. Bekannte Grenze: Der Master kennt nur den Kontostand des Haushaltskontos, nicht die Börse des Einzelnen; Bürgerkredite werden darum ohne Pfändung abgeschrieben.

## Persistenz

`Bank.to_state()` / `from_state()`; der Zustand steht als JSON in der Ledger-Meta (`bank`), wird bei Änderungen und alle 12 Ticks gespeichert und beim Start geladen. Er ist damit Teil jeder Sicherung der Datenbank. Beendete Kredite bleiben bis 200 Stück in der Liste.

## Steuer und Bürgergeld über die Zentralfirmen

Lohnsteuer, Gewinnsteuer (Zweck `steuer`) und Arbeitslosengeld/Bürgergeld (Zweck `buergergeld`) laufen über die Zentralfirmen: `Central.route_tax` (Finanzamt Steuer-Schlau: Zahler, Finanzamt, Stadtkasse) und `Central.route_benefit` (Harz-IV-Bank: Stadtkasse, Harz-IV-Bank, Haushalte). Jede Weiterleitung ist **eine** Ledger-Transaktion (`Ledger.transfer_via`, Buchungsarten `tax`/`tax_transfer` und `benefit_in`/`benefit`); der Saldo der Zentralfirma bleibt unverändert, Zahler und Empfänger haben dasselbe Ergebnis wie bei einer direkten Überweisung (Test: identische Salden mit und ohne Umweg, Summe aller Salden 0). Die Lohnsteuer bucht `LaborMarket.tax_router`; Knoten geben bei `transfer` das Feld `purpose` mit. Ist die Zentralfirmen-Ebene aus (`[central] enabled = false`), wird direkt gebucht. Die Beträge stehen in `central.firms[...].stats` (`durchgeleitet`, `buchungen`).

## Offen

- Der Bankchef ist noch keine ansprechbare Person im Chat (Gespräche laufen heute nur zu Knoten).
- Bürger nehmen Kredite jetzt selbst auf (Entscheidung `kredit` des Bürger-Geists, `city/outcomes.py`, siehe [Bürger-Geist](08-buerger-geist.md)); Sparen entscheiden sie noch nicht (`savings` steht bereit).
- Sparkonten für einzelne Bürger gibt es nur als Haushaltskonto der Stadt.
- Kommandozeilenoption für das Bankmodell, Zinsen/Laufzeiten in `welt.toml`.
