# Schritt 16: Installation und Betrieb auf echter Hardware

Anleitung für Martin: vom frischen Master bis zum ersten echten Lauf mit diskless LTSP/PXE-Clients. Sie fasst [01](01-master-installation.md), [02](02-master-software.md), [03](03-netzwerk-boot.md) und [15](15-gesamtlauf.md) zusammen und ergänzt, was für echte Rechner fehlte.

> **Was geprüft ist und was nicht (Stand 2026-12-02):** Die Skripte sind mit `bash -n` und `shellcheck` sauber, die Units mit `systemd-analyze verify` auf Syntax geprüft, `make-wheelhouse.sh` und die Vorabprüfungen laufen (Letztere mit Fake-Umgebung im Test und einmal real mit Redis). **Auf echter Hardware oder in einem echten LTSP-Boot ist `install.sh` (Firewall, apt, systemd), `install-into-image.sh` und der Ollama-Teil noch nicht gelaufen.** Wo etwas Vermutung ist, steht es dabei. Der Gesamtlauf mit echten Prozessen ist in [15](15-gesamtlauf.md) belegt.

## 0. Überblick und Entscheidungen

```
Heimnetz / Admin-PC ──(SSH 22, Leitstelle 8080)──► MASTER (Ubuntu, 2 Netzwerkkarten)
                                                     │  Redis 6379, Leitstelle+Modelle 8080 (Python, waitress)
                                                     │  LTSP: dnsmasq (DHCP/TFTP), NFS
                                      Client-Netz 192.168.67.0/24 (Master = 192.168.67.1)
                                                     │
                        Switch ──► Client 1 … n (diskless, PXE, 16 GB RAM, CPU-only)
                                      jeder: virtualcompany-client (root) + Ollama (nur localhost)
```

| Thema | Entscheidung |
|---|---|
| Betriebssystem Master | **Ubuntu 24.04 LTS oder neuer** (26.04 ist der Plan). **22.04 geht nicht ohne Weiteres:** die Software braucht Python >= 3.11 (`tomllib`), 22.04 liefert 3.10. `install.sh` und `preflight.py` brechen dort mit klarer Meldung ab. |
| Internet | Nur **während der Einrichtung** (apt, Wheelhouse, Ollama und Modell holen). Zur Laufzeit gar nicht; der Intranet-Wächter im Code lehnt andere Adressen ab. |
| Rollen | Alle Clients sind gleich. Welche Firma oder Stadt ein Rechner wird, entscheidet der Master anhand der **MAC-Adresse** nach der Freigabe in der Leitstelle. |
| Ports (nur LAN) | 22 SSH, 8080 Leitstelle und Modell-Download, 6379 Redis (mit Passwort), 67/udp DHCP und 69/udp TFTP (PXE), 2049 und 111 NFS. Auf den Clients lauscht Ollama nur auf `127.0.0.1:11434`. |

## 1. Vorbereitung an einem Rechner mit Internet (einmalig)

Alles, was später ohne Internet auskommen muss, wird vorher auf einen USB-Stick gelegt:

1. **Projekt** (dieses Repository) auf den Stick kopieren.
2. **Wheelhouse** (Python-Pakete) bauen, auf einem Linux-Rechner (oder WSL mit Ubuntu) **mit derselben Python-Version wie der Master** (24.04: 3.12, 26.04: 3.13 oder 3.14):

   ```bash
   cd VirtualCompany
   bash deploy/offline/make-wheelhouse.sh        # oder: PYTHON=python3.12 bash deploy/offline/make-wheelhouse.sh
   ```

   Das Skript lädt nur fertige Pakete (wheels), schreibt `wheelhouse/PYTHON_VERSION` und `SHA256SUMS` und installiert zur Gegenprobe alles ohne Internet in eine leere Umgebung. Der Ordner `wheelhouse/` muss danach im Projektordner auf dem Master liegen.
