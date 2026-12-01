# Schritt 3: Netzwerk-Boot der Clients (LTSP)

Die Client-PCs haben keine eigene Installation. Sie booten über Ethernet vom Master: Das BIOS fragt per PXE nach Boot-Code, der Master liefert iPXE, Kernel und initrd, und das eigentliche System kommt als schreibgeschütztes Abbild per NFS. Änderungen landen nur im Arbeitsspeicher des Clients und sind nach einem Neustart weg.

**Stand 2026-12-01: funktioniert.** Getestet mit einer Test-Client-VM ohne Festplatte: bootet, System läuft fehlerfrei, SSH-Zugang und Hardware-Erfassung klappen.

## Aufbau

Die Clients hängen in einem **eigenen Netz**, in dem der Master selbst die Adressen vergibt:

```
Client-PC (ohne Platte)               Master (192.168.67.1 im Client-Netz)
───────────────────────               ─────────────────────────────────────────
BIOS: PXE-Boot  ── DHCP ───────────►  dnsmasq vergibt 192.168.67.20–250
                ── TFTP ───────────►  iPXE (snponly.efi), Menü ltsp.ipxe
iPXE            ── TFTP ───────────►  Kernel + initrd des Client-Systems + ltsp.img
initrd          ── NFS (nur lesen) ►  /srv/ltsp/images/vc-client.img (squashfs)
Client-System läuft im RAM-Overlay
```

Der Master braucht dafür **zwei Netzwerkkarten**: eine ins normale Netz (Internet, Leitstelle) und eine zum Switch der Clients.

| Pfad auf dem Master | Inhalt |
|---|---|
| `/srv/ltsp/vc-client/` | Client-System als Ordner (chroot), hier wird installiert |
| `/srv/ltsp/images/vc-client.img` | daraus gebautes Abbild (ca. 1,1 GB), das die Clients laden |
| `/srv/tftp/ltsp/` | iPXE, Menü, Kernel, initrd, `ltsp.img` |
| `/etc/ltsp/ltsp.conf` | Einstellungen für Clients |
| `/etc/dnsmasq.d/ltsp-dnsmasq.conf` | von LTSP erzeugt |
| `/etc/netplan/50-virtualcompany.yaml` | Netzwerkkarten des Masters (per MAC-Adresse) |

## Warum ein eigenes Client-System

- **Technisch nötig:** Ubuntu 26.04 baut seine Startdateien mit *dracut*, LTSP 23.02 kann nur *initramfs-tools*. Das Client-System nutzt initramfs-tools, der Master bleibt unverändert.
- **Sauber getrennt:** Die Clients bekommen keine Master-Dienste (Redis, Leitstelle) und keine `sudo`-Freigabe des Masters.
- **Passend:** Später kommen dort genau die Dinge hinein, die die Clients brauchen (Ollama, Agent, Kiosk-Browser).

## Warum ein eigenes Client-Netz (und nicht das Heimnetz)

LTSP kann auch im bestehenden Netz neben dem normalen Router arbeiten („Proxy-DHCP“). **Das ist mit dnsmasq 2.92 aus Ubuntu 26.04 kaputt:** Bei der zweiten PXE-Anfrage eines Clients hängt dnsmasq in einer Endlosschleife (100 % CPU, Funktion `match_netid_wild`, auf der dnsmasq-Mailingliste gemeldet, ohne Lösung). Am 2026-12-01 nachgestellt. Deshalb: eigenes Netz, Master vergibt die Adressen selbst. Das ist ohnehin sauberer – die Clients stören das Heimnetz nicht.

## Einrichten (macht Claude Code per SSH)

Client-System bauen und Abbild erzeugen (lädt ca. 1–2 GB):

```bash
sudo bash ~/VirtualCompany/deploy/ltsp/build-client-image.sh /pfad/zu/oeffentlichem/schluessel.pub
```

Netzwerk-Boot einrichten (die Client-Netzwerkkarte muss vorher `192.168.67.1/24` haben, siehe netplan):

