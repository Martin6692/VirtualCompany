# Grundidee: Eine lebende Welt mit Bewusstsein, Banken und Zentralfirmen

Stand 2026-12-02. Entstanden aus einem langen Fragebogen mit Martin. Das hier ist der **Zielzustand**, zum Teil gebaut. Gebaut ist die Spiel-Engine aus [Schritt 4](04-spiel-engine.md) (Bürger mit Bedürfnissen, Firmen mit Chef, Arbeitsmarkt, Chatbox) und der Lebenszyklus der Simulation (Anmeldung per MAC-Adresse, Freigabe, Stichtag, Savegames, Beenden; siehe unten und Abschnitt „Lebenszyklus einer Simulation“ in Schritt 4).

## Leitbild

Eine **richtige Wirtschaft, live simuliert**, in einem reinen Intranet. Der **Master ist der Router und die letzte Instanz**; jeder andere Rechner ist ein eigener Client mit einer Stadt oder einer Firma. Alle Köpfe (Bürger, Firmenchefs, Zentralbank, Zentralfirmen) sind KI-Figuren, die **dasselbe kleine Sprachmodell** benutzen, aber **jeweils eigenen Kontext, eigenes Gedächtnis, eigene Persönlichkeit** haben.

## Beschlossen

### Köpfe und Rechenleistung
- **Ein gemeinsames Modell** für alle, individuell nur durch Kontext und Gedächtnis. Es läuft auf CPU, Zielhardware schwach (CPU, 16 GB DDR3).
- **Jeder PC denkt nur für seine eigenen Leute** (Stadt-PC für seine Bürger, Firmen-PC für Chef und Mitarbeiter, Master für Zentralbank und Zentralfirmen). Kein gemeinsamer KI-Pool.
- **Zeitmaßstab:** 1 Weltstunde = 1 Echtminute (also 1 Weltag = 24 Echtminuten), als Regler in der Leitstelle änderbar.
- **Rolle der KI:** Alltag (essen, schlafen, Routine-Einkäufe) läuft nach Regeln. Die KI entscheidet das Große: Job wechseln, umziehen, Kredit aufnehmen, Kind bekommen, Firma gründen, wem man vertraut, was man glaubt.
- **Bürgerzahl offen:** erst die Hardware messen (die Clients melden sie schon). Bauen wir skalierbar: Bürgerzahl und **Denkbudget pro PC** stehen in der Konfiguration. Rechenbeispiel: bei 1 Weltstunde = 1 Echtminute schafft ein PC etwa 4 bis 8 kurze Gedanken pro Weltstunde.

### Das Bewusstsein eines Bürgers (alles vier)
1. **Gedächtnis und Tagebuch:** Erlebnisse, Gespräche, Jobs; alte Erinnerungen werden verdichtet, damit der Kontext klein bleibt. Die inneren Gedanken sind nachlesbar.
2. **Persönlichkeit, Werte, Ziele, Träume.**
3. **Gefühle und Beziehungen:** Freude, Ärger, Angst, Einsamkeit; Freunde, Familie, Nachbarn, Kollegen.
4. **Meinungen und Weltbild:** was er von Firmen, Preisen, der Zentralbank und anderen hält, auch aus Gerüchten (die falsch sein können).

### Gespräche
- Bürger reden **untereinander** über: Neuigkeiten und Gerüchte, Jobtipps/Chefs/Kollegen, Freundschaft/Familie/Streit, und **zwischen Städten** (der Master vermittelt).
- Mit Martin kann jeder jederzeit reden (gibt es schon).

### Lebenslauf und Zugehörigkeit
- Voller Lebenslauf: Geburt, Altern, Familie, Tod, Umzug. **Jede Person gehört einer Stadt an, für die es einen PC gibt**; Umzug nur in solche Städte.
- Haushalte (Familien) mit **Haushaltskonto plus persönlichem Taschengeld/Einkommen**. Erbe bei Tod, Teilung bei Trennung.

### Zentralbank (im Master)
- Nur eine **Zentralbank im Master**, geführt von einem **KI-Chef mit Regelwerk als Sicherung** (Leitzins, Kreditvergabe, Geldmenge). Martin kann ihn wie jede Person befragen und jederzeit von Hand übersteuern.
- Sie hat das **Vermögen jeder Familie und jeder Person im Überblick**.
- **Kreditnehmer:** Firmen, Bürger, Städte und Staat. **Sparkonten mit Zinsen** für alle.

### Zentralfirmen im Master (nur KI-Chef, keine Mitarbeiter, kein eigener PC)
Gesetzt: **O³** (Internet/Telefon), **Deutsche Rost** (Post), **Harz-IV-Bank** (Grundsicherung).
Dazu gewünscht: **Tageshau** und **Antenne Lindenfeld** (Medien), **Finanzamt Steuer-Schlau**, **Gericht Recht & Ordnung**, **Deutsche Bummelbahn**, **Großmarkt Alles-Muss-Raus**, **Versicherung Sicher-ist-Sicher**.
Keine Wasser-/Müllversorgung, dafür **Ereignisse**: etwa **alle 40 Minuten** passiert etwas (Breaking News, Blackout, Internet defekt, Bahnstreik …).