3. **Ollama** (Programm für die Clients): von der Ollama-Release-Seite die Datei `ollama-linux-amd64.tar.zst` (ältere Versionen: `.tgz`) laden (Version notieren). Auf den Stick.
4. **Modell** als GGUF-Datei, z. B. Qwen2.5 3B Instruct, Quantisierung Q4_K_M (Dateiname z. B. `qwen2.5-3b-instruct-q4_k_m.gguf`, ca. 2 GB). Die Quelle (meist Hugging Face) und die Prüfsumme dort notieren. Siehe Abschnitt 8 zur Modellwahl. Auf den Stick.
5. Optional **apt-Pakete** vorab: Der Master braucht beim Einrichten kurz Zugriff auf die Ubuntu-Paketquellen (`python3-venv`, `redis-server`, `rsync`, `ufw`, `debootstrap`, `ltsp`). Hat er nie Internet, einen lokalen Spiegel oder die `.deb`-Dateien vorbereiten; das ist hier nicht automatisiert.

## 2. Master einrichten

Voraussetzung: Ubuntu läuft auf der Master-SSD, SSH geht ([01](01-master-installation.md)), die zweite Netzwerkkarte hängt am Client-Switch und hat `192.168.67.1/24` ([03](03-netzwerk-boot.md), netplan).

```bash
cd ~/VirtualCompany        # Projekt vom Stick, inklusive wheelhouse/
sudo VC_LAN_CIDRS="192.168.67.0/24,192.168.1.0/24" bash deploy/master/install.sh
```

`VC_LAN_CIDRS` ist die Liste der Netze, die den Master erreichen dürfen: das **Client-Netz** und das Netz, aus dem du per SSH und Browser arbeitest (**unbedingt eintragen, sonst sperrst du dich aus**). Ohne die Variable bleibt die Firewall unverändert.

Das Skript (mehrfach ausführbar, bei Wiederholung nur Code-Update):

| Schritt | Ergebnis |
|---|---|
| Pakete | `python3`, `python3-venv`, `rsync`, `redis-server` (oder `valkey-server`) |
| Python-Prüfung | bricht ab bei Python < 3.11 oder wenn das Wheelhouse zu einer anderen Python-Version gehört |
| Code und venv | `/opt/virtualcompany` mit `.venv`, Pakete **offline** aus `wheelhouse/` |
| Konfiguration | `/etc/virtualcompany/welt.toml` (aus `config/welt.toml`, bleibt bei Updates erhalten) |
| Redis | Passwort in `/etc/virtualcompany/env` (nur root und Dienst lesbar), Redis lauscht im LAN, nur mit Passwort |
| Dienst | `virtualcompany-master.service`, aktiviert und gestartet, Leitstelle auf Port 8080 |
| Firewall | nur mit `VC_LAN_CIDRS`: ufw, eingehend alles gesperrt außer 22, 8080, 6379, NFS aus den genannten Netzen und 67/69 udp für PXE |
| Vorabprüfung | `scripts/preflight.py` am Ende |

Daten: `/var/lib/virtualcompany/` mit `welt.sqlite`, `saves/` (Savegames), `models/` (KI-Modelle), `backup/`.

Der Dienst stoppt mit **SIGINT** (`KillSignal=SIGINT` in der Unit): Nur so sichert der Master vor dem Ende noch einen Stichtag. `systemctl stop virtualcompany-master` ist also sicher (am Prozess nachgemessen: SIGINT sichert, SIGTERM bricht hart ab).

Welt wählen: Für die Beispielwelt mit fünf Firmen `sudo cp config/welt-voll.toml /etc/virtualcompany/welt.toml` und `sudo systemctl restart virtualcompany-master`. Die echte Firmen- und Stadtliste (Zahl der Clients!) muss zur Zahl der Rechner passen: Rollen = Firmen + Städte.

### Vorabprüfung des Masters

```bash
sudo -u virtualcompany bash -c 'set -a; . /etc/virtualcompany/env; set +a; \
  /opt/virtualcompany/.venv/bin/python /opt/virtualcompany/scripts/preflight.py --config /etc/virtualcompany/welt.toml --ollama'
```

Prüft Python, Pakete, Konfiguration, **Intranet-Wächter** (Redis-, Ollama-, Master-Adressen), Redis-Verbindung samt Passwort, Schreibrechte auf Datenbank-, Savegame-, Backup- und Modellordner, ob das Backup auf einem **anderen Laufwerk** liegt, freien RAM und Plattenplatz, Modelldatei samt `.sha256`. Ausgabe je Punkt OK, WARNUNG oder FEHLER; Exit-Code 1 bei Fehlern, `--json` für Maschinen. Ollama ist auf dem Master optional (nur Warnung).

