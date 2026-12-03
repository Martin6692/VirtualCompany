# Welten: mitgelieferte Welten und eigene Welten schreiben

Eine Welt ist eine einzige TOML-Datei. Der Master und jeder Client lesen dieselbe Datei (Clients bekommen sie beim Beitritt vom Master). Reines Intranet, keine zusätzlichen Pakete.

## Mitgelieferte Welten

| Datei | Städte | Firmen | Zweck |
|---|---|---|---|
| `config/welt.toml` | 1 | 5 | kleinste Welt, Grundlage der meisten Tests |
| `config/welt-voll.toml` | 2 | 5 | Beispielwelt (Bauernhof, Bäckerei, Stadtwerke, Schneiderei, Kino), abgestimmt in [14-balance.md](14-balance.md) |
| `config/welt-gross.toml` | 4 | 13 | große Welt mit vielen Ketten (siehe unten) |

```bash
python -m virtualcompany.simulate --config config/welt-gross.toml --days 30        # im Speicher, ca. 50 s
python -m virtualcompany.master --config config/welt-gross.toml                      # echter Master
PYTHONPATH=. python scripts/balance.py --config config/welt-gross.toml --days 90 --every 10
```

### Die große Welt

Vier Städte mit eigenem Charakter (`tags` in der `[[city]]`-Tabelle):

| Stadt | Tag | Einwohner | Charakter |
|---|---|---|---|
| Hohenburg | `hauptstadt` | 150 | groß, reich, Regierungssitz, Theater, Messe |
| Nordhafen | `hafen` | 110 | Fähren, Fischmarkt, Sturmflut |
| Silberstein | `berg` | 70 | Bergwerk, Knappenfest, Lawinen |
| Birkenau | `land` | 40 | Bauern, Erntedank, Hagel |

Dreizehn Firmen (je ein Client-PC, `client-1` bis `client-13`), zwei Stadt-PCs (`stadt-pc-1`, `stadt-pc-2`):

| Kette | Firmen und Rezepte |
|---|---|
| Brot | Bauernhof Sonnenfeld (Getreide, Kartoffeln, Raps, Baumwolle) -> Mühle Mahlstein (Mehl, Speiseöl) -> Bäckerei Goldkruste (Brot) |
| Wurst | Metzgerei Knochenhauer: Futtermittel -> Schlachtvieh -> Fleisch -> Wurst (Getreide und Salz kommen von anderen Firmen) |
| Imbiss | Imbiss Pommes-Pavillon: Pommes aus Kartoffeln, Speiseöl und Strom |
| Energie | Stadtwerke Hohenburg: Strom für fast alle Firmen und Haushalte |
| Holz und Bau | Holzwerk Eichenkamp (Holz, Brennholz), Bergwerk Silberstein (Salz, Ton, Ziegel, Eisenerz, Kohle) |
| Textil | Textilwerk Faden & Fingerhut: Baumwolle -> Garn -> Stoff -> T-Shirt |
| Werkstatt | Werkstatt Rostfrei: Stahl (Eisenerz und Kohle vom Bergwerk) -> Besteck |
| Medien | Kino Lichtspiel; Druckerei Tageblatt (Zellstoff, Papier, Zeitung) mit Druckfarbe vom Chemiewerk Nordhafen (Erdöl -> Chemikalien -> Druckfarbe) |

Die Bürger haben neun Bedürfnisse: die vier bekannten (Hunger, Energie, Freizeit, Kleidung) und fünf neue (`genuss` = Wurst, `imbiss` = Pommes, `waerme` = Brennholz, `information` = Zeitung, `hausrat` = Besteck). Staatsaufträge (`stadtbauprogramm` für Ziegel) und Wirtschaftsereignisse stehen als `[[event_type]]` in der Datei.

Ergebnis (Seed 1): 30 Tage stabil, Ledger-Summe 0, keine Insolvenz; 90 Tage: Stimmung von 79 auf 59, Arbeitslosigkeit im Arbeitsalter 30 bis 35 %, Preise 0,6 bis 1,1 mal Richtwert. Die Stimmung fällt langsamer als in `welt-voll.toml` zurück, weil die Welt mehr Bedürfnisse bedienen muss; Bauernhof und Firmen mit wenig Nachfrage geben ihr Startkapital in den ersten Monaten etwas ab. Feinabstimmung (Preise, Kapazitäten) ist wie bei der Beispielwelt Sache von `scripts/balance.py`.