### Lebenszyklus einer Simulation (Start bis Ende)
1. **Start:** Es gibt nur den **Master-PC**. Er enthält **ausnahmslos alle Daten und alle KI-Modelle**.
2. **Clients schalten sich einzeln dazu.** Jeder meldet sich an, wartet auf die **Freigabe in der Leitstelle**, bekommt seine Rolle und holt sich vom Master Weltkonfiguration, Spielstand und das KI-Modell.
3. **Läuft das Savegame**, schicken **alle Clients alle 10 Minuten** ihren Spielstand zum Master, der ihn sichert. Gesichert wird mit **gemeinsamem Stichtag**: Der Master nennt einen Tick, alle Clients schicken genau diesen Stand, der Master speichert die ganze Welt als ein Savegame. Nach einem Absturz startet alles vom letzten vollständigen Stichtag (höchstens 10 Minuten gehen verloren).
4. **Ende:** Beendet der Master die Simulation, werden **alle Daten von den Clients zum Master übertragen**, die **Daten auf den Clients gelöscht** und die Clients **fahren sich selbstständig herunter, ohne Rückstände**.

**Weitere Festlegungen zum Lebenszyklus:**
- **Beim Start wartet die Welt**, bis Martin in der Leitstelle **„Start“** drückt. Rollen, die dann noch fehlen, pausieren, bis ihr Client kommt.
- **KI-Modelle:** Die Festplatte der Clients darf frei genutzt werden (dort liegt nichts Eigenes). Das Modell wird vom Master geholt und am Ende **mit allem anderen restlos gelöscht**.
- **Im laufenden Spiel** pausiert nur die Rolle eines ausgefallenen Clients. **Beim geplanten Beenden** sichern, löschen und fahren alle Clients herunter, die antworten; wer nicht antwortet, erscheint als **Warnung im Admin-Dashboard**. Der letzte 10-Minuten-Stand bleibt auf dem Master.

### Daten und Speicher
- **Gedächtnis, Lebenslauf und Konten liegen dauerhaft auf dem Master (Datenbank).** Clients arbeiten mit einer Kopie im Arbeitsspeicher und schreiben zurück; ein Client-Neustart verliert nichts.
- **Identität eines Clients:** die **MAC-Adresse** der Netzwerkkarte (diskless Clients teilen sich sonst dieselbe Systemkennung). Der Master merkt sich Rechner dauerhaft samt Hardware.
- **Zuteilung nur nach Freigabe in der Leitstelle:** Neue Rechner erscheinen als *wartend* und bekommen erst nach einem Klick eine Rolle (danach bleibt sie dauerhaft erhalten).
- **Ausfall eines Clients:** Die Welt dort **pausiert**, bis der PC zurück ist; dann geht es mit dem Stand vom Master weiter.
- **Sicherung:** täglich automatisch auf ein zweites Laufwerk/USB, dazu **Savegames** (benennen, laden, zurückspringen) in der Leitstelle.
- **Ereignis-Takt:** etwa alle 40 Echtminuten passiert ein Ereignis (große seltener, kleine häufiger; Regler in der Leitstelle).

### Wirtschaft
- **Mehrere Firmen dürfen dasselbe Produkt herstellen** (echter Wettbewerb).
- Die **KI-Chefs denken sich selbst aus**, was sie herstellen, und ob sie dafür Waren anderer Firmen brauchen.
- **Preise:** Der Festpreis aus der Materialliste ist der **Richtwert**, am Markt darf der Preis um ihn herum schwanken (Angebot und Nachfrage).
- **Materialliste (Katalog) des Masters:** Eine große Liste aller Materialien und Waren, die Firmen verwenden können. Jeder Eintrag hat einen **vom Master festgelegten Preis**. Braucht ein Chef für sein Produkt ein Material, das noch nicht in der Liste steht, **fragt er beim Master an**; der Master nimmt es auf und **legt den Preis fest**.
- **Patente:** Meldet ein Chef ein Produkt als **Patent** an, darf **nur seine Firma** es herstellen (das Produkt ist für andere gesperrt). Ohne Patent darf **jede Firma** das Produkt herstellen. Existiert ein Produkt schon in der Liste, kann der Chef es nur dann für sich sperren, wenn er das Patent anmeldet.
- **Insolvenz:** Das Gericht wickelt ab, die Mitarbeiter werden arbeitslos, der **PC-Platz wird frei**, und ein **Bürger mit Idee und Kredit gründet dort neu** (neuer KI-Chef).

## Daraus folgt (Architektur)

