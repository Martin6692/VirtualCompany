# Schritt 1: Master-PC installieren

Ziel: Auf dem Master läuft Ubuntu Desktop 24.04 LTS, und Claude Code kommt per SSH darauf. Ab dann übernimmt Claude Code die weitere Einrichtung (Hardware-Erfassung, LTSP, Broker usw.).

Die Schritte 1 bis 4 machst du selbst am Rechner. Ab Schritt 5 geht es über SSH.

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

## Schritt 1: USB-Stick erstellen (am Windows-PC)

1. Ubuntu Desktop 24.04 LTS herunterladen: <https://ubuntu.com/download/desktop> (ca. 6 GB).
2. Rufus herunterladen: <https://rufus.ie> (oder balenaEtcher).
3. USB-Stick mit mindestens 8 GB einstecken. **Alle Daten darauf werden gelöscht.**
4. In Rufus: Laufwerk = USB-Stick, Startart = die Ubuntu-ISO, Partitionsschema = **GPT**, Zielsystem = **UEFI**. Auf „Start“ klicken.

## Schritt 2: BIOS/UEFI am Master einstellen

1. Master einschalten und ins BIOS gehen (meist `Entf`, `F2` oder `F10` beim Start).
2. Booten vom USB-Stick erlauben bzw. Boot-Reihenfolge: USB zuerst.
3. Falls vorhanden: **Secure Boot** kann an bleiben (Ubuntu unterstützt es).
4. Speichern und neu starten, Stick bleibt drin.

## Schritt 3: Ubuntu installieren

1. Im Startmenü „Try or Install Ubuntu“ wählen.
2. Sprache **Deutsch**, Tastatur **Deutsch**.
3. Netzwerk: per Kabel verbinden (für Updates während der Installation).
4. „Ubuntu installieren“ → „Interaktive Installation“ → „Standard-Auswahl“.
5. Haken setzen bei **„Software von Drittanbietern für Grafik- und WLAN-Hardware installieren“** (wichtig für die Grafikkarte).
6. „Festplatte löschen und Ubuntu installieren“.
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
