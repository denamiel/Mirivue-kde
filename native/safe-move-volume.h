// SPDX-License-Identifier: MIT
#pragma once

#include <QFile>
#include <QFileInfo>
#include <QUrl>
#include <QList>
#include <QString>
#include <cerrno>
#include <optional>
#include <fcntl.h>
#include <unistd.h>
#include <linux/openat2.h>
#include <sys/syscall.h>
#include <sys/stat.h>

// For the provisional KIO move guard, a device number alone is insufficient:
// bind mounts can have identical st_dev but cannot be renamed across mounts.
// Use Linux's descriptor mount ID, with nonblocking cached path resolution.
// Unknown, remote, cold or unverified volumes are never treated as local moves.
struct MirivueMoveVolume
{
    QByteArray mount;
    dev_t device;
    bool operator==(const MirivueMoveVolume &other) const
    {
        return mount == other.mount && device == other.device;
    }
};

inline bool mirivueLocalMoveUrl(const QUrl &url)
{
    return url.isLocalFile() && url.isValid()
        && (url.host().isEmpty() || url.host() == QStringLiteral("localhost"))
        && QFileInfo(url.toLocalFile()).isAbsolute();
}

inline std::optional<MirivueMoveVolume> mirivueMoveVolume(const QString &path, bool noFollow, bool directory)
{
    struct open_how how {};
    how.flags = O_PATH | O_CLOEXEC | (noFollow ? O_NOFOLLOW : 0) | (directory ? O_DIRECTORY : 0);
    how.resolve = RESOLVE_CACHED;
    const int fd = static_cast<int>(syscall(SYS_openat2, AT_FDCWD, QFile::encodeName(path).constData(), &how, sizeof(how)));
    if (fd < 0)
        return std::nullopt;
    struct stat st {};
    QByteArray mountId;
    if (fstat(fd, &st) == 0) {
        QFile info(QStringLiteral("/proc/self/fdinfo/%1").arg(fd));
        if (info.open(QIODevice::ReadOnly)) {
            for (QByteArray line; !(line = info.readLine()).isEmpty();) {
                if (line.startsWith("mnt_id:")) {
                    mountId = line.mid(7).trimmed();
                    break;
                }
            }
        }
    }
    close(fd);
    if (mountId.isEmpty())
        return std::nullopt;
    QFile mounts(QStringLiteral("/proc/self/mountinfo"));
    if (!mounts.open(QIODevice::ReadOnly))
        return std::nullopt;
    const QByteArray prefix = mountId + ' ';
    for (QByteArray line; !(line = mounts.readLine()).isEmpty();) {
        if (!line.startsWith(prefix))
            continue;
        const auto separator = line.indexOf(" - ");
        if (separator < 0)
            return std::nullopt;
        const auto filesystem = line.mid(separator + 3).split(' ');
        const QByteArray kind = filesystem.value(0);
        // Ubuntu can mount a directly attached NTFS disk through ntfs-3g
        // (fuseblk) rather than the kernel's ntfs3 driver. Accept fuseblk
        // only with a real, visible block device as its backing source.
        // Generic FUSE, SSHFS and missing devices remain unverified.
        if (kind == "fuseblk") {
            const QByteArray backing = filesystem.value(1);
            struct stat deviceStat {};
            if (backing.startsWith("/dev/") && stat(backing.constData(), &deviceStat) == 0
                && S_ISBLK(deviceStat.st_mode))
                return MirivueMoveVolume{mountId, st.st_dev};
            return std::nullopt;
        }
        // Only locally managed filesystems for which rename is normally
        // meaningful. Network/FUSE/unrecognised backends need a copy.
        if (kind == "ext4" || kind == "ext3" || kind == "ext2" || kind == "xfs"
            || kind == "btrfs" || kind == "tmpfs" || kind == "overlay"
            || kind == "ntfs3" || kind == "vfat" || kind == "exfat"
            || kind == "f2fs" || kind == "zfs")
            return MirivueMoveVolume{mountId, st.st_dev};
        return std::nullopt;
    }
    return std::nullopt;
}

inline bool mirivueCanMoveOnSameVolume(const QList<QUrl> &sources, const QUrl &destination, bool named)
{
    if (sources.isEmpty() || !mirivueLocalMoveUrl(destination))
        return false;
    const QString target = named ? QFileInfo(destination.toLocalFile()).absolutePath()
                                 : destination.toLocalFile();
    const auto targetVolume = mirivueMoveVolume(target, false, true);
    if (!targetVolume)
        return false;
    for (const QUrl &source : sources) {
        if (!mirivueLocalMoveUrl(source))
            return false;
        // A selected symbolic link is moved as a link, never its target.
        const QFileInfo entry(source.toLocalFile());
        const auto parent = mirivueMoveVolume(entry.absolutePath(), false, true);
        const auto selected = mirivueMoveVolume(entry.absoluteFilePath(), true, false);
        if (!parent || !selected || !(*parent == *targetVolume) || !(*selected == *targetVolume))
            return false;
    }
    return true;
}

inline QString mirivueCopyRequiredMessage()
{
    return QStringLiteral("Déplacement non démarré : le même volume n’a pas pu être établi. Une copie conservera les sources.");
}
