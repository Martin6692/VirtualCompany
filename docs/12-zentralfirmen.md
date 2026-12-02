# Zentralfirmen und Ereignis-Engine

Code: `virtualcompany/master/central.py`. Ziel siehe [05-grundidee.md](05-grundidee.md).

## Zentralfirmen
Zehn Firmen leben im Master (kein eigener PC, keine Arbeiter, nur ein Regel-Chef): O³ (Internet/Telefon), Deutsche Rost, Harz-IV-Bank, Tageshau, Antenne Lindenfeld, Finanzamt Steuer-Schlau, Gericht Recht & Ordnung, Deutsche Bummelbahn, Großmarkt Alles-Muss-Raus, Versicherung Sicher-ist-Sicher.

- Jede hat ein **Ledger-Konto** `central:<id>` (Art `central`) mit Startkapital von der Zentralbank.
- **Einnahmen:** täglich (alle 24 Ticks) zahlt der Staat jeder Firma ihre Dienstleistungsgebühr (`central_fee`). Geld entsteht nicht aus dem Nichts, die Ledger-Prüfung bleibt grün.
- **Regel-Chef** (`RuleChef`): passt die Gebühr nach Regeln an (knappe Kasse +5 %, volle Kasse -5 %, Grenzen 50..200 % des Basiswerts) und formuliert Meldungen. Optional `llm=callable(prompt)->str`; bei Fehler oder leerer Antwort greifen die Regeln.
- **Zuordnung bestehender Funktionen (schrittweise):** Das Finanzamt führt Statistik über die Lohnsteuer (Buchungen `tax`, weiterhin direkt an die Städte; Verhalten unverändert). Das Bürgergeld wird weiter in den Stadt-Clients berechnet; die Harz-IV-Bank hat Konto und Gebühr, die Auszahlung wandert in einem späteren Schritt über ihr Konto.

## Ereignis-Engine
- Etwa alle **40 echten Minuten** (`[central] event_minutes`) löst eine Zentralfirma ein gewichtetes Zufallsereignis aus. Der Katalog (`virtualcompany/master/central_events.py`) hat 53 Ereignisse: global (Eilmeldung, Streik, Bahnausfall, Steuerreform, Hackerangriff ...) und regional für eine Stadt (Unwetter, Sturmflut, Lawine, Volksfest, Messe, Stromausfall in {Stadt} ...), saisonal gewichtet (Hitzewelle im Sommer, Kältewelle im Winter, Weihnachtsmarkt im Dezember) und mit der Zentralfirma als Absender im Text. Wirkung auf die Nachfrage aller Güter, einzelner Güter oder einer Branche (Bedürfnis), auf die Stimmung und optional als Auszahlung. Regionale Ereignisse treffen bevorzugt Städte mit passendem Charakter (`tags` der Stadt) und wirken nur dort (`demand_by_city`, `mood_by_city` in der Tick-Nachricht). Aufbau und Neues hinzufügen: [17-welten.md](17-welten.md).
- Läuft über den **bestehenden EventManager** (neue Typen per `register_type`, `config.event_types` bleiben gültig) und wird über die bestehende **event-Nachricht** (`world.event`, `action: started/ended`) verteilt; Handarbeit über `POST /api/events` geht weiter.
- **Wirkung:** Nachfrage-Faktor (`demand_factors`, wie bisher) und **Stimmung** (`mood` = Summe der aktiven Ereignisse, in der Tick-Nachricht und im Zentral-Snapshot). Manche Ereignisse zahlen real Geld aus (Gutschrift O³, Versicherungsfall) an die Haushalte einer Stadt, begrenzt auf den Kontostand der Firma.

## Konfiguration
```toml
[central]
enabled = true       # false: keine Zentralfirmen-Ereignisse
event_minutes = 40   # Echtminuten zwischen zwei Ereignissen
```

## Anzeige
`GET /api/central`: Firmen (Konto, Gebühr, Einnahmen, letzte Meldung), Stimmung, Sekunden bis zum nächsten Ereignis, Ereignislog. Im Dashboard der Reiter „Zentralfirmen“.

Tests: `tests/test_central.py`.
