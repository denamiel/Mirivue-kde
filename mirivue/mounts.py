"""Recognise Linux network mounts without probing the destination."""
import os
import re

_NETWORK = ('nfs', 'cifs', 'smb', 'sshfs', 'fuse', 'davfs', 'afp', '9p')


def network_filesystem(kind):
    return any(token in kind.lower() for token in _NETWORK)


def network_mount(path):
    # The kernel supplies mount paths directly. No stat, realpath or statvfs
    # on a potentially disconnected mount. Prefer the innermost matching mount.
    if not os.path.isabs(path):
        return False
    best, remote = -1, False
    try:
        with open('/proc/self/mountinfo', encoding='utf-8', errors='surrogateescape') as mounts:
            for line in mounts:
                left, sep, right = line.partition(' - ')
                if not sep:
                    continue
                mount = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), left.split()[4])
                if len(mount) >= best and (path == mount or path.startswith(mount.rstrip('/') + '/')):
                    best, remote = len(mount), network_filesystem(right.split()[0])
    except OSError:
        pass
    return remote
