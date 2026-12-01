# Schritt 1a: Master-Platte am Windows-PC per VM installieren

Ziel: Ubuntu Desktop 26.04.1 LTS wird **am Windows-PC** auf die 240-GB-Platte installiert. Danach wird die Platte in den Master eingebaut und startet dort direkt.

So funktioniert es: Windows startet eine virtuelle Maschine (Hyper-V). Die echte USB-Platte wird direkt an diese VM durchgereicht. Der Ubuntu-Installer in der VM schreibt also auf die echte Platte. Windows selbst und die Windows-Platte bleiben unberührt.

Diese Anleitung ersetzt die Schritte 1 bis 3 aus [01-master-installation.md](01-master-installation.md). Kein USB-Stick nötig.

## Überblick

| # | Was | Wer | Dauer |
|---|---|---|---|
| A | Ubuntu-ISO herunterladen und prüfen | Claude Code (erledigt) | ca. 10 min |
| B | Hyper-V einschalten, Windows neu starten | du (Admin) | ca. 5 min |
| C | VM erstellen und starten | du (Admin, Skript) | 1 min |
| D | Ubuntu in der VM installieren | du | ca. 20 min |
| E | In der VM: Updates, SSH, Boot-Fallback | du | ca. 10 min |
| F | VM entfernen, Platte einbauen | du | – |

## A: Ubuntu-ISO

Liegt unter `C:\Users\marti\Downloads\ubuntu-26.04.1-desktop-amd64.iso` (6,5 GB, Quelle: `releases.ubuntu.com/26.04/`). Die SHA256-Prüfsumme muss lauten:

```
601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f
```

Selbst prüfen:

```powershell
(Get-FileHash "$env:USERPROFILE\Downloads\ubuntu-26.04.1-desktop-amd64.iso").Hash
```

Die ISO liegt bewusst **nicht** im Projektordner, damit OneDrive keine 6,5 GB hochlädt.

## B: Hyper-V einschalten

1. Startmenü → „PowerShell“ → Rechtsklick → **Als Administrator ausführen**.
2. In den Projektordner wechseln:

```powershell
cd "$env:USERPROFILE\OneDrive\Documents\Claude\VirtualCompany"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\01-hyperv-aktivieren.ps1
```

3. **Windows neu starten.**

Hinweis: Hyper-V bleibt danach an. Falls du später VirtualBox oder VMware nutzt, können die langsamer laufen. Abschalten geht mit `Disable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All` (Admin, Neustart).

## C: VM erstellen und starten

Vorher: **Browser und andere große Programme schließen.** Die VM braucht 4 GB freien Arbeitsspeicher.

Die 240-GB-Platte muss am Windows-PC angesteckt sein. Dann wieder in einer PowerShell **als Administrator**:

```powershell
cd "$env:USERPROFILE\OneDrive\Documents\Claude\VirtualCompany"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\02-master-vm-erstellen.ps1
```

Das Skript:
- sucht die Platte „External USB3.0“ mit ca. 240 GB (bricht ab, wenn es nicht genau eine findet),
- zeigt sie an und wartet, bis du **`JA`** eintippst,
- schaltet die Platte in Windows offline (Pflicht für das Durchreichen, Laufwerk `E:` verschwindet),
- legt die VM `VirtualCompany-Master` an (4 GB RAM, 4 Kerne, Secure Boot passend für Ubuntu),
- startet sie und öffnet das VM-Fenster.

## D: Ubuntu in der VM installieren

Im VM-Fenster:

1. „Try or Install Ubuntu“ wählen.
2. Sprache **Deutsch**, Tastatur **Deutsch**.
3. Netzwerk: läuft automatisch über Windows (kein Eingriff nötig).
4. „Ubuntu installieren“ → „Interaktive Installation“ → „Standard-Auswahl“.
5. Haken bei „Software von Drittanbietern …“ kann gesetzt werden. Die passenden **Grafiktreiber für den Master** kommen aber erst später am Master selbst (siehe F).
6. „Festplatte löschen und Ubuntu installieren“. In der VM gibt es nur **eine** Platte (ca. 240 GB) – das ist die richtige.
7. Benutzer anlegen:
   - Rechnername: **`master`**
   - Benutzername: frei wählbar (z. B. `martin`) – bitte Claude Code mitteilen
   - Passwort: frei wählbar – **nicht** an Claude Code weitergeben
8. Wenn die Installation fertig ist und „Jetzt neu starten“ erscheint: **zuerst** im VM-Fenster oben im Menü **Medien → DVD-Laufwerk → auswerfen** wählen, dann „Jetzt neu starten“ klicken. Sonst startet wieder der Installer.

## E: In der VM nachbereiten

Nach dem Neustart in Ubuntu anmelden, Terminal öffnen (`Strg` + `Alt` + `T`) und nacheinander:

Updates:

```bash
sudo apt update && sudo apt upgrade -y
```

SSH-Server:

```bash
sudo apt install -y openssh-server
```

```bash
sudo systemctl enable --now ssh
```

**Boot-Fallback (nur prüfen).** Die VM hat ihren Boot-Eintrag nur in ihrem eigenen virtuellen BIOS gespeichert. Der echte Master findet die Platte trotzdem über den Standard-Pfad `EFI/BOOT/BOOTX64.EFI`. Den legt der Ubuntu-26.04-Installer **schon selbst** an (am 2026-12-01 geprüft: `EFI/BOOT/BOOTX64.EFI` und `fbx64.efi` vorhanden). Kontrolle:

```bash
sudo ls /boot/efi/EFI/BOOT/
```

Erwartet: `BOOTX64.EFI  fbx64.efi  mmx64.efi`.

Dann herunterfahren:

```bash
sudo poweroff
```

## F: VM entfernen und Platte einbauen

1. In der Admin-PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\03-master-vm-entfernen.ps1
```

   Das entfernt nur die VM. Ubuntu auf der Platte bleibt unverändert. Die Platte bleibt in Windows **offline** – absichtlich, denn Windows kann Linux-Partitionen nicht lesen und würde sonst anbieten, sie zu formatieren (**nie bestätigen!**).

2. Platte abziehen, aus dem USB-Gehäuse nehmen und in den Master einbauen.
3. Master einschalten, ins BIOS, die eingebaute SSD bzw. den Eintrag „ubuntu“ als erstes Boot-Laufwerk wählen.
4. Am Master anmelden, Terminal öffnen und die Grafiktreiber für die echte Hardware installieren:

```bash
sudo ubuntu-drivers install
```

```bash
sudo reboot
```

5. IP-Adresse anzeigen und Claude Code mitteilen:

```bash
hostname -I
```

Weiter mit **Schritt 5** in [01-master-installation.md](01-master-installation.md) (SSH-Zugang für Claude Code).
