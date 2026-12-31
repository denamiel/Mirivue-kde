#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run only in disposable CI containers, after building the exact candidate.
set -euo pipefail
mode=${1:?format rpm, arch or deb}
candidate=$(realpath "${2:?candidate package}")
[[ -f "$candidate" ]]
work=$(mktemp -d /tmp/mirivue-migration-XXXXXX)
trap 'rm -rf -- "$work"' EXIT
export QT_QPA_PLATFORM=offscreen
export HOME="$work/home" XDG_CONFIG_HOME="$work/config" XDG_DATA_HOME="$work/data"
export XDG_STATE_HOME="$work/state" XDG_CACHE_HOME="$work/cache" XDG_RUNTIME_DIR="$work/runtime"
mkdir -p "$HOME" "$XDG_CONFIG_HOME/pdenams" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME"
mkdir -m 700 "$XDG_RUNTIME_DIR"
printf '[General]\nstable-audit=preserver\n' > "$XDG_CONFIG_HOME/pdenams/Mirivue.conf"
printf 'données utilisateur de test\n' > "$HOME/temoin.txt"
sha256sum "$HOME/temoin.txt" > "$work/temoin.sha256"
fetch_pinned() {
    curl --fail --location --retry 2 --max-time 120 "$1" -o "$3"
    printf '%s  %s\n' "$2" "$3" | sha256sum -c -
}
verify_state() {
    mirivue-kde --version
    dbus-run-session -- timeout 45 mirivue-kde --smoke-test
    sha256sum -c "$work/temoin.sha256"
    grep -Fxq 'stable-audit=preserver' "$XDG_CONFIG_HOME/pdenams/Mirivue.conf"
}
verify_installed() {
    case "$mode" in
      rpm) actual=$(rpm -q --qf '%{VERSION}-%{RELEASE}.%{ARCH}' mirivue-kde) ;;
      arch) actual=$(pacman -Q mirivue-kde | awk '{print $2}') ;;
      deb) actual=$(dpkg-query -W -f='${Version}' mirivue-kde) ;;
    esac
    test "$actual" = "$1"
    verify_state
    printf 'MIRIVUE_MIGRATION_OK %s %s\n' "$mode" "$actual"
}
install_package() {
    case "$mode" in
      rpm) dnf -y install "$1" ;;
      arch) pacman --noconfirm -U "$1" ;;
      deb) apt-get -y --allow-downgrades install "$1" ;;
    esac
}
rpm_baseline() {
    local project=$1 expected=$2
    local repo="copr:copr.fedorainfracloud.org:pdenams:$project"
    local key_url="https://download.copr.fedorainfracloud.org/results/pdenams/$project/pubkey.gpg"
    dnf -y copr enable "pdenams/$project"
    curl --fail --location --retry 2 --max-time 60 "$key_url" -o "$work/$project.gpg"
    mkdir -p "$work/$project-keydb"
    rpmkeys --dbpath "$work/$project-keydb" --import "$work/$project.gpg"
    mkdir -p "$work/$project"
    dnf --repo="$repo" repoquery --queryformat '%{name}-%{version}-%{release}.%{arch}' "mirivue-kde-$expected" |
      grep -Fx "mirivue-kde-$expected"
    dnf --repo="$repo" download --destdir="$work/$project" "mirivue-kde-$expected"
    local package="$work/$project/mirivue-kde-$expected.rpm"
    test -f "$package"
    test "$(rpm -qp --qf '%{VERSION}-%{RELEASE}.%{ARCH}' "$package")" = "$expected"
    rpmkeys --dbpath "$work/$project-keydb" -Kv "$package" | tee "$work/$project.signature"
    grep -Ei 'signature.*: OK' "$work/$project.signature"
    # Disable source repository before installing exact local package to avoid
    # a newer build silently replacing the intended baseline.
    dnf -y copr disable "pdenams/$project"
    baseline="$package"
}
run_cycle() {
    local baseline=$1 old_version=$2 new_version=$3
    for phase in baseline candidate rollback reinstall; do
        case "$phase" in
          baseline|rollback) package="$baseline"; expected="$old_version" ;;
          candidate|reinstall) package="$candidate"; expected="$new_version" ;;
        esac
        if [[ "$mode" == rpm && "$phase" =~ ^(baseline|rollback)$ ]]; then
            dnf -y downgrade "$package"
        elif [[ "$mode" == rpm ]]; then
            dnf -y upgrade "$package"
        else
            install_package "$package"
        fi
        verify_installed "$expected"
        echo "cycle $old_version -> $new_version: $phase OK"
    done
}
case "$mode" in
  rpm)
    new_version=$(rpm -qp --qf '%{VERSION}-%{RELEASE}.%{ARCH}' "$candidate")
    test "$new_version" = 1.3.0-1.fc45.x86_64
    for project in Mirivue-kde Mirivue-kde-testing; do
        case "$project" in
          Mirivue-kde) old_version=1.2.1-1.fc45.x86_64 ;;
          Mirivue-kde-testing) old_version=1.3.0-0.3.rc3.fc45.x86_64 ;;
        esac
        rpm_baseline "$project" "$old_version"
        run_cycle "$baseline" "$old_version" "$new_version"
    done
    ;;
  arch)
    new_version=$(pacman -Qp "$candidate" | awk '{print $2}')
    test "$new_version" = 1.3.0-1
    old_version=1.2.1-1
    baseline="$work/mirivue-kde-1.2.1-1-x86_64.pkg.tar.zst"
    fetch_pinned 'https://github.com/denamiel/Mirivue-kde/releases/download/v1.2.1/mirivue-kde-1.2.1-1-x86_64.pkg.tar.zst' \
        193ca38ef63a4cb8578773f90bfd3490fed5a9c59961b90d1098b60c0258024c "$baseline"
    test "$(pacman -Qp "$baseline" | awk '{print $2}')" = "$old_version"
    test "$(vercmp "$new_version" "$old_version")" -gt 0
    run_cycle "$baseline" "$old_version" "$new_version"
    ;;
  deb)
    new_version=$(dpkg-deb -f "$candidate" Version)
    test "$new_version" = 1.3.0-1
    old_version=1.2.1-1
    baseline="$work/mirivue-kde_1.2.1-1_amd64.deb"
    fetch_pinned 'https://github.com/denamiel/Mirivue-kde/releases/download/kubuntu-26.04-deb-v1.2.1-1/mirivue-kde_1.2.1-1_amd64.deb' \
        465da3e4080bf9bed9484a12beb7142c1b042d010ca348d706a92af4e2bcbd1b "$baseline"
    test "$(dpkg-deb -f "$baseline" Version)" = "$old_version"
    dpkg --compare-versions "$new_version" gt "$old_version"
    run_cycle "$baseline" "$old_version" "$new_version"
    ;;
  *) exit 2 ;;
esac