| Baustein | Neu oder erweitert |
|---|---|
| Denk-Planer pro PC | Warteschlange für Denk- und Gesprächsaufträge, Priorität (wichtige Entscheidung vor Plausch), Budget pro Weltstunde, gemeinsamer Modellzugriff |
| Bürger-Geist | Gedächtnisspeicher mit Verdichtung, Persönlichkeit, Ziele, Gefühle, Beziehungsgraph, Tagebuch; bei Diskless-Clients **liegt der Speicher beim Master** (NFS/Redis), nicht im RAM des Clients |
| Gesprächs-Motor | Wer redet mit wem (Ort, Beziehung, Anlass), Gerüchte mit Wahrheitsgehalt, Auswirkungen auf Entscheidungen; Stadt-übergreifend über den Master |
| Haushalte und Lebenslauf | Haushalts- und Personenkonten, Erbe, Geburt/Tod, Umzug |
| Zentralbank | KI-Chef plus Regelwerk, Leitzins, Kredite, Sparkonten, Vermögensübersicht, Bonitätsprüfung |
| Zentralfirmen | Je eine Master-Figur mit eigener Rolle, die Dienste anbietet (Post, Medien, Steuern, Gericht, Bahn, Großmarkt, Versicherung) |
| Ereignis-Motor | Alle ~40 Minuten ein Ereignis, vom Master ausgewürfelt oder von einer Medien-/Staatsfigur ausgelöst |
| Materialliste und Patente | Master-Katalog mit festen Preisen, Anfrage neuer Materialien beim Master, Patentregister (nur der Inhaber darf produzieren) |
| Insolvenz und Neugründung | Gericht, Gläubiger, frei werdende Plätze, Gründung durch Bürger |

## Vorgehen: pro große Aufgabe ein eigener Agent

Damit nichts im Gesamtkontext ertrinkt, bekommt **jede große Aufgabe einen eigenen Agenten** mit eigenem Auftrag, eigenen Tests und eigener Doku. Reihenfolge nach Abhängigkeit:

1. **Messen und Denk-Planer** (Hardware, Modell-Benchmark auf CPU, Denkbudget; Grundlage für alles Weitere)
2. **Bürger-Geist** (Gedächtnis, Persönlichkeit, Ziele, Gefühle, Tagebuch)
3. **Haushalte und Lebenslauf**
4. **Zentralbank mit KI-Chef, Kredite, Sparkonten**
5. **Gespräche untereinander** (Gerüchte, Jobtipps, Beziehungen, zwischen Städten)
6. **Zentralfirmen und Ereignis-Motor**
7. **Materialliste, Patente, Wettbewerb, Insolvenz und Neugründung**

## Anmeldung und Datenhaltung umbauen (Agent 0): gebaut
Alles Geklärte ist umgesetzt, getestet (auch verteilt über ein echtes Redis) und in [Schritt 4](04-spiel-engine.md#lebenszyklus-einer-simulation) beschrieben:
- [x] Client meldet die **MAC-Adresse** statt der Systemkennung (Kennung `pc-<mac>`).
- [x] Neue Rechner stehen als **wartend** in der Leitstelle und brauchen eine **Freigabe** (`approve`/`reject`/`assign`); Hardware, Name und „zuletzt gesehen“ werden dauerhaft gespeichert.
- [x] Phasen der Welt: Lobby (Uhr steht), dann `POST /api/sim/start`, läuft, Pause, Beenden (`/api/sim/stop`).
- [x] Zustand der Stadt (**jeder Bürger mit Geldbörse und Vorrat**) und das Chef-Gedächtnis liegen **auf dem Master**; der Client lädt beim Beitritt und schickt zum Stichtag.
- [x] **Gemeinsamer Stichtag** alle 10 Echt-Minuten: Der Master speichert die ganze Welt (Datenbank + alle Knotenstände) als ein Savegame, nur vollständige Stichtage zählen; nach Absturz startet er vom letzten vollständigen.
- [x] Fällt ein Client aus, **pausiert** seine Firma oder Stadt (Welt dort friert ein), die übrige Welt läuft weiter.
- [x] **Savegames** (benennen, auflisten, laden, löschen) und **tägliche Sicherung** auf einen eigenen Pfad mit Aufbewahrungsdauer.
- [x] **Geordnetes Beenden:** Endstand holen, Clients löschen alles (Gedächtnis, Modell, Zwischenspeicher, Logs) und fahren herunter; nicht erreichbare Clients erscheinen als Warnung und löschen beim nächsten Kontakt.
- [x] **Modelle** liegen auf dem Master; ein Client holt sie beim Beitritt (HTTP im Intranet, Prüfsumme).
- [x] **Warnungen** in der Leitstelle (Client verstummt, Stichtag unvollständig, Client beim Beenden nicht erreichbar, Sicherung fehlgeschlagen).

Noch offen aus diesem Block: die Bedienung in der Leitstelle (Freigabe-Knopf, Start/Beenden, Savegame-Liste, Warnungen; die Schnittstelle dafür steht) und die Reaktion von Gericht/Zentralbank, wenn ein Client sehr lange fehlt (siehe offene Punkte).

## Offene Punkte
- Welches Sprachmodell (nach der Hardware-Messung).
- Bürgerzahl je Stadt (nach der Hardware-Messung).
- Wie lange darf ein pausierter Client fehlen, bevor Gericht/Zentralbank reagieren?
