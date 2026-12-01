#!/usr/bin/env bash
# Baut das Client-System für den Netzwerk-Boot (LTSP) als eigenes chroot und
# erzeugt daraus das LTSP-Abbild. Läuft auf dem Master.
#
#   sudo bash deploy/ltsp/build-client-image.sh [authorized_keys-Datei]
#
# Warum ein eigenes System und nicht das des Masters:
# - Ubuntu 26.04 nutzt dracut, LTSP 23.02 kann nur initramfs-tools.
#   Im Client-System wird initramfs-tools verwendet, der Master bleibt unberührt.
# - Die Clients erben keine Master-Dienste (Redis, virtualcompany-master) und
#   keine sudo-Freigaben des Masters.
#
# Mehrfach ausführbar: ein vorhandenes chroot wird aktualisiert statt neu gebaut.
# Ergebnis:
#   /srv/ltsp/<NAME>              Client-System (chroot)
#   /srv/ltsp/images/<NAME>.img   squashfs-Abbild, das die Clients per NFS laden
#   /srv/tftp/ltsp/<NAME>/        Kernel und initrd für den Netzwerk-Boot
set -euo pipefail

NAME="${NAME:-vc-client}"
ROOT="/srv/ltsp/$NAME"
SUITE="${SUITE:-$(. /etc/os-release && echo "$VERSION_CODENAME")}"
MIRROR="${MIRROR:-http://de.archive.ubuntu.com/ubuntu}"
KEYFILE="${1:-}"

if [[ $EUID -ne 0 ]]; then
    echo "Bitte mit sudo ausführen" >&2
    exit 1
fi

echo "==> Client-System $NAME ($SUITE) unter $ROOT"
DEBIAN_FRONTEND=noninteractive apt-get install -y -q debootstrap

if [[ ! -x "$ROOT/bin/bash" ]]; then
    echo "==> debootstrap (lädt das Grundsystem, dauert ein paar Minuten)"
    debootstrap --arch=amd64 --components=main,restricted,universe,multiverse \
        "$SUITE" "$ROOT" "$MIRROR"
fi

cleanup() {
    rm -f "$ROOT/usr/sbin/policy-rc.d" || true
    for d in dev/pts dev proc sys; do
        mountpoint -q "$ROOT/$d" && umount "$ROOT/$d" || true
    done
}
trap cleanup EXIT

for d in proc sys dev dev/pts; do
    mountpoint -q "$ROOT/$d" || mount --bind "/$d" "$ROOT/$d"
done
rm -f "$ROOT/etc/resolv.conf"
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"
chmod +x "$ROOT/usr/sbin/policy-rc.d"

echo "==> Paketquellen"
rm -f "$ROOT/etc/apt/sources.list"
cat > "$ROOT/etc/apt/sources.list.d/ubuntu.sources" <<EOF
Types: deb
URIs: $MIRROR
Suites: $SUITE $SUITE-updates $SUITE-backports
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu
Suites: $SUITE-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF

in_chroot() {
    chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 "$@"
}

echo "==> Pakete (Kernel, LTSP, SSH)"
in_chroot apt-get update -q
# initramfs-tools zuerst, damit der Kernel nicht dracut nachzieht
in_chroot apt-get install -y -q initramfs-tools
in_chroot apt-get install -y -q linux-image-generic
in_chroot apt-get install -y -q --no-install-recommends \
    ltsp openssh-server sshfs nfs-common sudo locales tzdata keyboard-configuration \
    console-setup nano less curl ca-certificates iproute2 iputils-ping pciutils lshw ethtool
in_chroot apt-get -y -q full-upgrade

if in_chroot dpkg -s dracut >/dev/null 2>&1; then
    echo "FEHLER: dracut ist im Client-System installiert, LTSP braucht initramfs-tools" >&2
    exit 1
fi

echo "==> Sprache, Zeitzone, Tastatur (deutsch)"
sed -i 's/^# *de_DE.UTF-8/de_DE.UTF-8/' "$ROOT/etc/locale.gen"
in_chroot locale-gen >/dev/null
echo 'LANG=de_DE.UTF-8' > "$ROOT/etc/default/locale"
ln -sf /usr/share/zoneinfo/Europe/Berlin "$ROOT/etc/localtime"
echo 'Europe/Berlin' > "$ROOT/etc/timezone"
cat > "$ROOT/etc/default/keyboard" <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="de"
XKBVARIANT=""
XKBOPTIONS=""
BACKSPACE="guess"
EOF

echo "==> SSH-Zugang (root, nur mit Schlüssel)"
# LTSP nimmt /root/* nicht ins Abbild auf (image.excludes). Deshalb liegen die
# Schlüssel unter /etc/ssh/authorized_keys/<benutzer>, sshd sucht zusätzlich dort.
install -d -m 755 "$ROOT/etc/ssh/sshd_config.d" "$ROOT/etc/ssh/authorized_keys"
cat > "$ROOT/etc/ssh/sshd_config.d/50-virtualcompany.conf" <<'EOF'
# VirtualCompany: Schlüssel zusätzlich zentral ablegen (überlebt LTSP-Abbild)
AuthorizedKeysFile .ssh/authorized_keys /etc/ssh/authorized_keys/%u
PasswordAuthentication no
PermitRootLogin prohibit-password
EOF
if [[ -n "$KEYFILE" ]]; then
    install -m 644 "$KEYFILE" "$ROOT/etc/ssh/authorized_keys/root"
fi
rm -rf "$ROOT/root/.ssh"

echo "$NAME" > "$ROOT/etc/hostname"
in_chroot apt-get clean
rm -f "$ROOT/etc/resolv.conf"
ln -sf ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"

cleanup
trap - EXIT

echo "==> LTSP-Abbild erzeugen"
ltsp image "$NAME"

echo
echo "Fertig: /srv/ltsp/images/$NAME.img"
