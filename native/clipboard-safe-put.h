// SPDX-License-Identifier: MIT
// Native KIO storedPut in a private same-volume directory. Publish exactly one
// file with Linux atomic no-replace; never trust a separate existence check.
#pragma once

#include <QApplication>
#include <QBuffer>
#include <QClipboard>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFile>
#include <QFormLayout>
#include <QImage>
#include <QLineEdit>
#include <QMimeData>
#include <QMimeDatabase>
#include <QPointer>
#include <QThread>
#include <QTimer>
#include <QDir>
#include <QUuid>
#include <QUrl>
#include <QWidget>
#include <QStringList>
#include <QVariant>
#include <KIO/FileUndoManager>
#include <KIO/Global>
#include <KIO/Job>
#include <KIO/RenameDialog>
#include <KIO/StoredTransferJob>
#include <KJobWidgets>

#include <cerrno>
#include <fcntl.h>
#include <functional>
#include <linux/fs.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <utility>

namespace MirivueClipboard {

inline bool validLeaf(const QString &name)
{
    if (name.isEmpty() || name == "." || name == ".." || name.contains('/') || name.contains('\\'))
        return false;
    for (QChar ch : name) {
        if (ch.unicode() == 0 || ch.unicode() < 32)
            return false;
    }
    return true;
}

inline bool matchingInode(const struct stat &left, const struct stat &right)
{
    return left.st_dev == right.st_dev && left.st_ino == right.st_ino;
}

// A real KIO job driven by the atomic local publication primitive, so the
// native FileUndoManager records a Put only if publication actually succeeds.
// KIO releases older than 6.33 and unsupported filesystems may fall back to
// ordinary rename in KIO::rename. This job deliberately has no such fallback.
class AtomicPublishJob final : public KIO::Job
{
public:
    AtomicPublishJob(int sourceDirectory, int destinationDirectory, QByteArray name,
                     QByteArray directoryPath, qint64 expectedSize)
        : sourceFd(sourceDirectory), destinationFd(destinationDirectory),
          leaf(std::move(name)), destinationPath(std::move(directoryPath)), payloadSize(expectedSize)
    {}

    void start() override
    {
        auto *worker = QThread::create([this] {
            struct stat opened {}, current {};
            if (::fstat(destinationFd, &opened) != 0
                || ::stat(destinationPath.constData(), &current) != 0
                || !matchingInode(opened, current)) {
                errorNumber = ESTALE;
                return;
            }
            // Verify that the native Put produced a regular owner-owned
            // payload of the expected length; flush it before publication.
            const int payload = ::openat(sourceFd, "payload", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
            struct stat info {};
            if (payload < 0 || ::fstat(payload, &info) != 0 || !S_ISREG(info.st_mode)
                || info.st_uid != ::getuid() || info.st_size != payloadSize || ::fsync(payload) != 0) {
                if (payload >= 0) ::close(payload);
                errorNumber = EIO;
                return;
            }
            ::close(payload);
#ifdef SYS_renameat2
            if (::syscall(SYS_renameat2, sourceFd, "payload", destinationFd,
                          leaf.constData(), RENAME_NOREPLACE) != 0) {
                errorNumber = errno;
            } else {
                // Publication is already committed to the namespace. A
                // directory fsync failure cannot be turned into a retry.
                if (::fsync(destinationFd) != 0 || ::fsync(sourceFd) != 0)
                    qWarning("Clipboard publication succeeded, but filesystem directory sync failed");
            }
#else
            errorNumber = ENOSYS;
#endif
        });
        worker->setParent(this);
        QObject::connect(worker, &QThread::finished, this, [this, worker] {
            worker->wait();
            worker->deleteLater();
            if (errorNumber) {
                if (errorNumber == EEXIST)
                    setError(KIO::ERR_FILE_ALREADY_EXIST);
                else if (errorNumber == ENOSYS || errorNumber == EINVAL || errorNumber == EOPNOTSUPP)
                    setError(KIO::ERR_UNSUPPORTED_ACTION);
                else
                    setError(KIO::ERR_CANNOT_RENAME);
                setErrorText(QFile::decodeName(leaf));
            }
            emitResult();
        });
        worker->start();
    }

protected:
    bool doKill() override
    {
        // Once issued, this atomic syscall cannot truthfully be cancelled.
        // Leave the job alive until we know the actual outcome.
        return false;
    }

private:
    int sourceFd, destinationFd;
    QByteArray leaf, destinationPath;
    qint64 payloadSize;
    int errorNumber = 0;
};

class SafePut final : public QObject
{
public:
    using Completion = std::function<void(bool, bool, const QString &, const QUrl &)>;

    SafePut(QWidget *window, const QUrl &targetDirectory, Completion completion, QObject *parent)
        : QObject(parent), window(window), directory(targetDirectory), completion(std::move(completion))
    {}

    void start()
    {
        QTimer::singleShot(0, this, [this] { chooseContent(); });
    }