## 3. Modell auf den Master legen (offline)

Der Master verteilt die Modelldatei per HTTP; der Client holt sie nach der Freigabe, prüft die SHA-256-Summe und meldet sie bei Ollama an (`ollama create`).

```bash
sudo install -o virtualcompany -g virtualcompany -m 640 /media/stick/qwen2.5-3b-instruct-q4_k_m.gguf /var/lib/virtualcompany/models/
cd /var/lib/virtualcompany/models
sudo -u virtualcompany sh -c 'sha256sum qwen2.5-3b-instruct-q4_k_m.gguf > qwen2.5-3b-instruct-q4_k_m.gguf.sha256'
```

Die Summe mit der notierten Quelle vergleichen. Dann in `/etc/virtualcompany/welt.toml`:

```toml
[llm]
model = "qwen2.5:3b"                  # Ollama-Name, den die Clients benutzen

[models]
dir  = "models"                       # wird vom Dienst durch VC_MODELS_DIR=/var/lib/virtualcompany/models ersetzt
file = "qwen2.5-3b-instruct-q4_k_m.gguf"   # diese Datei holt jeder Client beim Beitritt
name = "qwen2.5:3b"                   # so heißt sie danach in Ollama (gleich wie [llm] model)
```

`sudo systemctl restart virtualcompany-master`, dann `curl http://127.0.0.1:8080/api/models`: die Datei muss mit Größe und `sha256` erscheinen.

> **Vermutung, nicht getestet:** `ollama create` mit nur `FROM <datei>` nimmt die Chat-Vorlage aus den GGUF-Metadaten. Antwortet das Modell wirr, ist das die erste Stelle zum Nachsehen: `VC_MODEL_IMPORT_CMD` in `client.env` kann auf ein eigenes Modelfile mit `TEMPLATE` zeigen (Platzhalter `{name}`, `{modelfile}`, `{path}`). Bis dahin fällt jeder Client bei Modellproblemen auf **Regeln** zurück, die Welt läuft weiter.

## 4. Client-Abbild (LTSP, diskless)

Die Netzwerk-Boot-Grundlage ist in [03](03-netzwerk-boot.md) beschrieben und getestet. Neu ist, dass die Client-Software ins Abbild kommt.

```bash
# 1. Client-System bauen (einmalig; lädt das Grundsystem vom Ubuntu-Spiegel, also nur in der Einrichtungsphase)
sudo bash deploy/ltsp/build-client-image.sh /pfad/zu/admin-schluessel.pub
# 2. Netzwerk-Boot einrichten (Client-Netzkarte hat vorher 192.168.67.1/24)
sudo bash deploy/ltsp/setup-netboot.sh dhcp
# 3. Client-Software, Dienst und Ollama in das Abbild, Abbild neu bauen
sudo bash deploy/client/install-into-image.sh --ollama-tarball /media/stick/ollama-linux-amd64.tar.zst
```

`install-into-image.sh` legt im Client-System an:

| Pfad im Abbild | Inhalt |
|---|---|
| `/opt/virtualcompany` | Programmcode und eigene venv (offline aus `wheelhouse/`) |
| `/etc/virtualcompany/client.env` | `VC_REDIS_URL` mit dem Passwort des Masters und `VC_MASTER_URL`; Rechte 600. **Das Passwort steckt damit im Abbild**: Abbild nur im Client-Netz ausliefern (NFS-Export von LTSP ist so eingerichtet) |
| `virtualcompany-client.service` | startet beim Booten als **root** (nötig für `systemctl poweroff` am Ende), `Restart=always`, schreibt die Vorabprüfung ins Journal |
| `ollama.service` | nur `127.0.0.1:11434`, Modelle unter `/var/lib/virtualcompany-client/ollama` (liegt im Arbeitsordner und wird beim Beenden mitgelöscht) |

Ändert sich das Redis-Passwort oder die Software, den Schritt 3 wiederholen (Abbild neu bauen, Clients neu booten). Andere Master-Adresse: `--master-ip`.

**BIOS jedes Clients** (einmalig): PXE/Network Boot an (IPv4), als erste Boot-Option, **Secure Boot aus**, Kabel am Client-Switch.

