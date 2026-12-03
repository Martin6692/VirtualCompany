# Wirtschaftsbalance (120 Weltage)

Stand 2026-12-02. Werkzeug: `scripts/balance.py` (rechnet die Welt im Speicher durch, ohne Redis und Browser; Bürger-Geist, Lebenslauf, Gespräche, Bank, Insolvenz, Zentralfirmen und Ereignisse sind an). Ein Tick ist eine Weltstunde, 120 Tage dauern etwa drei Minuten Rechenzeit.

```bash
PYTHONPATH=. python scripts/balance.py --config config/welt-voll.toml --days 120 --every 10 [--seed 1] [--markdown]
PYTHONPATH=. python scripts/balance.py --days 120 --stress     # Stresslauf mit Insolvenz und Neugründung
```

Der Lauf endet mit Exit-Code 1, wenn die Ledger-Summe je ≠ 0 war, die Bevölkerung unter 60 % fällt oder über 200 % steigt, die Stimmung in der zweiten Hälfte im Schnitt unter 40 oder die Arbeitslosigkeit über 50 % liegt, das Realgeld (Firmen, Haushalte, Stadtkassen) auf unter 40 % fällt oder sich verdreifacht, oder ein Preis außerhalb 0,2 bis 5 mal Richtwert landet. Ein 30-Tage-Rauchtest steht in `tests/test_balance_defaults.py`.

## Kennzahlen

- **Stimmung:** Durchschnitt über alle Bürger (0 bis 100).
- **Arbeitsl.:** Arbeitslose unter den Menschen im Arbeitsalter (18 bis 66); Kinder und Rentner zählen nicht mit.
- **Firmen €:** Summe und kleinster Kontostand der fünf Firmen (Euro).
- **x-Spalten:** Marktpreis geteilt durch Richtwert (`base_price`).
- **Zins, Kredite €, Ausf.:** Leitzins, offenes Kreditvolumen, ausgefallene Kredite (kumuliert).
- **Insolv., Neugr., frei:** Insolvenzverfahren (kumuliert), derzeit von Bürgern geführte Neugründungen, freie Firmenplätze.
- **Real €:** Firmen plus Haushaltskonten plus Stadtkassen. **Zentral €:** Konten der Zentralfirmen. Beides zusammen ist das „Geld im Umlauf“ der Leitstelle.
- **Ledger:** Summe aller Salden, muss 0 sein.

## Ausgangslage (vor der Abstimmung)

Mit den alten Vorgaben (`welt-voll.toml` ohne Kindergeld, Strom-Richtwert 25) sah der Lauf über 240 Tage so aus:

| Tag | Stimmung | Firmen € Summe | Stadtwerke € | Zins | Strom x | Verzweifelte Bürger |
|---|---|---|---|---|---|---|
| 0 | 78,7 | 100.000 | 20.000 | 4,0 % | 1,00 | 0 |
| 20 | 65,3 | 95.151 | 17.895 | 0,0 % | 0,64 | – |
| 120 | 55,6 | 86.844 | 12.617 | 0,0 % | 0,64 | – |
| 240 | 47,5 | 80.916 | 10.180 | 0,0 % | 0,68 | 60 von 199 |

Zwei Befunde, beide schleichend statt abrupt (also keine Explosion, aber eine Abwärtsspirale):

1. **Kinder verarmen.** Die Stimmung der Erwachsenen blieb bei 64 bis 70, die von Kindern und Schülern fiel auf 24 bis 36 (Hunger, Energie, Kleidung bei 60 bis 80). Taschengeld kommt nur aus dem Haushaltskonto, und das füllen nur Erwachsene über ihrer Reserve; in Haushalten mit Arbeitslosen oder schlecht bezahlten Eltern blieb das Konto bei 0 (am Tag 100: 11 von 19 Haushalten mit Kindern in Lindenfeld), während auf den Konten der anderen Haushalte zusammen 30.000 € lagen. Mit jeder Geburt (die Bevölkerung wuchs in 240 Tagen von 160 auf 199) sank der Durchschnitt weiter.
2. **Strom war überversorgt.** Die Stadtwerke erzeugen 800 kWh je Tick, der Preis pendelte bei 0,64 mal Richtwert. Das drückte die Stadtwerke (halbes Kapital in 240 Tagen) und, weil der Bankchef nach dem mittleren Preis gegenüber dem Richtwert entscheidet, den Leitzins auf 0 % („Preise deutlich unter Richtwert“): Kredite wurden nie nachgefragt, der Zins war ohne Wirkung.