## Eine eigene Welt schreiben

Am einfachsten: `config/welt-gross.toml` kopieren und umbauen. Die Datei hat diese Abschnitte:

```toml
[world]      # Name, Startzeit, reference_wage (Cent je Arbeitseinheit und Tick), Steuern, Arbeitslosengeld
[broker] [database] [web]
[[need]]     # neues Bedürfnis oder Anpassung eines bekannten (hunger, energie, freizeit, kleidung)
[[good]]     # Güter: id, name, unit, base_price (Cent), optional need = "<bedürfnis>"
[[recipe]]   # Rezepte: id, product, output, labor, inputs = { gut = menge }
[[firm]]     # Firmen: id, name, node (Client), workers, labor_per_tick, start_capital, recipes
[[city]]     # Städte: id, name, node (Stadt-PC), citizens, treasury, households_capital, tags
[[event_type]]  # Ereignisse von Hand (POST /api/events): demand oder state_order
```

Regeln, die die Konfiguration prüft (und `tests/test_world_gross.py` für die große Welt zusätzlich):

- `id` ohne `:` und nicht mit `system` beginnend; jede Firma und jede Stadt hat eigene `id`; jede Firma braucht einen eigenen `node`, mehrere Städte dürfen sich einen Stadt-PC teilen.
- Jedes Gut eines Rezepts muss als `[[good]]` stehen; jedes `need` eines Guts muss ein bekanntes Bedürfnis sein.
- Ein Bürger kauft je Bedürfnis immer **das Gut mit dem besten Verhältnis aus Wirkung und Preis**. Zwei Güter für dasselbe Bedürfnis konkurrieren also, nur das günstigere wird gekauft. Für Vielfalt ein eigenes Bedürfnis anlegen (so macht es die große Welt mit Wurst, Pommes, Zeitung).

### Rezepte aus dem Materialkatalog

`config/materialien.toml` ist die Quelle für Preise und Vorprodukte (siehe [13-materialien-patente.md](13-materialien-patente.md)). Faustregeln, die auch die Tests der großen Welt prüfen:

1. **Dieselben Vorprodukte wie im Katalog.** Mengen dürfen skaliert werden, damit ein Durchlauf zur Firmengröße passt.
2. **Preis im Preisband** des Katalogs (`Catalog.price_band`, Standard 0,5 bis 2,0 mal Referenzpreis, Rohwaren 0,4 bis 2,5).
3. **Jede Zutat hat einen Hersteller** in der Welt, kein Zyklus, und der Ausstoß ist mehr wert als die Zutaten.
4. **Arbeit je Durchlauf (`labor`) bemessen:** etwa 80 % der Wertschöpfung geteilt durch den Richtlohn,
   `labor = round(0,8 * (output * preis - summe(zutat * preis)) / reference_wage)`, mindestens 1. Dann kostet der Lohn die Firma etwa vier Fünftel der Wertschöpfung, der Rest ist Gewinn und Puffer. Bei Katalog-Werten (labor 1 bis 3) wären die Löhne viel zu klein, die Bürger könnten nichts kaufen.
5. **Kapazität (`labor_per_tick`) aus der Nachfrage:** Bürger mal Anstieg je Stunde mal Stunden je Tag geteilt durch Wirkung einer Einheit ergibt die Einheiten je Tag; über die Rezepte rückwärts auf Arbeit je Tick umrechnen und etwa 30 % Reserve geben. Beschäftigte je Arbeitseinheit: `workers_per_labor` (Standard 3), alle Firmen zusammen sollten höchstens drei Viertel der Einwohner brauchen.
6. **Haushaltsbudget prüfen:** Was ein Bürger am Tag für alle Bedürfnisse ausgibt, sollte etwa zum Tageslohn (`reference_wage * 8`) mal Beschäftigungsquote (30 bis 50 %) passen. Zu teure Bedürfnisse mit `rise_per_hour` oder Preis dämpfen.
7. **Ausprobieren:** `python -m virtualcompany.simulate --config meine-welt.toml --days 30`, danach `scripts/balance.py` über 90 bis 120 Tage.

### Städte mit Charakter

