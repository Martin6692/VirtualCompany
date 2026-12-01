# Handoff an Claude Code: Virtuelle Welt-Simulation

Stand: 2026-12-01. Sprache des Projekts: Deutsch (Doku und UI), Code auf Englisch oder Deutsch, je nach Absprache.

## 1. Ziel

Eine lokale virtuelle Welt auf einem eigenen Servernetzwerk. Jede Firma wird von einem KI-Chef-Agenten geleitet, der Geld verdienen und auf Basis der eigenen Firma neue Ideen entwickeln will. Städte bestehen aus normalen Bürgern, die kaufen, arbeiten und sich wie Menschen verhalten. Alles basiert auf Wirtschaft und Bedürfnissen.

Das Projekt ist ein Staunen-und-Zuschauen-Projekt, kein Produktivsystem.

## 2. Hardware (Stand heute)

- Netzwerk: Master-PC plus Client-PCs, Booten der Clients per PXE über Ethernet (diskless, LTSP-Ansatz).
- Master-PC: Ubuntu Desktop 26.04.1 LTS geplant (ursprünglich 24.04 LTS; umgestellt am 2026-12-01 wegen längerer Updates bis 2031 und neuerer Treiber, 24.04 bleibt Rückfallplan falls LTSP auf 26.04 Probleme macht). Clients booten per LTSP dasselbe System. Grafikkarte und RAM sind **noch nicht bekannt**. Die Karte wird als eher schwach beschrieben.
- Client-PCs: Anzahl, RAM, CPU, GPU **noch nicht bekannt**. Sie werden später erfasst.
- Anzahl Firmen: **offen**, wird nach Hardware-Erfassung festgelegt.
- Mitarbeiter pro Firma: **abhängig von der Hardware**.

Erfassungsbefehl für Linux-Clients:
```bash
free -h && lscpu | grep "Model name" && lspci | grep -i vga
```

## 3. Rollen der Rechner

| Rechner | Rolle |
|---|---|
| Master-PC | Router und Leitstelle, **keine Firma**. Steuert alles, zeigt alle Informationen. |
| Client 1 bis n | Je eine Firma: Chef-Agent plus Mitarbeiter-Agenten. Eigener Rechenknoten. |
| Stadt-PC (einer der Clients) | Simuliert 3 Städte mit regelbasierten Bürgern. |

Die Stadt-PC-Zuordnung ist ein Vorschlag, bitte bei Hardware-Erfassung bestätigen lassen.

## 4. Architektur (Vorschlag)

```
Master (Router & Leitstelle)
├── Message-Broker (Redis oder NATS)     → Nachrichten zwischen allen Knoten
├── Markt-Engine                         → Preise, Angebote, Nachfrage, Transaktionen
├── Ledger                               → Konten aller Firmen und Städte, nur über Transaktionen
├── Welt-Engine                          → Zeittakt, Regeln, Ereignisse
├── Steuerung und Dashboard (Web)        → Alles steuern, alle Infos anzeigen
└── Modell-Verteilung (NFS, read-only)   → KI-Modelle für alle Clients

Client (Firma)
├── Chef-Agent                           → plant, verteilt Aufgaben, sucht Ideen
├── Mitarbeiter-Agenten (n)              → führen Aufgaben aus, melden zurück
├── Lokales Modell (Ollama)              → läuft auf dem Client
└── 2D-Ansicht im Vollbild (Kiosk)       → zeigt die eigene Firma

Stadt-PC
├── Stadt-Engine (3 Städte)              → Bürger regelbasiert
├── Bedürfnis-Modell                     → Hunger, Energie, Freizeit, Geld
└── LLM nur für Ausnahmen                → Gespräche, besondere Personen
```

## 5. Kernregeln

- **Keine LLM pro Bürger.** Bürger sind regelbasiert mit Nutzenfunktionen. LLM nur für seltene wichtige Momente.
- **Geld nur über Transaktionen** im Ledger. Keine Geld-Erzeugung außer durch definierte Quellen.
- **Chefs** bekommen Marktdaten und eigene Bilanz als Kontext. Ideen werden vom Master auf Umsetzbarkeit geprüft, bevor sie wirken.
- **Bedürfnisse treiben Nachfrage.** Firmen reagieren auf Nachfrage aus den Städten.
- **Ereignisse** können vom Master ausgelöst werden (z.B. Krise, Auftrag).
- Agenten sollen Gedächtnis, Ziele und eine eigene Sicht auf die Welt haben. Ob sie ein echtes Bewusstsein haben, ist offen und nicht Teil der technischen Anforderungen.

## 6. Steuerung vom Master

- Start, Pause und Zeitraffer der Welt
- Ereignisse auslösen
- Einzelne Firmen oder Agenten anhalten oder zurücksetzen
- Logs aller Firmen in einer Ansicht
- Markt- und Kontenübersicht

## 7. Anzeige

- **Master-Monitor:** alle Städte, Firmen, Markt, Ereignisse, Logs, Steuerung.
- **Client-Monitore (vereinfacht, 2D):** Icons, Balken und Listen. Zeigt Firma oder Stadt, aktuelle Aufgaben, Mitarbeiter, Kontostand.
- Stadt-PC zeigt die jeweilige Stadt mit Bürgern in derselben vereinfachten Form.
- Technik: Web-Frontend (HTML/Canvas oder ähnlich), jede Ansicht über eine eigene URL, z.B. `/firma/1`, `/stadt/2`.

## 8. Technik-Stack (Vorschlag, mit Martins Stack abgestimmt)

- Python, Flask oder Quart, Flask-SocketIO oder vergleichbar für Live-Updates
- Redis oder NATS als Broker
- Ollama für lokale Modelle
- Web-Frontend schlank, vereinfachte 2D-Darstellung
- Konfiguration über Dateien, Daten als JSON oder SQLite

## 9. Vorgehen

1. Hardware der Clients erfassen. Ergebnis hier eintragen.
2. Verteilung festlegen: Anzahl Firmen, Stadt-PC, Mitarbeiter pro Firma.
3. Grundgerüst: Broker, Ledger, Markt auf dem Master.
4. Erste Firma: Chef plus zwei Mitarbeiter, ein Markt, eine Stadt mit einfachen Bürgern.
5. Vereinfachte 2D-Ansicht für Master und eine Client-Ansicht.
6. Erweitern: weitere Firmen, weitere Städte, Ereignisse, Steuerung.

## 10. Offene Punkte

- Hardware aller Rechner (RAM, CPU, GPU) fehlt.
- Anzahl Firmen und Städte.
- Anzahl Mitarbeiter pro Firma.
- Konkretes Modell für Chefs und Mitarbeiter (Größe abhängig von Hardware).
- Ob Firmen untereinander handeln sollen (Markt über Master) oder nur mit Städten. Bisher ist Handel über den Master vorgesehen.

## 11. Hinweise für Claude Code

- Bitte Fragen zu offenen Punkten stellen, bevor große Teile gebaut werden.
- Schritt-für-Schritt-Anleitungen mit konkreten Befehlen bevorzugt.
- Dokumentation in Deutsch.
