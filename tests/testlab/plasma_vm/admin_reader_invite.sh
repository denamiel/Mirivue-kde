#!/bin/bash
# SPDX-License-Identifier: MIT
# Exécuté EN ROOT dans l'invité jetable, sortie sur la console série.
# 1. Attend la session Plasma de liveuser et relève des preuves de session.
# 2. Qualification isolée d’un refus et de la demande Polkit. Si un dépôt RPM hors ligne est monté (/mnt/t/repo) : installe Mirivue,
#    le lance sans DISPLAY, prouve son backend Wayland natif et interagit avec
#    lui par org.freedesktop.FileManager1.
# 3. Éteint l'invité. Aucun secret ; rien n'est lu hors de l'invité.
echo '=== TESTLAB-INVITE-DEBUT ==='
media=/mnt/t
uid=$(id -u liveuser)
rt=/run/user/$uid
dans_session() { runuser -u liveuser -- env XDG_RUNTIME_DIR=$rt DBUS_SESSION_BUS_ADDRESS=unix:path=$rt/bus "$@"; }
jalon() { echo "TESTLAB-JALON $1"; sleep "${2:-6}"; }
proc_pid() { pgrep -u liveuser -f "(^|/)$1( |\$)" | head -n1; }
env_de() { tr '\0' '\n' < "/proc/$1/environ" | sed -n "s/^$2=//p"; }

debut=$SECONDS
dans_session kwriteconfig6 --file kscreenlockerrc --group Daemon --key Autolock false 2>&1
sleep 5
echo '--- travaux systemd en attente ---'; systemctl list-jobs --no-pager 2>&1 | head -20
echo '--- unités en échec ---'; systemctl --failed --no-pager --plain 2>&1 | head -20
while (( SECONDS - debut < 420 )); do
  pgrep -x plasmashell >/dev/null && pgrep -x kwin_wayland >/dev/null && [ -S $rt/bus ] && break
  sleep 3
done
echo "attente_s=$((SECONDS-debut))"
sleep 20   # laisser les services de session se stabiliser
if [ -f $media/FORCER_ECHEC ]; then
  # Test négatif : l'échec doit être DÉTECTÉ par le pilote (job rouge + rapport).
  echo "forcer_echec=$(cat $media/FORCER_ECHEC)"
  dans_session systemctl --user stop plasma-plasmashell.service 2>&1
  pkill -u liveuser -f '(^|/)plasmashell( |$)'; sleep 3
fi
echo "os=$(. /etc/os-release; echo "$PRETTY_NAME")"
echo "noyau=$(uname -r)"
echo "selinux=$(getenforce 2>&1)"
sid=$(loginctl list-sessions --no-legend | awk '$3=="liveuser"{print $1; exit}')
echo "session_id=${sid:-aucune}"
[ -n "$sid" ] && for p in Type Class State Remote Desktop; do echo "session_$p=$(loginctl show-session "$sid" -p $p --value)"; done
for proc in plasmashell kwin_wayland xdg-desktop-portal xdg-desktop-portal-kde kded6 ksmserver Xwayland; do
  pid=$(proc_pid "$proc")
  if [ -n "$pid" ]; then
    maps=/proc/$pid/maps
    echo "proc_$proc=present pid=$pid qt_wayland_maps=$(grep -c 'libqwayland' $maps 2>/dev/null) qt_xcb_maps=$(grep -c 'libqxcb' $maps 2>/dev/null)"
  else
    echo "proc_$proc=absent"
  fi
done
pid=$(proc_pid plasmashell)
if [ -n "$pid" ]; then
  echo "plasmashell_XDG_SESSION_TYPE=$(env_de "$pid" XDG_SESSION_TYPE)"
  echo "plasmashell_WAYLAND_DISPLAY=$(env_de "$pid" WAYLAND_DISPLAY)"
  echo "plasmashell_DISPLAY=$(env_de "$pid" DISPLAY)"
fi
for nom in org.kde.KWin org.kde.plasmashell org.freedesktop.portal.Desktop org.freedesktop.impl.portal.desktop.kde org.kde.kded6 org.freedesktop.Notifications; do
  if dans_session busctl --user status "$nom" >/dev/null 2>&1; then echo "dbus_$nom=present"; else echo "dbus_$nom=absent"; fi
done
echo "plasma_workspace_rpm=$(rpm -q plasma-workspace 2>&1)"
echo "qt6_wayland_rpm=$(rpm -q qt6-qtwayland 2>&1)"
echo "kwin_version=$(kwin_wayland --version 2>&1 | head -n1)"
jalon session 4