`tags = ["hafen"]` (oder `berg`, `land`, `hauptstadt`) steuert:

- **Namen:** zusätzliche Familiennamen passend zur Region (`common/persona.py`, `REGIONAL_LAST_NAMES`);
- **Straßen und Viertel** der Bürger (`STREETS`, `QUARTERS`), die in Gesprächen vorkommen (Smalltalk, Klatsch);
- **Ereignisse:** regionale Ereignisse treffen Städte mit passendem Charakter dreimal so oft (Sturmflut in Hafenstädten, Lawine in Bergstädten, Erntedank auf dem Land).

Ohne Tags gilt ein neutraler Satz Straßen und Namen (wie in `welt.toml`).

Berufe ergeben sich aus dem, was die Firma herstellt (`OCCUPATIONS` in `common/persona.py`: Brot -> Bäcker, Wurst -> Metzger, Kinokarte -> Filmvorführer ...). Ein neues Produkt bekommt dort eine Liste von Berufen, sonst heißt jeder „Arbeiter“.

### Ereignisse

Es gibt zwei Quellen:

1. **`[[event_type]]` in der Weltdatei:** von Hand über die Leitstelle oder `POST /api/events` auszulösen (`effect = "demand"` mit `factor` und optional `good`, oder `effect = "state_order"` mit `good`, `qty`, `limit`).
2. **Zentralfirmen-Ereignisse** (`virtualcompany/master/central_events.py`, 53 Stück): kommen alle ca. 40 Echtminuten von allein, haben eine Zentralfirma als Absender (Tageshau, Antenne Lindenfeld, O³, Bummelbahn, Versicherung, Großmarkt, Finanzamt, Gericht, Deutsche Rost, Harz-IV-Bank) und sind

   - **global** (ganzes Land) oder **regional** (`scope="city"`, eine Stadt, im Titel und Text steht ihr Name),
   - **saisonal** gewichtet (`seasons` je Jahreszeit oder `months`; Hitzewelle im Sommer, Kältewelle, Lawine und Grippe im Winter, Erntedank im Herbst, Weihnachtsmarkt im November und Dezember),
   - **gewichtet** (`weight`) und mit Wirkung auf die Nachfrage aller Güter (`factor`), einzelner Güter (`factors`), einer Branche über das Bedürfnis (`needs = {freizeit = 1.5}`), die Stimmung (`mood`) und optional eine Auszahlung der Firma an die Haushalte (`payout`, höchstens der Kontostand der Firma).

Regionale Ereignisse wirken nur in ihrer Stadt: Der Master schickt in der Tick-Nachricht zusätzlich `demand_by_city` und `mood_by_city`, der Stadt-Knoten kauft mit den Faktoren seiner Stadt. In der Weltstimmung zählen regionale Ereignisse zur Hälfte. Wirkungen auf Güter oder Bedürfnisse, die in einer Welt fehlen, werden einfach ignoriert; dieselben Ereignisse laufen also in jeder Welt.

Neues Ereignis: einen Eintrag in `_SPECS` in `central_events.py` ergänzen (Vorlagen mit `{firma}` und `{stadt}`), `pytest tests/test_world_gross.py` prüft Absender, Platzhalter und Parameter.

### Gespräche

Die Vorlagen für Smalltalk, Klatsch, privates Reden und Streitgründe stehen als Daten in `virtualcompany/city/flavor.py` (Platzhalter `{a}`, `{b}`, `{stadt}`, `{strasse}`, `{viertel}`, `{strasse_b}`, `{viertel_b}`), gewählt nach Jahreszeit und Stadt-Charakter. Neue Zeilen einfach ergänzen, der Test prüft die Platzhalter.

## Tests

`tests/test_world_gross.py` prüft die große Welt: gültige Konfiguration, Katalog-Treue, Lieferketten (jedes Vorprodukt hat einen Hersteller, kein Zyklus, kein Verlustrezept, Arbeitskräfte und Kapazität reichen), den 30-Tage-Lauf (Ledger 0, keine Insolvenz, Preise in Grenzen), den Ereigniskatalog (mindestens 30, Absender, Saison, regional/global, Wirkung nur in der betroffenen Stadt) und die Stadt-Persönlichkeiten (Namen, Berufe, Straßen, Gesprächsvorlagen).
