#!/usr/bin/env bash
# Richtet den Netzwerk-Boot auf dem Master ein: dnsmasq (TFTP + DHCP), iPXE, NFS
# und die LTSP-initrd. Vorher einmal build-client-image.sh ausführen.
#
#   sudo bash deploy/ltsp/setup-netboot.sh dhcp           # eigenes Netz für die Clients (empfohlen)
#   sudo bash deploy/ltsp/setup-netboot.sh proxy          # ein Netz – mit dnsmasq 2.92 defekt!
#
# proxy: Der normale Router vergibt weiter die IP-Adressen. dnsmasq auf dem
#        Master sagt den Clients nur, wo es den Boot-Code gibt (Proxy-DHCP).
#        Funktioniert in jedem bestehenden Netz, stört den Router nicht.
# dhcp:  Der Master hat eine zweite Netzwerkkarte für ein eigenes Client-Netz
#        (192.168.67.0/24, Master = 192.168.67.1) und vergibt dort selbst IPs.
#        Die Karte muss vorher die Adresse 192.168.67.1/24 haben.
#
# Hinweis: Die Clients brauchen im BIOS Netzwerk-Boot (PXE) und, weil iPXE nicht
# signiert ist, ausgeschaltetes Secure Boot.
set -euo pipefail

MODE="${1:-dhcp}"
if [[ $EUID -ne 0 ]]; then
    echo "Bitte mit sudo ausführen" >&2
    exit 1
fi

echo "==> ltsp.conf"
if [[ ! -f /etc/ltsp/ltsp.conf ]]; then
    install -d /etc/ltsp
    cat > /etc/ltsp/ltsp.conf <<'EOF'
# LTSP-Konfiguration für VirtualCompany (siehe man ltsp.conf)
# Nach Änderungen: sudo ltsp initrd
[server]

[common]
# deutsche Tastatur und Zeitzone kommen aus dem Client-System

[clients]
# LTSP schaltet SSH auf Clients standardmäßig ab – wir brauchen es (Wartung per Schlüssel)
KEEP_SYSTEM_SERVICES="ssh"
# LTSP entfernt die SSH-Hostschlüssel aus dem Abbild; ohne neue startet sshd nicht
POST_INIT_SSH_HOSTKEYS="ssh-keygen -A"

# Hier können später pro Client (MAC-Adresse) Einstellungen stehen, z. B.:
# [52:54:00:12:34:56]
# HOSTNAME=client-1
EOF
fi

grep -q '^KEEP_SYSTEM_SERVICES=.*ssh' /etc/ltsp/ltsp.conf || \
    echo "Hinweis: In /etc/ltsp/ltsp.conf fehlt KEEP_SYSTEM_SERVICES=\"ssh\" unter [clients] – ohne läuft auf den Clients kein SSH." >&2
grep -q '^POST_INIT_SSH_HOSTKEYS=' /etc/ltsp/ltsp.conf || \
    echo "Hinweis: In /etc/ltsp/ltsp.conf fehlt POST_INIT_SSH_HOSTKEYS=\"ssh-keygen -A\" unter [clients] – ohne Hostschlüssel startet sshd nicht." >&2

echo "==> dnsmasq ($MODE)"
case "$MODE" in
    proxy)
        # ACHTUNG: dnsmasq 2.91/2.92 (Ubuntu 26.04) hängt im Proxy-Modus bei der
        # zweiten PXE-Anfrage in einer Endlosschleife (match_netid_wild).
        # Getestet am 2026-12-01: unbrauchbar. Empfohlen ist "dhcp".
        echo "WARNUNG: Proxy-Modus ist mit dnsmasq 2.92 fehlerhaft, siehe docs/03-netzwerk-boot.md" >&2
        ltsp dnsmasq --proxy-dhcp=1 --real-dhcp=0
        # LTSP bietet im Proxy-Modus den Boot-Code nur für UEFI-Architektur 9 an,
        # viele UEFI-Firmwares (auch Hyper-V) melden sich als Architektur 7.
        cat > /etc/dnsmasq.d/ltsp-bc-efi.conf <<'EOF'
# Ergänzung zu ltsp-dnsmasq.conf (VirtualCompany): UEFI-Architektur 7
pxe-service=tag:proxy,tag:!ipxe,BC_EFI,"snponly.efi",ltsp/snponly.efi
pxe-service=tag:proxy,tag:ipxe,BC_EFI,"ltsp.ipxe",ltsp/ltsp.ipxe
EOF
        ;;
    dhcp)
        ltsp dnsmasq --proxy-dhcp=0 --real-dhcp=1
        rm -f /etc/dnsmasq.d/ltsp-bc-efi.conf
        ;;
    *) echo "Unbekannter Modus: $MODE (proxy oder dhcp)" >&2; exit 1 ;;
esac

echo "==> iPXE-Menü und Boot-Dateien"
ltsp ipxe

echo "==> NFS-Freigabe für /srv/ltsp (nur lesen)"
ltsp nfs

echo "==> LTSP-initrd (Benutzer und ltsp.conf für die Clients)"
ltsp initrd

systemctl restart dnsmasq
systemctl restart nfs-server
systemctl is-active --quiet dnsmasq && systemctl is-active --quiet nfs-server
echo
echo "Fertig. Clients können jetzt per Netzwerk (PXE) booten."
