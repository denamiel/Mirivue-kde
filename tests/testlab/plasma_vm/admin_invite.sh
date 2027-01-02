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

# Inspect the actual package-installed service and the session agent, without
# starting a privileged operation or changing any authorization rule.
echo '--- service KIO admin et agent installés ---'
rpm -ql kio-admin | grep -E 'kio-admin-helper|system-services|system.d|policy$'
cat /usr/share/dbus-1/system-services/org.kde.kio.admin.service
ls -lZ /usr/libexec/kf6/kio-admin-helper /usr/share/dbus-1/system-services/org.kde.kio.admin.service /usr/share/dbus-1/system.d/org.kde.kio.admin.conf
systemctl --no-pager status dbus-broker.service polkit.service || true
dans_session systemctl --user --no-pager status plasma-polkit-agent.service || true
loginctl list-sessions --no-pager
loginctl show-session "$sid" -p Type -p Active -p State -p Class -p Leader -p Scope
echo '--- activation D-Bus avant relecture ---'
busctl --system --activatable list | grep -F 'org.kde.kio.admin' || true
# Fedora Live installs the signed package after D-Bus is running. If the
# normal activation registration is absent, re-read only the existing
# distribution configuration. This neither bypasses nor grants Polkit.
if ! busctl --system --activatable list | grep -q '^org\.kde\.kio\.admin[[:space:]]'; then
    busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig
fi
echo '--- activation D-Bus après relecture ---'
busctl --system --activatable list | grep -F 'org.kde.kio.admin'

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
# runuser launched from the serial getty creates a *different* PAM/logind
# session (session-3.scope), while the graphical Polkit agent serves the
# desktop session. Prove the actual desktop launch via KRunner and QMP.
# No agent or authorization configuration is changed.
log="$base/admin-gui-fixture.log"
cat > /tmp/mirivueadminprobe <<'PROBE'
#!/bin/bash
set -u
base=/home/liveuser/mirivue-admin-fixture
[[ "$(id -u)" != 0 && "${XDG_SESSION_TYPE:-}" == wayland ]] || exit 2
unset DISPLAY XAUTHORITY
export QT_QPA_PLATFORM=wayland
export PYTHONPATH=/usr/lib64/mirivue-kde PATH=/usr/lib64/mirivue-kde/tools:/usr/bin:/bin
python3 /mnt/t/admin_gui_probe.py "$base" '/home/mirivue-admin-fixture #?%é' > "$base/admin-gui-fixture.log" 2>&1 &
probe=$!
echo "$probe" > "$base/probe-pid"
code=0
wait "$probe" || code=$?
echo "$code" > "$base/probe-exit"
exit "$code"
PROBE
chmod 755 /tmp/mirivueadminprobe
echo 'TESTLAB-ATTENTE-LANCEMENT-ADMIN'
for _ in {1..60}; do [[ -s "$base/probe-pid" ]] && break; sleep 1; done
test -s "$base/probe-pid"
probe=$(cat "$base/probe-pid")
test "$(ps -o uid= -p "$probe" | xargs)" = "$uid"
echo "admin_probe_pid=$probe"
cat "/proc/$probe/cgroup"
# Verify this is not the former serial getty/runuser session.
if grep -Eq 'session-[0-9]+\.scope' "/proc/$probe/cgroup" &&
   ! grep -Fq "session-$sid.scope" "/proc/$probe/cgroup"; then
    echo 'Probe launched outside the actual desktop session'; exit 1
fi
echo 'admin_desktop_launch=oui'
await_marker() {
    for i in {1..60}; do
        if grep -Fqx "$1" "$log"; then return 0; fi
        if ! kill -0 "$probe" 2>/dev/null; then cat "$log"; return 1; fi
        sleep 1
    done
    cat "$log"; return 1
}
await_marker ADMIN_DENIED_READY
echo 'admin_denied=oui'
echo 'admin_gui_unprivileged=oui'
jalon admin-denied 3
await_marker ADMIN_WARNING_NO_READY
jalon admin-warning 2
await_marker ADMIN_LOCAL_REFUSAL_OK
echo 'admin_warning_no=oui'
await_marker ADMIN_DOLPHIN_REQUESTED
windows() { dans_session python3 "$media/fenetres.py" 'Authentication' 'Authentification' 'PolicyKit' 'Polkit' 'Dolphin' 2>&1; }
auth=''
for _ in {1..45}; do
    auth=$(windows | grep '^TESTLAB-WIN ' | grep -Ei 'class=[^ ]*(polkit|authentication)' | head -n1 || true)
    [ -n "$auth" ] && break
    sleep 1
done
echo "$auth"
if [ -z "$auth" ]; then
    windows; cat "$log"
    echo '--- diagnostic KIO Admin / Polkit ---'
    busctl --system list | grep -Ei 'kio.admin|PolicyKit' || true
    journalctl -b --no-pager -u dbus-broker.service -u polkit.service -n 150 || true
    journalctl -b --no-pager -g 'kio-admin|org.kde.kio.admin|polkit|avc:.*denied' -n 180 || true
    dans_session journalctl --user -b --no-pager -g 'kio.admin|kio-admin|polkit|Dolphin|dolphin' -n 120 || true
    for p in $(pgrep -u liveuser -x dolphin || true); do
        echo "dolphin_pid=$p"; cat "/proc/$p/cgroup" || true
    done
    exit 1
fi
echo 'admin_polkit=oui'
jalon admin-polkit 3
echo 'TESTLAB-ATTENTE-REFUS-POLKIT'
for _ in {1..30}; do
    auth=$(windows | grep '^TESTLAB-WIN ' | grep -Ei 'class=[^ ]*(polkit|authentication)' | head -n1 || true)
    [ -z "$auth" ] && break
    sleep 1
done
test -z "$auth"
echo 'admin_cancelled=oui'
# Auth remains ungranted (pkcheck without --allow-user-interaction).
subject=$(pgrep -u liveuser -f "^python3 .*/admin_gui_probe.py " | head -n1)
test -n "$subject"
authcode=0
dans_session pkcheck --action-id org.kde.kio.admin.commands --process "$subject" || authcode=$?
echo "admin_pkcheck_code=$authcode"
case "$authcode" in 1|2) ;; *) echo 'Authorization absence not demonstrated'; exit 1;; esac
echo 'admin_authorization_not_granted=oui'
jalon admin-cancelled 4
# Signal the unprivileged probe after the real auth dialog has disappeared.
dans_session touch "$base/cancelled"
await_marker ADMIN_LOCAL_UNCHANGED_OK
for _ in {1..30}; do [[ -s "$base/probe-exit" ]] && break; sleep 1; done
test "$(cat "$base/probe-exit")" = 0
cat "$log"
echo 'admin_local_unchanged=oui'
test "$(stat -c '%u:%g:%a' "$foreign" "$foreign/protected.txt")" = "$before"
test "$(sha256sum "$foreign/protected.txt")" = "$hash"
if dans_session test -r "$foreign"; then exit 1; fi
echo 'admin_fixture_unchanged=oui'
