# Zentralfirmen und Ereignis-Engine

Code: `virtualcompany/master/central.py`. Ziel siehe [05-grundidee.md](05-grundidee.md).

## Zentralfirmen
Zehn Firmen leben im Master (kein eigener PC, keine Arbeiter, nur ein Regel-Chef): O³ (Internet/Telefon), Deutsche Rost, Harz-IV-Bank, Tageshau, Antenne Lindenfeld, Finanzamt Steuer-Schlau, Gericht Recht & Ordnung, Deutsche Bummelbahn, Großmarkt Alles-Muss-Raus, Versicherung Sicher-ist-Sicher.

- Jede hat ein **Ledger-Konto** `central:<id>` (Art `central`) mit Startkapital von der Zentralbank.
- **Einnahmen:** täglich (alle 24 Ticks) bekommt jede Firma ihre Dienstleistungsgebühr (`central_fee`). Die Gebühr kommt aus dem Kreislauf (`fee_source = "cities"`, Standard): zuerst aus einem positiven Staatskonto (Investitionen und Gerichtskosten der Firmen), den Rest tragen die Stadtkassen nach Einwohnern, je Stadt höchstens `fee_cap` (5 %) der Kasse und Tag. Mit `fee_source = "state"` schöpft der Staat das Geld wie früher (Geldschöpfung, Staat wird negativ).
- **Rückfluss:** Geld bleibt nicht auf den Zentralkonten liegen. Jede Zentralfirma zahlt täglich `wage_share` (70 %) ihrer Einnahmen als **Löhne** an die Haushaltskonten der Städte (nach Einwohnerzahl, je Stadt **eine Sammelüberweisung**, nicht je Bürger; die Stadt-Engine verteilt den Eingang an ihre Bürger) und schüttet `dividend_share` (2 % pro Tag) des Kontostands über der Reserve (`reserve_days` = 30 Tagesgebühren) als **Bonus/Dividende** an die Haushalte aus. Von beidem geht die Lohnsteuer (`income_tax`) an die Stadtkasse (über das Finanzamt, das Finanzamt selbst direkt). Ergebnis: Realgeld plus Zentralkonten bleibt über Monate konstant (`tests/test_central_flow.py`, Messung in [Balance](14-balance.md)); Buchungsarten `central_fee`, `central_wage`, `central_dividend`, `central_tax`; Summen in `GET /api/central` unter `flows`.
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
wage_share = 0.7      # Anteil der Tageseinnahmen, der als Löhne an die Städte geht
reserve_days = 30     # Reserve in Tagesgebühren; nur was darüber liegt, wird ausgeschüttet
dividend_share = 0.02 # Anteil des Überschusses über der Reserve, der täglich ausgeschüttet wird
fee_source = "cities" # "cities": Gebühr aus dem Kreislauf, "state": Staat schöpft Geld
fee_cap = 0.05        # höchstens dieser Anteil einer Stadtkasse pro Tag als Gebühr
```

## Anzeige
`GET /api/central`: Firmen (Konto, Gebühr, Einnahmen, letzte Meldung), Stimmung, Sekunden bis zum nächsten Ereignis, Ereignislog. Im Dashboard der Reiter „Zentralfirmen“.

Tests: `tests/test_central.py`.