    void cancel()
    {
        cancelRequested = true;
        if (activeDialog)
            activeDialog->reject();
        if (activeJob)
            activeJob->kill(KJob::EmitResult);
    }

private:
    QPointer<QWidget> window;
    QUrl directory;
    Completion completion;
    QPointer<QDialog> activeDialog;
    QPointer<KJob> activeJob;
    bool cancelRequested = false;
    bool clipboardChanged = false;
    QByteArray content;
    qint64 expectedSize = 0;
    QString leafName, stageName, directoryPath;
    int destinationFd = -1;
    int stageFd = -1;
    bool stageReady = false;

    void chooseContent()
    {
        if (cancelRequested) {
            finish(false, true, {});
            return;
        }
        const QMimeData *mime = QApplication::clipboard()->mimeData();
        if (!directory.isLocalFile() || directory.toLocalFile().isEmpty() || !mime || mime->hasUrls()) {
            finish(false, false, QStringLiteral("Ce contenu ne peut pas être enregistré ici."));
            return;
        }
        QStringList formats;
        if (mime->hasText()) {
            formats << QStringLiteral("text/plain");
        } else {
            for (const QString &format : mime->formats()) {
                if (format.startsWith("application/x-kde-") || format.startsWith("application/x-qt-")
                    || format.startsWith("x-special/") || format == "text/uri-list")
                    continue;
                formats << format;
            }
            if (mime->hasImage() && !formats.contains("image/png"))
                formats << QStringLiteral("image/png");
        }
        formats.removeDuplicates();
        if (formats.isEmpty()) {
            finish(false, false, QStringLiteral("Aucune donnée exploitable dans le presse-papiers."));
            return;
        }
        QString name = QString::fromUtf8(mime->data("application/x-kde-suggestedfilename"));
        if (!validLeaf(name)) {
            const QString suffix = QMimeDatabase().mimeTypeForName(formats.first()).preferredSuffix();
            name = QStringLiteral("fichier collé");
            if (!suffix.isEmpty())
                name += "." + suffix;
        }
        QDialog dialog(window);
        dialog.setWindowTitle(QStringLiteral("Coller le contenu du presse-papiers"));
        QFormLayout layout(&dialog);
        QLineEdit filename(name, &dialog);
        layout.addRow(QStringLiteral("Nom du fichier :"), &filename);
        QComboBox format(&dialog);
        format.addItems(formats);
        if (formats.size() > 1)
            layout.addRow(QStringLiteral("Format :"), &format);
        else
            format.hide();
        QDialogButtonBox buttons(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, &dialog);
        layout.addRow(&buttons);
        QObject::connect(&buttons, &QDialogButtonBox::accepted, &dialog, &QDialog::accept);
        QObject::connect(&buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
        const auto connection = QObject::connect(QApplication::clipboard(), &QClipboard::dataChanged,
                                                  &dialog, [this, &dialog] { clipboardChanged = true; dialog.reject(); });
        activeDialog = &dialog;
        const int result = dialog.exec();
        activeDialog = nullptr;
        QObject::disconnect(connection);
        if (result != QDialog::Accepted || clipboardChanged || cancelRequested) {
            finish(false, true, {});
            return;
        }
        leafName = filename.text();
        if (!validLeaf(leafName)) {
            finish(false, false, QStringLiteral("Nom de fichier invalide."));
            return;
        }
        mime = QApplication::clipboard()->mimeData();
        if (!mime || mime->hasUrls()) {
            finish(false, true, {});
            return;
        }
        const QString selected = format.currentText();
        if (selected == "text/plain" && mime->hasText()) {
            content = mime->text().toUtf8();
        } else {
            content = mime->data(selected);
            if (content.isEmpty() && selected == "image/png" && mime->hasImage()) {
                const QImage image = qvariant_cast<QImage>(mime->imageData());
                QBuffer buffer(&content);
                if (buffer.open(QIODevice::WriteOnly))
                    image.save(&buffer, "PNG");
            }
        }
        if (content.isEmpty()) {
            finish(false, false, QStringLiteral("Le contenu sélectionné est vide."));
            return;
        }
        expectedSize = content.size();
        beginStage();
    }

    void beginStage()
    {
        directoryPath = directory.toLocalFile();
        stageName = QStringLiteral(".mirivue-presse-papiers-")
                  + QUuid::createUuid().toString(QUuid::Id128);
        const QByteArray directoryBytes = QFile::encodeName(directoryPath);
        const QByteArray stageBytes = stageName.toLatin1();
        auto *worker = QThread::create([this, directoryBytes, stageBytes] {
            destinationFd = ::open(directoryBytes.constData(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
            if (destinationFd < 0)
                return;
            if (::mkdirat(destinationFd, stageBytes.constData(), 0700) != 0)
                return;
            stageFd = ::openat(destinationFd, stageBytes.constData(),
                               O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
            struct stat stage {};
            if (stageFd >= 0 && ::fstat(stageFd, &stage) == 0
                && stage.st_uid == ::getuid() && (stage.st_mode & 0777) == 0700)
                stageReady = true;
        });
        worker->setParent(this);
        QObject::connect(worker, &QThread::finished, this, [this, worker] {
            worker->wait();
            worker->deleteLater();
            if (!stageReady || cancelRequested) {
                finish(false, cancelRequested, cancelRequested ? QString() :
                       QStringLiteral("Impossible de créer un dossier de préparation privé."));
                return;
            }
            writeStage();
        });
        worker->start();
    }

    void writeStage()
    {
        const QUrl url = QUrl::fromLocalFile(QDir(directoryPath).filePath(stageName + "/payload"));
        auto *job = KIO::storedPut(content, url, 0600, KIO::DefaultFlags);
        content.clear();
        activeJob = job;
        KJobWidgets::setWindow(job, window);
        QObject::connect(job, &KJob::result, this, [this](KJob *done) {
            activeJob = nullptr;
            if (done->error() || cancelRequested) {
                finish(false, cancelRequested || done->error() == KIO::ERR_USER_CANCELED,
                       done->error() ? done->errorString() : QString());
                return;
            }
            // The chosen destination might have appeared during the Put.
            // No existence check can authorize overwriting it.
            publish();
        });
    }

    QUrl finalUrl() const
    {
        return QUrl::fromLocalFile(QDir(directoryPath).filePath(leafName));
    }

    void publish()
    {
        if (cancelRequested) {
            finish(false, true, {});
            return;
        }
        const QUrl target = finalUrl();
        auto *job = new AtomicPublishJob(stageFd, destinationFd, QFile::encodeName(leafName),
                                         QFile::encodeName(directoryPath), expectedSize);
        activeJob = job;
        KIO::FileUndoManager::self()->recordJob(KIO::FileUndoManager::Put, {}, target, job);
        QObject::connect(job, &KJob::result, this, [this, target](KJob *done) {
            activeJob = nullptr;
            if (!done->error()) {
                // Publication is already complete even if cancel was pressed
                // while the indivisible syscall was running.
                finish(true, false, {}, target);
            } else if (done->error() == KIO::ERR_FILE_ALREADY_EXIST && !cancelRequested) {
                chooseAlternateName();
            } else {
                const QString error = done->error() == KIO::ERR_UNSUPPORTED_ACTION
                    ? QStringLiteral("Ce système de fichiers ne garantit pas la publication sans remplacement.")
                    : done->errorString();
                finish(false, cancelRequested, error);
            }
        });
        job->start();
    }

    void chooseAlternateName()
    {
        const QUrl target = finalUrl();
        KIO::RenameDialog dialog(window, QStringLiteral("Conserver les deux fichiers"),
                                 QUrl(QStringLiteral("clipboard:/")), target, KIO::RenameDialog_Options{});
        activeDialog = &dialog;
        const auto result = static_cast<KIO::RenameDialog_Result>(dialog.exec());
        activeDialog = nullptr;
        // An existing name must never be replaced, even if a dialog result
        // has been unexpectedly injected.
        if (result != KIO::Result_Rename || cancelRequested) {
            finish(false, true, {});
            return;
        }
        const QUrl alternate = dialog.newDestUrl();
        const QString name = alternate.fileName();
        if (!alternate.isLocalFile() || alternate.adjusted(QUrl::RemoveFilename | QUrl::StripTrailingSlash)
                != target.adjusted(QUrl::RemoveFilename | QUrl::StripTrailingSlash)
                || !validLeaf(name) || name == leafName) {
            finish(false, false, QStringLiteral("Nouveau nom invalide."));
            return;
        }
        leafName = name;
        publish(); // only after the user explicitly chose another name
    }

    void finish(bool ok, bool cancelled, const QString &error, const QUrl &item = {})
    {
        // Delete only the two known private payload names, via the held
        // directory descriptor. Never recursively delete a user directory,
        // and never touch paths recovered from another process.
        const QByteArray name = stageName.toLatin1();
        auto *worker = QThread::create([this, name] {
            if (stageReady && stageFd >= 0) {
                ::unlinkat(stageFd, "payload", 0);
                ::unlinkat(stageFd, "payload.part", 0);
                struct stat held {}, current {};
                if (destinationFd >= 0 && ::fstat(stageFd, &held) == 0
                    && ::fstatat(destinationFd, name.constData(), &current, AT_SYMLINK_NOFOLLOW) == 0
                    && matchingInode(held, current))
                    ::unlinkat(destinationFd, name.constData(), AT_REMOVEDIR);
            }
            if (stageFd >= 0) ::close(stageFd);
            if (destinationFd >= 0) ::close(destinationFd);
        });
        worker->setParent(this);
        QObject::connect(worker, &QThread::finished, this, [this, worker, ok, cancelled, error, item] {
            worker->wait();
            worker->deleteLater();
            completion(ok, cancelled, error, item);
        });
        worker->start();
    }
};

} // namespace MirivueClipboard