**RAM-Bedarf pro Client (Rechnung, nicht gemessen):** Das Abbild liegt im RAM-Overlay (diskless). Dazu kommen Modelldatei (ca. 2 GB bei 3B Q4), die Kopie in Ollamas Modellspeicher (nochmal ca. 2 GB, der Client löscht die `.gguf` nach dem Anmelden nicht) und das geladene Modell (ca. 2 bis 3 GB, teils geteilt über den Seiten-Cache). Rechne mit grob **6 bis 8 GB** für das 3B-Modell: bei 16 GB passt es, ein 7B-Modell nicht mehr sicher. Der LTSP-Overlay ist standardmäßig ein tmpfs (Vermutung: höchstens die Hälfte des RAM); das ist die Grenze für Modelldatei plus Ollama-Kopie.

### Vorabprüfung eines Clients

Nach dem Booten per SSH (`ssh -J master root@192.168.67.x`):

```bash
set -a; . /etc/virtualcompany/client.env; set +a
/opt/virtualcompany/.venv/bin/python /opt/virtualcompany/scripts/client_preflight.py
```

Prüft: MAC lesbar (die Kennung für die Freigabe), Intranet-Wächter, Master erreichbar (Redis mit Passwort **und** Web, Modellkatalog), Platz im Arbeitsordner (Modellgröße + 2 GB), freier RAM, Modell-Prüfsumme gegen den Master (falls schon geholt), Ollama, `systemctl` und root für das Herunterfahren.

## 5. Erster Start: Lobby, Freigabe, Start

1. Master läuft (`systemctl status virtualcompany-master`), Leitstelle im Browser: `http://192.168.67.1:8080/` (aus dem Heimnetz die Heimnetz-Adresse des Masters).
2. **Clients einschalten** (PXE). Jeder meldet sich als `pc-<mac>` mit Hardware und **wartet**. Er erscheint unter „Rechner und Arbeitsmarkt“. Die Uhr steht (Phase `lobby`).
3. **MAC-Freigabe:** Pro Rechner „Freigeben“. Der Master vergibt den nächsten freien Platz (Firma oder Stadt) oder den, den du wählst. Tipp: MAC-Adressen vorher von den Aufklebern oder per `preflight` notieren und die Reihenfolge der Freigabe festlegen, so landet die stärkste Hardware bei der Stadt mit den meisten Bürgern. Der Client holt danach Konfiguration, Stand und Modell (im Log: „Stand vom Master geladen“, Download-Fortschritt).
4. Sind alle Rollen belegt und online: **„Start“**. Ab jetzt laufen Ticks, alle 10 Echtminuten gibt es einen Stichtag.
5. Weitere Clients über der Zahl der Rollen bekommen keinen Platz („alle Plätze der Welt sind vergeben“) und bleiben wartend, das ist gewollt.

Fällt ein Client aus, friert nur seine Rolle ein (Warnung in der Leitstelle); bootet er wieder, bekommt er per gleicher MAC dieselbe Rolle samt Stand zurück.

## 6. Backup, Savegames, Beenden

**Backup der Datenbank auf ein zweites Laufwerk.** Der Master kopiert die Datenbank täglich nach `VC_BACKUP_PATH` und räumt nach `keep_days` (14) auf.

```bash
sudo blkid                                   # UUID der zweiten Platte oder des USB-Sticks
sudo mkdir -p /mnt/backup
echo 'UUID=<uuid>  /mnt/backup  ext4  defaults,nofail  0  2' | sudo tee -a /etc/fstab
sudo mount /mnt/backup && sudo chown virtualcompany:virtualcompany /mnt/backup
sudo sed -i 's|^VC_BACKUP_PATH=.*|VC_BACKUP_PATH=/mnt/backup|' /etc/virtualcompany/env
sudo systemctl restart virtualcompany-master
```

Die Unit darf nach `/mnt/backup` und `/media` schreiben (`ReadWritePaths`); andere Pfade würde `ProtectSystem=strict` blockieren. Das Dateisystem der Platte muss Unix-Rechte kennen (ext4, nicht NTFS/FAT). Schlägt die Sicherung fehl (Stick fehlt, Platte voll), erscheint eine Warnung in der Leitstelle. Die erste Sicherung kommt ein Intervall (24 h) nach dem Start; für einen Test `[backup] interval_hours` kurz senken.