set -euo pipefail
finish() { code=$?; echo "admin_exit=$code"; echo '=== TESTLAB-INVITE-FIN ==='; }
trap finish EXIT
test -r "$media/ADMIN_FIXTURE"
test -d "$media/repo"
echo "admin_reseau=$(ls /sys/class/net | paste -sd, -)"
test "$(ls /sys/class/net)" = lo
echo "rpm_sha256_media=$(sha256sum "$media"/repo/mirivue-kde-*.rpm | cut -d' ' -f1)"
if [ "$(findmnt -n -o FSTYPE --target /run)" = tmpfs ]; then mount -o remount,size=6G /run; fi
dnf -y --setopt=reposdir=/nonexistent --repofrompath=lab,file://"$media/repo" \
    --setopt=lab.gpgcheck=0 --setopt=install_weak_deps=False install "$media/repo/"*.rpm > /tmp/admin-dnf.log 2>&1 || { tail -n 80 /tmp/admin-dnf.log; exit 1; }
echo "mirivue_nevra=$(rpm -q --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' mirivue-kde)"
rpm -q kio-admin dolphin
# Distinct synthetic user owns the protected data; liveuser can see the
# parent entry but cannot read or traverse the protected directory.
useradd -M -s /sbin/nologin mirivue-admin-owner
base=/home/liveuser/mirivue-admin-fixture
dans_session mkdir -p "$base"/empty "$base"/visible
dans_session sh -c 'printf "%s" fixture > "$1/visible/visible.txt"' _ "$base"
foreign='/home/mirivue-admin-fixture #?%é'
mkdir -m 700 "$foreign"
printf 'synthetic data only\n' > "$foreign/protected.txt"
chown -R mirivue-admin-owner:mirivue-admin-owner "$foreign"
chmod 600 "$foreign/protected.txt"
test "$(stat -c %u "$foreign")" != "$uid"
test "$(stat -c %a "$foreign")" = 700
if dans_session test -r "$foreign"; then exit 1; fi
before=$(stat -c '%u:%g:%a' "$foreign" "$foreign/protected.txt")
hash=$(sha256sum "$foreign/protected.txt")
# Force a non-empty known synthetic password in the disconnected guest only.
# Do not install a permissive Polkit rule or bypass the actual prompt.
printf 'liveuser:mirivuefixture2027\n' | chpasswd
pkaction --action-id org.kde.kio.admin.commands --verbose
if pgrep -u liveuser -x plasma-welcome >/dev/null; then pkill -TERM -u liveuser -x plasma-welcome || true; fi
sleep 3
# The previous idle launch proved the native UI. Launch the interactive
# reader from the true graphical desktop; the ordinary runuser path in the
# serial getty created another logind session with no graphical Polkit agent.
helper=/usr/lib64/mirivue-kde/tools/mirivue-kio-open
test -x "$helper"
private="$base/private-xdg"
dans_session mkdir -m 700 -p "$private/cache" "$private/config" "$private/data"
log="$base/admin-reader.log"
cat >/tmp/mirivueadminreader <<'READER'
#!/bin/bash
set -u
base=/home/liveuser/mirivue-admin-fixture
[[ "$(id -u)" != 0 && "${XDG_SESSION_TYPE:-}" == wayland ]] || exit 2
unset DISPLAY XAUTHORITY
export QT_QPA_PLATFORM=wayland
export XDG_CACHE_HOME="$base/private-xdg/cache"
export XDG_CONFIG_HOME="$base/private-xdg/config"
export XDG_DATA_HOME="$base/private-xdg/data"
code=0
printf '%s' '/home/mirivue-admin-fixture #?%é' |
  /usr/lib64/mirivue-kde/tools/mirivue-kio-open --admin-read-only > "$base/admin-reader.log" 2>&1 || code=$?
echo "$code" > "$base/reader-exit"
exit "$code"
READER
chmod 755 /tmp/mirivueadminreader
echo 'TESTLAB-ATTENTE-LANCEMENT-LECTEUR'
reader_pid=''
for _ in {1..40}; do
    reader_pid=$(pgrep -u liveuser -f "^$helper --admin-read-only$" | head -n1 || true)
    [ -n "$reader_pid" ] && break
    sleep 1