## Was geändert wurde (nur Vorgaben, kein Umbau)

| Stelle | Vorher | Nachher | Grund |
|---|---|---|---|
| `[life] child_benefit` (neu, `config.py`, Vorgabe) | – | 0,5 | Kindergeld aus der Stadtkasse: je Kind und Schüler und Tick der halbe Satz des Arbeitslosengelds, nie mehr als in der Kasse ist; `0` schaltet es ab. Kleiner Code-Zusatz in `CityEngine.pay_benefits`, Geld wandert nur Stadtkasse → Taschengeld der Kinder, die Ledger-Summe bleibt 0 |
| `config/welt-voll.toml` Strom `base_price` | 25 | 16 | Richtwert beim tatsächlichen Gleichgewicht, damit der Preisindex der Bank nicht dauerhaft unter 1 liegt |

Verworfen, weil kaum Wirkung: niedrigere `pocket_reserve` (4000 oder 2000) mit höherem `pool_share` (0,5) und `topup_floor` 4000: Stimmung nach 120 Tagen 55,6 bis 57,6 (alt: 55,6); ein Kindergeld von 1,0 statt 0,5: 65,3 statt 63,9 bei etwas höherer Arbeitslosigkeit (die Stadtkasse wird stärker belastet). Mit 0,5 ist die Stimmung stabil, ohne die Kasse zu überfordern.

## Ergebnis: Beispielwelt, Seed 1, 120 Tage

| Tag | Einw. | Stimmung | Arbeitsl. | Firmen € Summe | Firmen € min | Zins | Kredite € | Ausf. | Insolv. | Neugr. | frei | Real € | Zentral € | Ledger | getreid x | mehl x | brot x | strom x | kleidun x | kinokar x |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 160 | 78.7 | 15% | 100,000 | 20,000 | 4.0% | 0 | 0 | 0 | 0 | 0 | 180,000 | 230,000 | 0 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| 10 | 162 | 67.1 | 22% | 98,329 | 19,380 | 4.3% | 0 | 0 | 0 | 0 | 0 | 180,000 | 256,000 | 0 | 1.00 | 0.96 | 0.96 | 0.94 | 1.00 | 1.01 |
| 20 | 164 | 66.0 | 20% | 97,471 | 18,604 | 3.6% | 0 | 0 | 0 | 0 | 0 | 180,000 | 282,000 | 0 | 1.00 | 0.97 | 0.97 | 1.00 | 1.01 | 1.08 |
| 30 | 167 | 65.8 | 25% | 96,378 | 18,077 | 1.4% | 0 | 0 | 0 | 0 | 0 | 180,000 | 308,000 | 0 | 1.00 | 0.95 | 0.93 | 0.94 | 0.90 | 0.95 |
| 40 | 169 | 67.1 | 20% | 96,213 | 17,805 | 0.9% | 0 | 0 | 0 | 0 | 0 | 180,000 | 334,000 | 0 | 1.00 | 0.95 | 0.95 | 1.06 | 0.94 | 1.03 |
| 50 | 170 | 66.8 | 21% | 95,297 | 17,680 | 1.4% | 0 | 0 | 0 | 0 | 0 | 180,000 | 360,000 | 0 | 1.00 | 0.94 | 0.92 | 0.94 | 0.98 | 1.01 |
| 60 | 172 | 63.5 | 26% | 95,115 | 17,664 | 0.4% | 0 | 0 | 0 | 0 | 0 | 180,000 | 386,000 | 0 | 1.00 | 0.94 | 0.90 | 1.06 | 0.98 | 0.96 |
| 70 | 172 | 66.4 | 25% | 95,166 | 17,944 | 0.9% | 0 | 0 | 0 | 0 | 0 | 180,000 | 412,000 | 0 | 1.00 | 0.97 | 0.97 | 0.94 | 1.02 | 1.02 |
| 80 | 175 | 66.4 | 19% | 95,484 | 18,273 | 1.8% | 0 | 0 | 0 | 0 | 0 | 180,000 | 438,000 | 0 | 1.00 | 0.96 | 0.94 | 0.94 | 0.99 | 1.01 |
| 90 | 174 | 66.8 | 17% | 95,560 | 18,285 | 2.8% | 0 | 0 | 0 | 0 | 0 | 180,000 | 464,000 | 0 | 1.00 | 0.96 | 0.93 | 1.00 | 1.14 | 1.02 |
| 100 | 175 | 65.7 | 21% | 95,458 | 18,147 | 3.3% | 0 | 0 | 0 | 0 | 0 | 180,000 | 490,000 | 0 | 1.00 | 0.97 | 0.93 | 1.00 | 0.96 | 1.02 |
| 110 | 179 | 66.1 | 26% | 95,690 | 17,981 | 2.8% | 0 | 0 | 0 | 0 | 0 | 180,000 | 515,210 | 0 | 1.00 | 0.93 | 0.91 | 0.94 | 0.84 | 0.99 |
| 120 | 183 | 63.9 | 24% | 95,978 | 17,821 | 1.9% | 0 | 0 | 0 | 0 | 0 | 180,000 | 539,053 | 0 | 1.00 | 0.93 | 0.90 | 0.94 | 0.91 | 1.02 |