**Savegames** liegen in `/var/lib/virtualcompany/saves/` (**nicht** im Backup-Ordner): automatisch alle 10 Echtminuten (die letzten 6 bleiben), manuell über „Spielstand speichern“ in der Leitstelle (werden nie automatisch gelöscht). Zurückspringen: Leitstelle, Spielstand wählen, laden. Für Sicherheit gegen Plattenausfall den Ordner mit kopieren (Vorschlag, nicht eingerichtet):

```bash
echo '*/30 * * * * root rsync -a /var/lib/virtualcompany/saves/ /mnt/backup/saves/' | sudo tee /etc/cron.d/virtualcompany-saves
```

**Beenden, in dieser Reihenfolge:**

1. In der Leitstelle **„Beenden“**. Der Master sichert den **Endstand**, befiehlt jedem Client „löschen und herunterfahren“; Clients löschen Modell, Zwischenspeicher und Logs und fahren aus.
2. Warnungen „beim Beenden nicht erreichbar“ ansehen: solche Clients löschen beim nächsten Kontakt.
3. Erst danach den Master stoppen: `sudo systemctl stop virtualcompany-master` (sichert noch einen Stichtag), dann ggf. `sudo poweroff`.
4. Bei Stromausfall oder hartem Aus: Master starten, er springt zum letzten Stichtag (höchstens ca. 10 Minuten verloren), Lobby, Clients melden sich, „Start“.

## 7. Fehlerbehebung

| Symptom | Ursache und Vorgehen |
|---|---|
| **Client bootet nicht (PXE)** | BIOS: Network Boot, IPv4, Secure Boot aus? Kabel am Client-Switch? Auf dem Master `systemctl status dnsmasq nfs-server`, `journalctl -u dnsmasq -f` beim Booten. Bei aktiver Firewall müssen 67/69 udp und NFS offen sein (`sudo ufw status`). Details in [03](03-netzwerk-boot.md). |
| **Client bootet, erscheint aber nicht in der Leitstelle** | Auf dem Client `journalctl -u virtualcompany-client -b`, `client_preflight.py` laufen lassen. Häufig: falsches Redis-Passwort in `client.env` (Abbild neu bauen), Master-IP falsch, ufw blockt 6379, Dienst nicht aktiviert (`systemctl is-enabled virtualcompany-client`). |
| **Redis nicht erreichbar** | Master: `systemctl status redis-server` (Ubuntu 26.04 evtl. `valkey-server`), `redis-cli -a "$PASS" ping`. Ohne Passwort kommt `NOAUTH`. Lauscht Redis im LAN (`ss -ltn sport = :6379`, Eintrag `bind 0.0.0.0` im Block „virtualcompany“ der redis.conf)? Firewall: 6379 aus dem Client-Netz erlaubt? Vom Client: `preflight`-Meldung „Port offen, aber AuthenticationError“ heißt Passwort, „Connection refused/timed out“ heißt Dienst oder Firewall. |
| **Master-Dienst startet nicht** | `journalctl -u virtualcompany-master -n 50`. `preflight.py` zeigt meist die Ursache: Schreibrechte, Konfigurationsfehler, Redis. |
| **Modell lädt nicht** | `curl http://192.168.67.1:8080/api/models` vom Client: leer heißt `[models] file` oder Datei fehlt auf dem Master. Prüfsumme weicht ab: Download beschädigt, Datei im Arbeitsordner des Clients löschen (er holt neu); stimmt die `.sha256` neben dem Modell wirklich zur Datei? Platz: `/var/lib/virtualcompany-client` im RAM-Overlay voll? (`df -h`). `ollama create` schlägt fehl: `systemctl status ollama`, `ollama list`; Ollama-Version zu alt für die GGUF-Architektur? Die Welt läuft in jedem Fall mit Regeln weiter, die Warnung steht im Client-Log. |
| **Modell antwortet wirr oder zu langsam** | Chat-Vorlage (siehe Hinweis in Abschnitt 3), kleineres Modell oder weniger Bürger (Abschnitt 8). |
| **Leitstelle nicht erreichbar** | `ss -ltn sport = :8080`, Firewall: ist das Netz, aus dem du kommst, in `VC_LAN_CIDRS`? |
| **Nach Master-Neustart steht alles in der Lobby** | Gewollt. Clients melden sich selbst, „Start“ drücken. |
| **Backup-Warnung** | `/mnt/backup` eingehängt (`findmnt /mnt/backup`), Besitzer `virtualcompany`, Platz frei. |