```bash
sudo bash ~/VirtualCompany/deploy/ltsp/setup-netboot.sh dhcp
```

Software für die Clients ändern: im chroot installieren, dann Abbild neu bauen:

```bash
sudo ltsp image vc-client
```

Nach Änderungen an `ltsp.conf` oder an Benutzern des Masters:

```bash
sudo ltsp initrd
```

## Stolperstellen, die schon gelöst sind

| Problem | Lösung |
|---|---|
| LTSP schaltet SSH auf Clients ab | `KEEP_SYSTEM_SERVICES="ssh"` in `ltsp.conf` |
| LTSP entfernt SSH-Hostschlüssel aus dem Abbild, sshd startet nicht („no hostkeys available“) | `POST_INIT_SSH_HOSTKEYS="ssh-keygen -A"` in `ltsp.conf` |
| LTSP nimmt `/root/*` nicht ins Abbild auf → root-Schlüssel fehlt | Schlüssel unter `/etc/ssh/authorized_keys/root`, sshd sucht dort zusätzlich |
| Proxy-DHCP: Hyper-V/UEFI meldet Architektur 7, LTSP bietet nur 9 an | Zusatzregel `BC_EFI` (nur relevant, falls Proxy-Modus je wieder geht) |

## An den echten Client-PCs (einmalig im BIOS/UEFI)

1. **Netzwerk-Boot (PXE) einschalten**, oft unter „Network Stack“ oder „PXE Boot“, IPv4.
2. Netzwerk-Boot als **erste Boot-Option** setzen (oder beim Start mit F12 o. ä. auswählen).
3. **Secure Boot ausschalten** – das iPXE aus Ubuntu ist nicht signiert.
4. Per Ethernet an den **Client-Switch**, an dem auch die zweite Netzwerkkarte des Masters hängt.

## Zugang zu den Clients

- `root` per SSH, **nur mit Schlüssel** (der Projekt-Schlüssel von Claude Code), über den Master als Zwischenstation, z. B. `ssh -J <master> root@192.168.67.x`.
- Die Benutzer des Masters gibt es auch auf den Clients (LTSP überträgt sie beim `ltsp initrd`).
- Client-Namen: `ltsp` + letzte Stelle der IP (z. B. `ltsp170`). Feste Namen pro MAC-Adresse gehen über `ltsp.conf`.

## Werkbank: Master als VM

Die Master-SSD kann ohne echten Master-PC betrieben werden:

| Ort | VM | Heimnetz-Karte | Client-Netz |
|---|---|---|---|
| Laptop (Hyper-V) | `VirtualCompany-Master` | Default Switch, DHCP | privater Switch `VC-Clients` |
| Proxmox-Server | `180 vc-master` | `vmbr1`, fest `192.168.1.180`, NAT über den Host | isolierte Bridge `vmbr9` (ohne Uplink) |

Test-Client ohne Platte: Hyper-V `VirtualCompany-Client-Test` bzw. Proxmox `181 vc-client-test`.

Auf dem Proxmox-Server wurde dafür ergänzt: Bridge `vmbr9` in `/etc/network/interfaces` (Sicherung: `interfaces.vor-vmbr9.bak`) und eine UFW-Regel, die nur Verkehr **innerhalb** von `vmbr9` erlaubt. Zugriff: `ssh -J proxmox martin6692@192.168.1.180`.

## Offen

- **Echter Master:** braucht eine zweite Netzwerkkarte (USB-Adapter reicht) und einen Switch für die Clients. Danach in `50-virtualcompany.yaml` die MAC-Adressen der echten Karten ergänzen.
- **Arbeitsspeicher der Clients:** Das Client-System braucht im Leerlauf ca. 300 MB. Dazu kommen später Ollama-Modell und Agent – wie viel geht, zeigt die Hardware-Erfassung.
- Grafische Oberfläche (Kiosk-Browser) und Ollama sind noch nicht im Client-System.