Firmenkonten am Ende: Bauernhof 19.944 €, Bäckerei 20.335 €, Stadtwerke 20.012 €, Schneiderei 17.821 €, Kino 17.865 €. Bedürfnispegel (0 satt, 100 Not): Hunger 31, Energie 52, Kleidung 34, Freizeit 29; 5 verzweifelte Bürger von 183; 25 Geburten, 2 Todesfälle.

Befund: stabil. Die Stimmung pendelt nach den ersten Tagen (Startwerte sind frisch gesättigt) um 64 bis 67, die Arbeitslosigkeit im Arbeitsalter um 17 bis 26 %, die Firmenkonten verlieren in den ersten 40 Tagen 4 % und liegen danach flach, die Preise bleiben bei 0,84 bis 1,14 mal Richtwert (Mehl und Brot meist 0,9 bis 0,97, also ausreichendes Angebot), der Leitzins schwankt zwischen 0,4 und 4,3 %. **Real € bleibt exakt 180.000**: Kein Geld entsteht und keines geht verloren, die Bevölkerung wächst durch Geburten um 14 %. Die Ledger-Summe ist in jeder Zeile 0.

### Weitere Seeds (Tag 120)

| Seed | Einwohner | Stimmung | Arbeitsl. | Firmen € Summe | Verzweifelte | Geburten/Tode |
|---|---|---|---|---|---|---|
| 1 | 183 | 63,9 | 24 % | 95.978 | 5 | 25 / 2 |
| 2 | 184 | 65,0 | 19 % | 96.066 | 0 | 24 / 0 |
| 3 | 188 | 63,2 | 25 % | 95.711 | 7 | 29 / 1 |

## Stresslauf: Insolvenz und Neugründung

`--stress` setzt das Startkapital von Schneiderei und Kino auf 1.500 € und löst am Tag 5, 30, 31 und 60 eine Wirtschaftskrise aus (Nachfrage 0,6 mal für 72 Stunden).