## 8. Modellempfehlung und Bürgerzahl ableiten

> **Alle Token/s-Zahlen in diesem Abschnitt sind Vermutungen aus Überschlagsrechnung, keine Messungen.** Erst `scripts/bench.py` auf dem echten Client sagt, was stimmt.

**Empfehlung für CPU-only mit DDR3:** kleine Instruct-Modelle in 4-Bit-Quantisierung (Q4_K_M).

| Modell (GGUF, Q4_K_M) | Datei | Eignung |
|---|---|---|
| Qwen2.5 1.5B Instruct | ca. 1 GB | schnell, schwächere Entscheidungen; Rückfall, wenn 3B zu langsam |
| **Qwen2.5 3B Instruct** | ca. 2 GB | **Startempfehlung** (die Standardkonfiguration nennt `qwen2.5:3b`) |
| Qwen2.5 7B Instruct | ca. 4,5 GB | wahrscheinlich zu langsam und RAM-hungrig diskless; nicht empfohlen |

**Erwartung (Vermutung):** Die Erzeugung ist auf CPUs meist durch die Speicherbandbreite begrenzt: Token/s ist ungefähr (nutzbare Bandbreite) geteilt durch (Modellgröße). Dual-Channel DDR3-1333 bis 1600 bringt rechnerisch 21 bis 25 GB/s, praktisch oft die Hälfte. Das ergäbe für 3B Q4 (ca. 2 GB) grob **3 bis 6 Token/s**, für 1,5B Q4 grob **6 bis 12 Token/s**; Single-Channel, alte CPUs ohne AVX2 oder volle Auslastung der Kerne liegen darunter. Das passt zum Rechenbeispiel (6 Token/s) in [07](07-denkplaner.md); die Schätzung ohne Ollama (1,2 Token/s je Kern) ist gröber.

**Messen:** Auf einem echten Client mit angemeldetem Modell (die ersten Läufe laden es in den RAM und sind langsamer, das Skript wirft den ersten weg):

```bash
cd /opt/virtualcompany
.venv/bin/python scripts/bench.py --model qwen2.5:3b --runs 3 --minutes-per-world-hour 1.0
```

Es nutzt `virtualcompany/common/bench.py` (Token/s gegen `/api/generate`, nur Intranet, keine Proxys) und die Formeln aus [07](07-denkplaner.md) und gibt aus: Token/s samt Quelle (`ollama` = gemessen; sonst deutlich als Schätzung markiert, Exit-Code 3), Entscheidungen je Weltstunde, empfohlene Bürger je Stadt-PC und fertige `welt.toml`-Zeilen. `--json` für Skripte, `--fake` nur zum Trockenlauf.

**Ableiten:**

```
Entscheidungen je Weltstunde (think_budget) = Token/s × (Echtminuten je Weltstunde × 60) × 0,8 / 120
citizens_per_city                          ≈ think_budget / 0,02      (begrenzt durch freien RAM)
```

| Token/s (Beispiel) | `minutes_per_world_hour` | `budget_per_hour` | `citizens_per_city` (Obergrenze) |
|---|---|---|---|
| 3 | 1 | 1 | 50 |
| 6 | 1 | 2 | 100 |
| 6 | 5 | 12 | 600 |
| 10 | 1 | 4 | 200 |

Vorgehen: (1) `bench.py` auf dem schwächsten Client laufen lassen; (2) `minutes_per_world_hour` so wählen, wie schnell die Welt wirken soll (mehr Echtminuten je Weltstunde heißt mehr Denkzeit je Weltstunde, aber eine langsamere Welt); (3) `citizens_per_city` aus der Tabelle oder dem Skript, im Zweifel **die Hälfte** (Vermutung: Chat mit Martin und große Entscheidungen brauchen Reserve, der Master-Stichtag läuft nebenher); (4) `[think] budget_per_hour = 0` lassen, dann misst jeder Client selbst und plant mit seinem eigenen Wert, oder bewusst fest setzen, damit Läufe vergleichbar sind; (5) im Betrieb in der Leitstelle beobachten, wie oft Aufgaben mit „budget“ oder „zu_lange_gewartet“ auf Regeln zurückfallen, und `citizens_per_city` oder die Geschwindigkeit nachstellen (`POST /api/sim/speed`, live). Alltag der Bürger läuft ohnehin nur mit Regeln; das Modell kostet nur bei großen Entscheidungen und Gesprächen. Zu wenig Budget macht die Welt nicht langsam, nur regelbasierter.

