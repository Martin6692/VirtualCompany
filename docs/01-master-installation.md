# Schritt 1: Master-PC installieren

Ziel: Auf dem Master läuft Ubuntu Desktop 26.04.1 LTS, und Claude Code kommt per SSH darauf. Ab dann übernimmt Claude Code die weitere Einrichtung (Hardware-Erfassung, LTSP, Broker usw.).

> **Warum 26.04 statt 24.04:** Sicherheitsupdates bis April 2031 (24.04: bis 2029), neuerer Kernel und neuere Grafiktreiber. LTSP ist im Paketarchiv von 26.04 enthalten (Version 23.02, dieselbe wie unter 24.04), aber nicht ausdrücklich als getestet bestätigt. **Rückfallplan:** Läuft LTSP auf 26.04 nicht sauber, wird der Master mit 24.04 LTS neu installiert. Der Simulations-Code hängt nicht von der Version ab.

Die Schritte 1 bis 4 machst du selbst am Rechner. Ab Schritt 5 geht es über SSH.

> **Gewählter Weg (2026-12-01):** Ubuntu wird am Windows-PC per Hyper-V-VM direkt auf die 240-GB-Platte installiert, danach wird die Platte eingebaut. Anleitung: [01a-installation-per-vm.md](01a-installation-per-vm.md). Sie ersetzt die Schritte 1 bis 3 hier; Schritt 4 wird dort in der VM erledigt.

## Vorher nachschauen

Bitte notieren und Claude Code mitteilen:

- [ ] Wie viele **Netzwerkanschlüsse** hat der Master? (1 oder 2)
- [ ] Wie sind die Rechner verbunden? (gemeinsamer Switch? hängt der Switch am normalen Heimrouter?)
- [ ] Haben die **Client-PCs eigene Festplatten**, oder sind sie wirklich ohne Platte?

Warum das wichtig ist: Für den Netzwerk-Boot (PXE/LTSP) gibt es zwei Wege.

| Variante | Aufbau | Vorteil | Nachteil |
|---|---|---|---|
| **A: Eigenes Netz** | Master hat 2 Anschlüsse: einer zum Heimrouter (Internet), einer zum Switch mit den Clients | Sauber getrennt, kein Ärger mit dem Heimrouter | Zweite Netzwerkkarte nötig (USB-Adapter reicht) |
| **B: Ein Netz** | Alles hängt am Heimnetz, Master nutzt „Proxy-DHCP“ | Keine Zusatz-Hardware | Heimrouter und Master teilen sich das Netz, etwas fehleranfälliger |

## Ziel-Laufwerk des Masters

Der Master läuft auf einer 240-GB-Platte, die aktuell in einem USB-Gehäuse steckt und **fest in den Master eingebaut** wird.

**Empfehlung: Platte zuerst einbauen, dann Ubuntu installieren.** Das ist der einfachste Weg, weil das BIOS die Platte dann gleich an ihrem endgültigen Platz sieht. Dafür die Platte aus dem USB-Gehäuse nehmen (meist eine 2,5-Zoll-SATA-SSD oder eine M.2-SSD) und mit SATA-Daten- und Stromkabel bzw. im M.2-Steckplatz einbauen.

Falls du zuerst über USB installierst und später einbaust, geht das auch: Ubuntu findet seine Partitionen über eindeutige Kennungen (UUIDs), nicht über den Anschluss. Nach dem Einbau musst du im BIOS nur den Boot-Eintrag neu wählen (siehe Schritt 2).

| Eigenschaft | Wert (geprüft am 2026-12-01 am Windows-PC) |
|---|---|
| Bezeichnung | External USB3.0 |
| Größe | 240 GB (ca. 223 GiB) |
| Typ | sehr wahrscheinlich SSD im USB-Gehäuse (keine Drehzahl gemeldet) |
| Inhalt | leer (nur eine leere NTFS-Partition, Windows-Laufwerk `E:`) |

- Der Ubuntu-Installer löscht die Platte komplett und legt alles neu an, auch die Boot-Partition (EFI). Vorher muss am Windows-PC nichts vorbereitet werden.
- Im Installer an der Größe erkennen: Installations-Stick ca. 8 GB, Ziel-Platte ca. 240 GB.
- Falls im Master noch eine andere Platte steckt, diese im Installer **nicht** auswählen.
- 240 GB reichen für Ubuntu, das LTSP-Abbild der Clients (wenige GB) und mehrere kleine KI-Modelle (je ca. 2–10 GB).
- Nur falls vorerst über USB betrieben: einen **USB-3-Anschluss** (meist blau) nehmen, sonst wird der Master spürbar langsam.

## Schritt 1: USB-Stick erstellen (am Windows-PC)