| Tag | Einw. | Stimmung | Arbeitsl. | Firmen € Summe | Firmen € min | Zins | Kredite € | Ausf. | Insolv. | Neugr. | frei | Real € | Zentral € | Ledger | getreid x | mehl x | brot x | strom x | kleidun x | kinokar x |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 160 | 78.7 | 15% | 63,000 | 1,500 | 4.0% | 0 | 0 | 0 | 0 | 0 | 143,000 | 230,000 | 0 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| 10 | 164 | 66.2 | 23% | 62,110 | 925 | 5.8% | 0 | 0 | 0 | 0 | 0 | 143,000 | 256,000 | 0 | 1.00 | 0.95 | 0.93 | 1.00 | 1.00 | 1.02 |
| 20 | 166 | 65.4 | 26% | 61,382 | 981 | 4.6% | 0 | 0 | 0 | 0 | 0 | 143,000 | 282,000 | 0 | 1.00 | 0.96 | 0.94 | 1.00 | 0.93 | 1.06 |
| 30 | 170 | 65.2 | 25% | 61,049 | 952 | 4.0% | 0 | 0 | 0 | 0 | 0 | 143,000 | 308,000 | 0 | 1.00 | 0.95 | 0.93 | 1.00 | 0.90 | 1.06 |
| 40 | 172 | 67.1 | 15% | 61,644 | 723 | 5.3% | 0 | 0 | 0 | 0 | 0 | 143,000 | 334,000 | 0 | 1.00 | 0.94 | 0.90 | 0.94 | 0.96 | 1.03 |
| 50 | 173 | 64.9 | 31% | 61,351 | 435 | 3.2% | 0 | 0 | 0 | 0 | 0 | 143,000 | 360,000 | 0 | 1.00 | 0.94 | 0.90 | 0.94 | 1.04 | 0.98 |
| 60 | 175 | 66.6 | 26% | 61,315 | 264 | 2.2% | 141 | 0 | 0 | 0 | 0 | 143,141 | 386,000 | 0 | 1.00 | 0.94 | 0.90 | 0.94 | 0.99 | 0.98 |
| 70 | 178 | 66.0 | 26% | 61,535 | 207 | 3.9% | 158 | 0 | 0 | 0 | 0 | 143,155 | 412,000 | 0 | 1.00 | 0.96 | 0.95 | 0.94 | 1.00 | 1.05 |
| 80 | 179 | 66.1 | 15% | 61,530 | 61 | 3.7% | 41 | 0 | 0 | 0 | 0 | 143,036 | 438,000 | 0 | 1.00 | 0.97 | 0.95 | 1.12 | 0.98 | 1.08 |
| 90 | 181 | 64.8 | 24% | 61,219 | 0 | 5.1% | 0 | 3 | 1 | 0 | 1 | 143,027 | 464,000 | 0 | 1.00 | 0.96 | 0.91 | 1.00 | 1.09 | 1.06 |
| 100 | 185 | 63.6 | 20% | 62,448 | 666 | 7.3% | 728 | 3 | 1 | 1 | 0 | 143,746 | 490,000 | 0 | 1.00 | 0.93 | 0.92 | 0.94 | 2.54 | 0.99 |
| 110 | 188 | 64.4 | 22% | 62,506 | 554 | 7.9% | 481 | 3 | 1 | 1 | 0 | 143,465 | 515,210 | 0 | 1.00 | 0.95 | 0.97 | 0.94 | 0.97 | 1.04 |
| 120 | 189 | 63.3 | 22% | 61,984 | 430 | 7.0% | 220 | 3 | 1 | 1 | 0 | 143,183 | 539,053 | 0 | 1.00 | 0.93 | 0.96 | 1.00 | 1.04 | 1.06 |

Verlauf: Die beiden dünnen Firmen schrumpfen, nehmen ab Tag 60 Kredite auf (Mahnung 1 für Raten der Schneiderei im Log), die Bank hebt den Leitzins bis 7,9 %. Am Tag 84 (Tick 2016) geht die **Schneiderei Faden** zahlungsunfähig (Lohnrückstand), das Gericht entlässt die Beschäftigten, der Platz wird frei; kurz darauf gründet ein Bürger dort „Ostermann Kleidung“ (Neugr. 1). Für Kleidung gab es in der Lücke einen einmaligen Preisausschlag (2,54 mal Richtwert bei Tag 100), danach liegt sie wieder bei 1. Stimmung (63 bis 67), Arbeitslosigkeit und die übrigen Preise blieben unberührt, Real € blieb konstant. Befund: stabil, die Einzelpleite wird aufgefangen.

## Fortsetzung: Wirtschaft im Kreislauf (240 bis 360 Tage)

Auftrag: Zentralfirmen zahlen zurück, Arbeitsplätze wachsen mit der Bevölkerung, Firmen investieren auf Kredit, Insolvenzen und Wettbewerb im Normalbetrieb. Messung mit `scripts/balance.py --days 360 --every 30 --seed N` (Beispielwelt) und `--config config/welt-wettbewerb.toml --days 240`.

### Was geändert wurde

