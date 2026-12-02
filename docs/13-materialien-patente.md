# Materialkatalog, Patente, Wettbewerb, Insolvenz

Stand 2026-12-02. Baustein 7 aus [Grundidee](05-grundidee.md). Gebaut und getestet (`tests/test_catalog.py`, `tests/test_insolvency.py`). Reines Intranet, keine neuen Abhängigkeiten.

## 1. Master-Materialkatalog

- **Daten:** `config/materialien.toml`, 175 Materialien in 17 Kategorien (Landwirtschaft, Lebensmittel, Getränke, Energie, Rohstoffe, Metall, Holz und Papier, Chemie und Kunststoff, Bau, Textil, Elektronik, Maschinen, Fahrzeuge, Haushalt, Medizin, Freizeit, Dienstleistung). Jeder Eintrag: `id`, `name`, `category`, `unit`, `price` (Referenzpreis in Cent), Rezept-Vorschlag (`output`, `labor`, `inputs` = Vorprodukte), optional `need`. Die Vorprodukte bilden eine Kette bis zu Rohstoffen (kein Zyklus, kein Verlustgeschäft beim Referenzpreis; beides prüft ein Test). Eigener Pfad per `VC_CATALOG`.
- **Code:** `virtualcompany/master/catalog.py`. Die Güter der Weltkonfiguration (`welt.toml`) stehen immer im Katalog und haben dort Vorrang.
- **Aktiv ist nur, was gebraucht wird:** Der Katalog ist größer als die Welt. Schaltet eine Firma ein Material frei, trägt der Master es samt Vorprodukten als Gut ins `config.goods` und `Market` ein (`Market.add_good`), legt das Rezept an und meldet beides allen Knoten (`catalog`-Nachricht; `NodeBase.on_catalog` übernimmt sie in die Client-Konfiguration). Aktivierungen und eigene Einträge liegen im Ledger (meta `catalog`) und überstehen Neustarts.
- **Preisband:** Der Referenzpreis ist der Richtwert, der Marktpreis schwankt frei darum herum. `Catalog.price_band(id)` gibt das Band (Standard 0,5 bis 2,0 mal Referenz; Landwirtschaft, Energie, Rohstoffe 0,4 bis 2,5; Dienstleistung 0,6 bis 1,8), `in_band` und `deviation` messen die Abweichung. Das Band wird angezeigt, aber nicht erzwungen (Angebot und Nachfrage entscheiden).

### Ideen an den Master (`idea`-Nachricht)

| `kind` | Felder | Wirkung |
|---|---|---|
| `new_product` | `recipe` oder `material` (Katalog-ID), optional `patent: true`, `license_fee` | Rezept freischalten; bei `material` wird es bei Bedarf aktiviert. Kosten: Freischaltgebühr (Wert eines Durchlaufs mal 5, zwischen 500 und 30.000 €) |
| `new_material` | `name`, `category`, `unit`, `inputs`, `output`, `labor`, `price` (Wunsch), optional `patent` | Master prüft (Name neu, Vorprodukte im Katalog, Mengen plausibel), **legt den Preis selbst fest** (Selbstkosten mal 1,25; der Wunsch zählt nur innerhalb von plus/minus 30 %), trägt ein, aktiviert und schaltet für den Erfinder frei |

Alles wird erst geprüft, dann einmal bezahlt; scheitert etwas, wird nichts halb eingetragen. Die Chef-Strategie (`firm/strategy.py`) schlägt `new_material` noch nicht von selbst vor; die Nachricht ist aber fertig (siehe Offene Punkte).

## 2. Patente

`virtualcompany/master/patents.py`, Nachricht `patent` {account, action, product, fee}:

- **Anmelden** (`file`, oder `patent: true` in der Idee): Patentgebühr 1.500 € (an den Staat), Laufzeit 2160 Ticks (90 Weltage). Geht nur, wenn keine andere Firma das Produkt schon herstellen darf: Ein Erfinder sperrt sein neues Produkt, ein bestehendes Gemeinprodukt lässt sich nicht mehr sperren.
- **Wirkung:** Solange das Patent gilt, darf nur der Inhaber das Produkt herstellen. Die Prüfung steht in `Production.produce` (Hook `patent_guard`), zusätzlich lehnt die Ideenprüfung das Freischalten ab.
- **Ohne Patent** darf jede Firma jedes Produkt herstellen.
- **Lizenz** (optional): Der Inhaber bietet sie an (`offer`, Gebühr), andere nehmen sie (`license`, Gebühr geht an den Inhaber) und dürfen bis zum Ablauf herstellen. `status` zeigt Patent und Sperre.
- **Ablauf** oder **Insolvenz des Inhabers** machen das Produkt frei. Das Register liegt im Ledger (meta `patents`).

## 3. Wettbewerb