done
test -n "$reader_pid" || { cat "$log"; exit 1; }
test "$(stat -c %u /proc/$reader_pid)" = "$uid"
cat "/proc/$reader_pid/cgroup"
if grep -Eq 'session-[0-9]+\.scope' "/proc/$reader_pid/cgroup" && ! grep -Fq "session-$sid.scope" "/proc/$reader_pid/cgroup"; then exit 1; fi
echo 'reader_desktop_launch=oui'
grep -q libqwayland /proc/$reader_pid/maps
if grep -q libqxcb.so /proc/$reader_pid/maps; then exit 1; fi
# Do not operate the reader before the real window has been captured.
windows() { dans_session python3 "$media/fenetres.py" 'Consultation administrative' 'Authentication' 'Authentification' 'PolicyKit' 'Polkit' 2>&1; }
reader_win=''
for _ in {1..30}; do
    reader_win=$(windows | grep '^TESTLAB-WIN ' | grep -F "pid=$reader_pid " | grep -F 'Consultation administrative' | head -n1 || true)
    [ -n "$reader_win" ] && break
    sleep 1
done
echo "$reader_win"
test -n "$reader_win" || { windows; cat "$log"; exit 1; }
echo 'reader_native_window=oui'
echo 'reader_nonroot=oui'
# Verify that no prompt is present throughout the idle observation period.
for _ in {1..7}; do
    auth=$(windows | grep '^TESTLAB-WIN ' | grep -Ei 'class=[^ ]*(polkit|authentication)' || true)
    test -z "$auth" || { echo "$auth"; exit 1; }
    sleep 1
done
code=0
dans_session pkcheck --action-id org.kde.kio.admin.commands --process "$reader_pid" || code=$?
case "$code" in 1|2) ;; *) echo "Unexpected authorization: $code"; exit 1;; esac
echo 'reader_idle_no_auth=oui'
jalon admin-reader-idle 5
# From the previous native idle screenshot, the first button lies at
# +87,+166 in the 742×490 frame. Use only a verified KWin geometry and
# capture a real button gesture; the host refuses changed layout.
geometry=$(windows | grep "^TESTLAB-GEOM pid=$reader_pid " | head -n1)
test -n "$geometry"
echo "$geometry"
echo 'TESTLAB-ATTENTE-LECTURE'
auth=''
for _ in {1..45}; do
    auth=$(windows | grep '^TESTLAB-WIN ' | grep -Ei 'class=[^ ]*(polkit|authentication)' | head -n1 || true)
    [ -n "$auth" ] && break
    sleep 1
done
if [ -z "$auth" ]; then
    windows; cat "$log"
    busctl --system list | grep -Ei 'kio.admin|PolicyKit' || true
    journalctl -b --no-pager -g 'kio-admin|org.kde.kio.admin|polkit|avc:.*denied' -n 100 || true
    exit 1
fi
echo "$auth"
echo 'reader_polkit=oui'
jalon admin-reader-polkit 3
echo 'TESTLAB-ATTENTE-REFUS-POLKIT'
for _ in {1..30}; do
    auth=$(windows | grep '^TESTLAB-WIN ' | grep -Ei 'class=[^ ]*(polkit|authentication)' | head -n1 || true)
    [ -z "$auth" ] && break
    sleep 1
done
test -z "$auth"
echo 'reader_cancelled=oui'
code=0
dans_session pkcheck --action-id org.kde.kio.admin.commands --process "$reader_pid" || code=$?
case "$code" in 1|2) ;; *) echo "Unexpected authorization: $code"; exit 1;; esac
echo 'reader_cancel_no_auth=oui'
jalon admin-reader-cancelled 5
geometry=$(windows | grep "^TESTLAB-GEOM pid=$reader_pid " | head -n1)
test -n "$geometry"
echo "$geometry"
echo 'TESTLAB-ATTENTE-FERMETURE-LECTEUR'
for _ in {1..30}; do [[ -s "$base/reader-exit" ]] && break; sleep 1; done
test "$(cat "$base/reader-exit")" = 0
test ! -e /proc/"$reader_pid"
echo 'reader_close_normal=oui'
cat "$log"
if grep -R -a -F -- "$foreign" "$private" 2>/dev/null; then echo 'Administrative path persisted'; exit 1; fi
echo 'reader_no_path_persisted=oui'
test "$(stat -c '%u:%g:%a' "$foreign" "$foreign/protected.txt")" = "$before"
test "$(sha256sum "$foreign/protected.txt")" = "$hash"
if dans_session test -r "$foreign"; then exit 1; fi
echo 'admin_fixture_unchanged=oui'