1. Ubuntu Desktop 26.04.1 LTS herunterladen: <https://ubuntu.com/download/desktop> (ca. 6 GB). Darauf achten, dass im Dateinamen `26.04.1` steht (z. B. `ubuntu-26.04.1-desktop-amd64.iso`).
2. Rufus herunterladen: <https://rufus.ie> (oder balenaEtcher).
3. USB-Stick mit mindestens 8 GB einstecken. **Alle Daten darauf werden gelöscht.**
4. In Rufus: Laufwerk = USB-Stick, Startart = die Ubuntu-ISO, Partitionsschema = **GPT**, Zielsystem = **UEFI**. Auf „Start“ klicken.

## Schritt 2: BIOS/UEFI am Master einstellen

1. Master einschalten und ins BIOS gehen (meist `Entf`, `F2` oder `F10` beim Start).
2. Booten vom USB-Stick erlauben bzw. Boot-Reihenfolge: USB zuerst.
3. Falls vorhanden: **Secure Boot** kann an bleiben (Ubuntu unterstützt es).
4. Speichern und neu starten, Stick bleibt drin.
5. **Nach der Installation:** Im BIOS die 240-GB-Platte als erstes Boot-Laufwerk einstellen (Eintrag heißt meist „ubuntu“ oder trägt den Namen der Platte).
6. **Falls die Platte erst nach der Installation eingebaut wird:** Nach dem Einbau startet der Master eventuell nicht direkt. Dann im BIOS-Bootmenü den Eintrag „ubuntu“ bzw. die eingebaute SSD neu als erstes Boot-Laufwerk wählen. Ubuntu selbst muss dafür nicht neu installiert werden.

## Schritt 3: Ubuntu installieren

1. Im Startmenü „Try or Install Ubuntu“ wählen.
2. Sprache **Deutsch**, Tastatur **Deutsch**.
3. Netzwerk: per Kabel verbinden (für Updates während der Installation).
4. „Ubuntu installieren“ → „Interaktive Installation“ → „Standard-Auswahl“.
5. Haken setzen bei **„Software von Drittanbietern für Grafik- und WLAN-Hardware installieren“** (wichtig für die Grafikkarte).
6. „Festplatte löschen und Ubuntu installieren“. **Ziel-Laufwerk genau prüfen** (siehe unten): Es muss die 240-GB-Platte „External USB3.0“ sein, nicht der Installations-Stick und keine andere Platte.
7. Benutzer anlegen:
   - Rechnername: **`master`**
   - Benutzername: frei wählbar (z. B. `martin`) – bitte Claude Code mitteilen
   - Passwort: frei wählbar – **nicht** an Claude Code weitergeben
8. Installation abschließen, neu starten, USB-Stick abziehen.

## Schritt 4: SSH einschalten (am Master, im Terminal)

Terminal öffnen mit `Strg` + `Alt` + `T`, dann nacheinander:

```bash
sudo apt update && sudo apt upgrade -y
```

```bash
sudo apt install -y openssh-server
```

```bash
sudo systemctl enable --now ssh
```

IP-Adresse des Masters anzeigen und Claude Code mitteilen:

```bash
hostname -I
```

## Schritt 5: Zugang für Claude Code per Schlüssel

Claude Code gibt keine Passwörter ein. Der Zugang läuft deshalb über einen SSH-Schlüssel vom Windows-PC.

1. Claude Code erstellt (nach deinem OK) auf dem Windows-PC einen Schlüssel und zeigt dir den **öffentlichen** Teil (eine Zeile, beginnt mit `ssh-ed25519`).
2. Du trägst diese Zeile am Master ein:

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
```

```bash
nano ~/.ssh/authorized_keys
```

Zeile einfügen, mit `Strg` + `O`, `Enter`, `Strg` + `X` speichern und schließen. Dann:

```bash
chmod 600 ~/.ssh/authorized_keys
```

### sudo ohne Passwort (deine Entscheidung)

Für Installationen braucht Claude Code `sudo`. Weil es kein Passwort eingeben kann, gibt es zwei Möglichkeiten:

- **Option 1:** Du erlaubst `sudo` ohne Passwort für deinen Benutzer. Bequem; für ein abgeschottetes Bastel-Netz vertretbar, aber jeder mit dem SSH-Schlüssel hat dann volle Rechte am Master.
  ```bash
  echo "$USER ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/90-claude
  ```
  ```bash
  sudo chmod 440 /etc/sudoers.d/90-claude
  ```
  Rückgängig machen: `sudo rm /etc/sudoers.d/90-claude`
- **Option 2:** Claude Code schreibt dir die `sudo`-Befehle auf, und du führst sie selbst aus. Sicherer, aber langsamer.

## Danach (macht Claude Code)

- Hardware des Masters auslesen und in die Doku eintragen
- Feste IP-Adresse für den Master einrichten
- LTSP für den Netzwerk-Boot der Clients einrichten
- Clients booten, Hardware aller Clients per SSH erfassen
- Verteilung festlegen: Firmen, Stadt-PC, Mitarbeiter pro Firma