| Stelle | Änderung |
|---|---|
| `master/central.py`, `[central]` | **Rückfluss.** Die Tagesgebühr kommt aus dem Kreislauf (`fee_source = "cities"`: Staatsguthaben, dann Stadtkassen, höchstens `fee_cap` = 5 % der Kasse je Tag). `wage_share` = 70 % der Einnahmen gehen als Löhne an die Haushaltskonten (je Stadt eine Sammelüberweisung nach Einwohnern, Lohnsteuer an die Stadtkasse), `dividend_share` = 2 % pro Tag des Kontostands über `reserve_days` = 30 Tagesgebühren als Bonus. `fee_source = "state"` stellt die alte Geldschöpfung wieder her |
| `[life]` `birth_unemployment_limit` = 0,3, `housing_capacity` = 1,5 | Geburtenrate fällt linear auf 0 bei 30 % Arbeitslosigkeit (Dämpfung ab 15 %) und ab 80 % des Wohnraums (1,5 mal Startbevölkerung der Stadt) |
| `firm/strategy.py` | Ausbau der Anlage (Kapazität) nur, wenn: Auslastung ≥ 75 %, Nachfragedruck (ausverkauft oder Lager unter 12 Ticks Absatz), kein Tagesverlust, alle Stellen der Anlage ausgeschrieben und zu 85 % besetzt, Bewerber da, Amortisation (Wertschöpfung je Arbeitseinheit minus Lohn) unter 100 Tagen. Bis 5 % des Kontostands bar, sonst auf Kredit (`credit`, Schulden höchstens 1,5 mal Kontostand) |
| `firm/node.py` | Kredit für Investitionen: erst `apply_credit` (45 Tage), bei Zusage die Idee `investment`. Preisuntergrenze bei vollem Lager 85 % statt 60 % der Stückkosten (`PRICE_FLOOR_STOCKED`, Bremse für Preiskämpfe zwischen Wettbewerbern) |
| `city/node.py` | Neugründer: 20 statt 8 Bürger werden angesehen, Mindestersparnis 10 % statt 20 % des Gründungskapitals (sonst blieb ein freier Platz bei armer Bevölkerung lange leer) |
| `config/welt-voll.toml` | `investment_cost_per_labor` 3.000 € auf 1.500 € (Amortisation 50 bis 100 Tage) |
| `config/welt-wettbewerb.toml` (neu) | zehn Firmen, je Produkt zwei Anbieter, Kapazität halbiert (Summe der Stellen etwa gleich) |

### Messwerte, Beispielwelt, 360 Tage, 3 Seeds

Vorher (alter Stand, Seed 1): Zentral € 230.000 auf 930.000 (+304 %, Geldsenke), Stimmung 66 auf 45, Arbeitslosigkeit 11 bis 26 %.

| Seed | Einw. T0 / T360 | Stimmung T360 | Arbeitsl. T120 / T240 / T360 | Real € (Tag 0 / 360) | Zentral € (0 / 360) | Real+Zentral | Firmen € Summe | Investitionskredite | Insolvenzen |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 160 / 207 | 61,6 | 20 / 14 / 15 % | 180.000 / 304.466 | 230.000 / 105.287 | 410.000 / 409.753 | 71.718 | 2 (6.000 €) | 0 |
| 2 | 160 / 212 | 59,2 | 9 / 14 / 4 % | 180.000 / 304.046 | 230.000 / 105.658 | 410.000 / 409.704 | 76.237 | 3 (7.500 €) | 0 |
| 3 | 160 / 212 | 60,1 | 16 / 24 / 16 % | 180.000 / 304.302 | 230.000 / 105.326 | 410.000 / 409.628 | 68.210 | 3 (9.000 €) | 0 |

