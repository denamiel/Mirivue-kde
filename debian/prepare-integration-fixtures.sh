#!/usr/bin/env bash
set -euo pipefail
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ntfs-3g samba
for fs in EXT4 NTFS; do
  dir="/media/validation/MIRIVUE_$fs"
  sudo install -d "$dir"
  disk="/dev/disk/by-label/MIRIVUE_$fs"
  mounted_at=$(findmnt --noheadings --output TARGET --source "$(readlink -f "$disk")" || true)
  if [[ "$mounted_at" == "$dir" ]]; then
    if [[ "$fs" == EXT4 ]]; then sudo chown "$(id -u):$(id -g)" "$dir"; fi
    continue
  fi
  if [[ -n "$mounted_at" ]]; then sudo umount "$disk"; fi
  if [[ "$fs" == NTFS ]]; then
    sudo mount -t ntfs-3g -o "uid=$(id -u),gid=$(id -g),umask=022" "$disk" "$dir"
  else
    sudo mount -t ext4 "$disk" "$dir"
    sudo chown "$(id -u):$(id -g)" "$dir"
  fi
done
df -T /media/validation/MIRIVUE_*
mkdir -p "$HOME/validation-ssh" /tmp/validation-smb
printf 'sftp-fixture\n' > "$HOME/validation-ssh/exemple.txt"
printf 'smb-fixture\n' > /tmp/validation-smb/exemple.txt
# Real recursive KIO fixtures on the isolated loopback servers.
for root in "$HOME/validation-ssh" /tmp/validation-smb; do
  mkdir -p "$root/recherche-kio/visible" "$root/recherche-kio/.private"
  printf 'abcde' > "$root/recherche-kio/visible/match-é%.txt"
  printf 'xyz' > "$root/recherche-kio/.private/match-secret.txt"
  printf '1234567' > "$root/recherche-kio/match-racine.txt"
done
printf 'xx' > "$HOME/validation-ssh/recherche-kio/visible/match-espace "
ln -s visible "$HOME/validation-ssh/recherche-kio/lien"
mkdir -p "$HOME/validation-ssh/inaccessible-kio/interdit"
printf 'abc' > "$HOME/validation-ssh/inaccessible-kio/match-accessible.txt"
printf 'inaccessible' > "$HOME/validation-ssh/inaccessible-kio/interdit/match-interdit.txt"
chmod 000 "$HOME/validation-ssh/inaccessible-kio/interdit"
ssh-keygen -q -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519"
cat "$HOME/.ssh/id_ed25519.pub" >> "$HOME/.ssh/authorized_keys"
ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new validation@127.0.0.1 true
sudo tee /etc/samba/smb.conf >/dev/null <<'SAMBA'
[global]
interfaces = lo
bind interfaces only = yes
map to guest = Bad User
[mirivue]
path = /tmp/validation-smb
guest ok = yes
read only = yes
SAMBA
sudo systemctl restart smbd