Mehrere Firmen dürfen dasselbe Produkt herstellen, ohne dass etwas Besonderes nötig ist: Rezepte sind pro Firma freigeschaltet, der Markt führt alle Angebote nach Preis zusammen (günstigstes zuerst). `Production.producers(produkt)` und `Catalog.competition(...)` zeigen Produkte mit mehreren Herstellern samt Marktpreis und Abweichung vom Referenzpreis; die Leitstellen-Übersicht (`snapshot`) enthält sie unter `catalog.competition`. Getestet: zwei Firmen stellen Kartoffeln her, der Käufer nimmt zuerst beim günstigeren.

## 4. Insolvenz und Neugründung

`virtualcompany/master/insolvency.py`. Das Gericht (Log-Quelle `gericht`) prüft alle 24 Ticks jede Firma:

- **überschuldet:** Vermögen (Konto plus Lager zu Marktpreisen) kleiner als Verbindlichkeiten (Bankkredit plus Lohnrückstände);
- **zahlungsunfähig:** Lohnrückstände, und das Konto reicht nicht für einen Lohntag.

Nach 3 Prüfungen in Folge (`grace_checks`, 3 Weltage) beginnt das Verfahren:

1. Offene Marktaufträge und Stellen streichen, Patente freigeben.
2. Lager übernimmt der Staat zum Zwangsverkaufspreis (50 % des Marktpreises).
3. Verteilung: Gerichtskosten (5 %), Lohnrückstände der Beschäftigten (an die Haushaltskonten), Bank (siehe unten), Rest an den Staat. Die Summe aller Salden bleibt 0.
4. Alle Beschäftigten werden entlassen (`LaborMarket.release_firm`): Sie sind arbeitslos, beziehen Arbeitslosengeld und bewerben sich über den Arbeitsmarkt neu.
5. Die Firma wird abgemeldet (`Production.release`), der **Platz ist frei**: der Client-Rechner pausiert (`insolvent`-Nachricht, `pause`), die Städte erfahren die Lücke (`vacancy`-Nachricht mit Mindestkapital). Der Stand überlebt einen Neustart.

**Neugründung:** Ein Bürger schickt `found_firm` {city, citizen, name, product, savings, loan}. Der Master vergibt den ältesten freien Platz, bucht die Ersparnisse vom Haushaltskonto auf das Firmenkonto, fragt optional die Bank nach einem Kredit, meldet die Firma mit dem Rezept des Produkts an und weckt den Rechner (`resume`, `reset` = neuer Chef mit leerem Gedächtnis, `founded`-Nachricht). Mindest-Startkapital 1.000 € (mit Bank) bzw. 250 € (Rückfall ohne Bank). Patentgeschützte Produkte, unbekannte Produkte und zu kleine Kapitale werden abgelehnt, die Ersparnisse gehen dann zurück. Die Leitstellen-Ansicht zeigt den neuen Namen, `vacant` und `founder`.

**Stadt-Seite:** `CityNode` merkt sich die freien Plätze und lässt alle 24 Ticks mit einer Chance einen reichen Bürger gründen: Er wählt ein Bedürfnis-Gut, das am Markt keinen Anbieter hat, bringt 90 % seiner Ersparnisse mit und bittet um den Rest als Kredit.

### Schmale Bank-Schnittstelle

`world.bank` (von `master/bank.py` zu setzen; fehlt sie, gilt der Rückfall ohne Kredit). Alles optional und per `getattr` geprüft:

```python
bank.debt(account) -> int                                         # Schulden der Firma
bank.grant_loan(account, amount, *, tick, purpose, borrower) -> int   # bewilligter Betrag, 0 = abgelehnt (Bank bucht das Geld selbst)
bank.settle_on_insolvency(account, estate, tick) -> int           # aus der Masse bedient (Bank bucht selbst)
```

`tests/test_insolvency.py::FakeBank` zeigt eine Beispiel-Umsetzung.

## Haken in anderen Dateien (klein gehalten)

`world.py` (Hooks `catalog`, `patents`, `insolvency`, `bank`; Takt-Prüfung; Nachrichten `patent`, `found_firm`; Snapshot), `production.py` (`patent_guard`, `producers`, `release`), `market.py` (`add_good`), `labor.py` (`release_firm`, `arrears`), `ideas.py` (`new_material`, `material`), `bootstrap.py` (Verdrahtung, Katalog wird vor den Firmen geladen), `nodes/base.py` (neue Nachrichtentypen), `city/node.py`, `firm/node.py`.

## Offene Punkte

- Die Chef-Strategie erfindet noch keine Materialien selbst (Regeln wie Sprachmodell kennen `new_material` nicht); `new_product` kennt nur Rezepte der Konfiguration, nicht die ganze Katalogliste.
- Neue Materialien mit Bedürfnis (`need`) kennt eine Stadt-Engine erst nach einem Neustart (Bedürfnis-Güter werden beim Start gelesen).
- Das Preisband wird nicht erzwungen, nur angezeigt.
- Zwangsverkauf, Gerichts- und Patentgebühren sind Spielwerte (Konstanten in `insolvency.py`, `patents.py`, `catalog.py`) und wandern bei Bedarf in die Konfiguration.
- Eine Firma, die laut Konfiguration einen eigenen Platz hat, kann nur im selben Platz neu gegründet werden; zusätzliche Plätze kommen weiter nur über neue Clients.