## 9. Checkliste vor dem ersten echten Lauf

**Master**
- [ ] Ubuntu 24.04 oder neuer, Python >= 3.11, SSH per Schlüssel, feste IP im Client-Netz (192.168.67.1) und im Heimnetz
- [ ] `install.sh` lief ohne Fehler, `systemctl is-active virtualcompany-master redis-server` ergibt `active`
- [ ] Firewall: `sudo ufw status` zeigt nur LAN-Regeln, Zugriff aus dem Admin-Netz geht noch
- [ ] `preflight.py` ohne FEHLER (Warnungen gelesen)
- [ ] Welt-Konfiguration: Zahl Firmen + Städte = Zahl der Clients; `citizens_per_city` und `minutes_per_world_hour` aus `bench.py`
- [ ] Modell auf dem Master, `.sha256` vorhanden, `curl .../api/models` listet es, `[models] file` und `name` gesetzt
- [ ] Backup-Laufwerk eingehängt (`findmnt /mnt/backup`), `VC_BACKUP_PATH` gesetzt, Testlauf der Sicherung gesehen (Datei `welt-*.sqlite` entstanden)
- [ ] Savegame-Ordner gesichert (cron oder von Hand)

**Clients**
- [ ] BIOS: PXE an, Secure Boot aus, Boot-Reihenfolge, Kabel am Client-Switch
- [ ] Abbild neu gebaut seit der letzten Änderung am Passwort oder an der Software
- [ ] Jeder Client bootet bis zum Dienst, `client_preflight.py` ohne FEHLER (mindestens ein Client, besser alle)
- [ ] MAC-Adressen notiert, Zuordnung Rechner zu Rolle überlegt
- [ ] `bench.py` auf dem schwächsten Client mit echtem Modell gelaufen

**Trockenlauf ohne Hardware-Risiko**
- [ ] `RUN_SLOW=1 python -m pytest tests/test_e2e_cluster.py` oder `python scripts/e2e_cluster.py` auf dem Master (nach `pip install pytest` aus der Entwicklungs-Umgebung) laufen lassen: derselbe Ablauf mit echten Prozessen und Redis
- [ ] Lobby, Freigabe, Start, ein Client-Ausfall (Kabel ziehen), Wiederkehr, „Beenden“ und Neustart des Masters einmal bewusst durchgespielt

**Beim ersten Lauf beobachten**
- [ ] Nach „Start“ steigen die Ticks, die Ledger-Summe bleibt 0, Stichtage erscheinen
- [ ] RAM und CPU eines Clients (`free -h`, `top`) bei laufendem Modell; reicht der Platz im Overlay (`df -h /var/lib/virtualcompany-client`)?
- [ ] Erste Messwerte (Token/s im echten Betrieb, Fallbacks auf Regeln) in dieses Dokument eintragen und die Vermutungen in Abschnitt 8 ersetzen

## 10. Offen

- Der Ablauf ist auf echter Hardware noch nicht gelaufen (siehe Kasten oben); die ersten Fehler sind dort zu erwarten, am ehesten in Firewall-Regeln für NFS/PXE, Ollama-Import und RAM-Overlay.
- Der Client löscht die `.gguf` nach dem Anmelden bei Ollama nicht; das verdoppelt den Modellbedarf im RAM. Eine kleine Änderung in `virtualcompany/client.py` (Datei nach erfolgreichem Import entfernen) würde das lösen; in dieser Runde bewusst nicht angefasst.
- Vollständig internetloser Aufbau des Client-Systems (Spiegel für `debootstrap`) ist nicht automatisiert.
- Ubuntu 22.04 als Master ist nicht vorgesehen (Python 3.10).