- **Kreislauf:** Real plus Zentralkonten bleibt auf 0,1 % konstant (410.000 €); das Geld der Zentralfirmen fließt in 120 Tagen zu den Haushalten (Real +69 %) und bleibt dann stabil, Zentral pendelt sich bei der Reserve ein. `tests/test_central_flow.py` prüft das über 120 Tage (ohne Knoten), `balance.py` meldet einen Verstoß, wenn sich die Summe um mehr als 15 % ändert.
- **Arbeitslosigkeit** im Arbeitsalter bleibt in allen Läufen unter 30 % (Spitze 29 % in Seed 3 bei Tag 30, danach 14 bis 26 %). Die Geburtendämpfung wirkt kaum, weil Kinder erst in 18 Jahren Arbeitskräfte werden; sie greift bei langen Läufen und bei Zuzug.
- **Wachsende Stellen:** In der Beispielwelt sind die Anlagen von Anfang an größer als der Bedarf (Stellen 93 bis 117 bei Kapazität 35 bis 41), darum investieren Firmen nur selten (2 bis 3 Kredite in 360 Tagen, alle fristgerecht getilgt). Wächst die Bevölkerung stärker (Test `test_firms_expand_with_credit_when_population_grows`: 1,6 fache Einwohnerzahl, 45 Tage), steigt die Kapazität von 35 auf 53 und die Stellen auf 141, finanziert über neun Investitionskredite.
- Stimmung sinkt langsam von 66 auf 59 bis 62, weil die Firmenkassen (100.000 auf 68.000 bis 76.000 €) schrumpfen und die Haushalte das zusätzliche Geld nicht ausgeben (Bedürfnisse sind gedeckt). Das ist ein Befund, keine Spirale; die Ausgangslage vor der Änderung fiel auf 45.

### Insolvenz im Normalbetrieb

Ein früherer Lauf (Seed 1, Investitionen auch bei Verlust und unbesetzten Stellen erlaubt) zeigte den Ernstfall: Die Stadtwerke (einziger Stromanbieter, Amortisation 641 Tage) bauten auf Kredit aus, verloren ihr Kapital und gingen an Tag 315 zahlungsunfähig. Folge: Strom fehlte, Stimmung 34, Arbeitslosigkeit 38 %, und für den freien Platz fand sich lange kein Gründer. Daraus die strengeren Ausbauregeln und die großzügigeren Gründer-Vorgaben oben. Mit den endgültigen Regeln gab es in den drei 360-Tage-Läufen keine Insolvenz; die schwächste Firma (Schneiderei, Seed 3) liegt bei 7.166 € und fällt langsam. Eine Insolvenz im Normalbetrieb tritt also frühestens im zweiten Weltjahr auf (Stresslauf `--stress` deckt sie ab). Wer sie früher will, senkt `profit_tax`-freie Reserven oder das Startkapital.

### Wettbewerb (`config/welt-wettbewerb.toml`, 240 Tage, Seed 1)

Zunächst ein Misserfolg: Zwei Anbieter je Produkt unterboten sich bis 60 % der Stückkosten, Strom fiel auf 0,5 mal Richtwert, Kredite und Überschuldung führten zu zehn Insolvenzen, Stimmung 29, Arbeitslosigkeit 57 %. Mit der Preisuntergrenze von 85 % der Stückkosten (`PRICE_FLOOR_STOCKED`) bleibt die Welt stabil: Stimmung 65 bis 66 bis Tag 200 (51 bei Tag 240 durch Preisspitzen), Arbeitslosigkeit 3 bis 23 %, Firmen € 200.000 auf 127.000, Zins 12 % bei Tag 240, keine Insolvenz, vier Investitionskredite (9.000 €), Kapazität 44 auf 66. Real+Zentral 510.000 € auf 511.000 €. Die Welt braucht zehn Firmen-PCs und ist daher eine eigene Datei; `welt-voll.toml` bleibt bei fünf Firmen (Gesamtlauf `docs/15-gesamtlauf.md` rechnet mit sechs Plätzen).

## Offene Punkte

- Erledigt (siehe Fortsetzung): Zentralfirmen-Rückfluss, Investitionskredite, Geburtendämpfung. Noch offen: Die Haushalte horten das zusätzliche Geld (Bedürfnisse sind gedeckt), die Firmenkassen schrumpfen langsam; eine Nachfrage, die mit dem Geld wächst (Sparen, Luxusgüter), fehlt.
- Insolvenzen im Normalbetrieb sind selten (frühestens im zweiten Weltjahr); der Neugründer-Pfad hängt vom Bargeld einzelner Bürger ab.
- Die Strom-Marge ist dünn (Amortisation 641 Tage); ein zweiter Stromanbieter (`welt-wettbewerb.toml`) macht die Versorgung robuster.
- Die Aussagen gelten für die Regel-Chefs. Mit Sprachmodellen (Ollama) kann das Verhalten abweichen.
