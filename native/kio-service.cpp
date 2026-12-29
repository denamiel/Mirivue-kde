// SPDX-License-Identifier: MIT
#include <QApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSocketNotifier>
#include <QUrl>
#include <QHash>
#include <QFile>
#include <QFileInfo>
#include <QTimer>

#include "safe-transfer-ui.h"
#include "safe-move-volume.h"
#include <KIO/CopyJob>
#include <KIO/Job>
#include <KIO/Global>
#include <KIO/DeleteJob>
#include <KIO/DeleteOrTrashJob>
#include <KIO/FileUndoManager>
#include <KIO/JobUiDelegateFactory>
#include <KIO/MkdirJob>
#include <KIO/RestoreJob>
#include <KIO/StatJob>
#include <QWidget>

#include <cerrno>
#include <fcntl.h>
#include <unistd.h>
#include <linux/openat2.h>
#include <sys/syscall.h>


static int openCachedPath(const QString &path)
{
    // RESOLVE_CACHED makes the kernel return EAGAIN if lookup needs I/O
    // or filesystem revalidation. In that case let the KIO worker proceed.
    struct open_how how {};
    how.flags = O_PATH | O_CLOEXEC;
    how.resolve = RESOLVE_CACHED;
    return static_cast<int>(syscall(SYS_openat2, AT_FDCWD, QFile::encodeName(path).constData(),
                                    &how, sizeof(how)));
}

static bool onReadOnlyFilesystem(const QUrl &destination)
{
    if (!destination.isLocalFile())
        return false;
    const QString path = destination.toLocalFile();
    int fd = openCachedPath(path);
    if (fd < 0 && errno == ENOENT)
        fd = openCachedPath(QFileInfo(path).path());
    if (fd < 0)
        return false;

    // Use the descriptor's mount ID to account for bind mounts and symlinks.
    // Read only kernel metadata here: statvfs() could wait on a disconnected NAS.
    QByteArray mountId;
    QFile descriptorInfo(QStringLiteral("/proc/self/fdinfo/%1").arg(fd));
    if (descriptorInfo.open(QIODevice::ReadOnly)) {
        for (QByteArray line; !(line = descriptorInfo.readLine()).isEmpty();) {
            if (line.startsWith("mnt_id:")) {
                mountId = line.mid(7).trimmed();
                break;
            }
        }
    }
    close(fd);
    if (mountId.isEmpty())
        return false;

    QFile mountInfo(QStringLiteral("/proc/self/mountinfo"));
    if (!mountInfo.open(QIODevice::ReadOnly))
        return false;
    const QByteArray prefix = mountId + ' ';
    for (QByteArray line; !(line = mountInfo.readLine()).isEmpty();) {
        if (line.startsWith(prefix)) {
            const auto fields = line.trimmed().split(' ');
            return fields.value(5).split(',').contains("ro")
                || fields.last().split(',').contains("ro");
        }
    }
    return false;
}

// DeleteOrTrashJob does not implement doKill(). Keep KDE's confirmation and
// undo recording, but propagate cancellation to its active subjob.
class CancellableDeleteOrTrashJob final : public KIO::DeleteOrTrashJob
{
public:
    using KIO::DeleteOrTrashJob::DeleteOrTrashJob;

protected:
    bool doKill() override
    {
        const auto active = subjobs();
        for (KJob *job : active) {
            if (!job->kill(KJob::Quietly))
                return false;
        }
        return true;
    }
};

// Resolve desktop forwarding URLs before any file is touched. One request
// owns its confirmation window, so cancelling it also destroys that dialog,
// without restarting the service or discarding earlier undo commands.
class FileRemovalJob final : public KCompositeJob
{
public:
    FileRemovalJob(const QList<QUrl> &urls, bool trash, QObject *parent)
        : KCompositeJob(parent), sources(urls), trashing(trash), dialogParent(new QWidget)
    {
        setCapabilities(KJob::Killable);
        QObject::connect(this, &KJob::finished, dialogParent, &QObject::deleteLater);
    }

    void start() override
    {
        QTimer::singleShot(0, this, [this] { advance(); });
    }

protected:
    bool doKill() override
    {
        const auto active = subjobs();
        for (KJob *job : active) {
            if (!job->kill(KJob::Quietly))
                return false;
        }
        stopped = true;
        return true;
    }

    void slotResult(KJob *job) override
    {
        removeSubjob(job);
        if (stopped)
            return;
        if (job->error()) {
            stopped = true;
            setError(job->error());
            setErrorText(job->errorString());
            emitResult();
            return;
        }
        if (auto *lookup = qobject_cast<KIO::StatJob *>(job)) {
            const QUrl local = lookup->mostLocalUrl();
            if (!local.isValid() || !local.isLocalFile() || local.path().isEmpty()) {
                stopped = true;
                setError(KIO::ERR_UNSUPPORTED_ACTION);
                setErrorText(QStringLiteral("Cet emplacement ne fournit pas de chemin local pour la Corbeille."));
                emitResult();
                return;
            }
            sources[nextSource - 1] = local;
            advance();
            return;
        }
        stopped = true;
        emitResult();
    }

private:
    QList<QUrl> sources;
    bool trashing;
    QWidget *dialogParent;
    qsizetype nextSource = 0;
    bool stopped = false;

    void advance()
    {
        if (stopped)
            return;
        while (trashing && nextSource < sources.size()) {
            const QUrl source = sources[nextSource++];
            if (source.scheme() != QStringLiteral("desktop"))
                continue;
            auto *lookup = KIO::mostLocalUrl(source, KIO::HideProgressInfo);
            lookup->setUiDelegate(nullptr);
            addSubjob(lookup);
            return;
        }
        auto *job = new CancellableDeleteOrTrashJob(
            sources, trashing ? KIO::AskUserActionInterface::Trash : KIO::AskUserActionInterface::Delete,
            KIO::AskUserActionInterface::DefaultConfirmation, dialogParent);
        job->setUiDelegate(KIO::createDefaultJobUiDelegate(KJobUiDelegate::AutoHandlingEnabled, dialogParent));
        addSubjob(job);
        QObject::connect(job, &KJob::percentChanged, this, [this](KJob *, unsigned long value) { setPercent(value); });
        job->start();
    }
};

// The public completion signal is emitted after both success and failure.
 // Record errors and declined confirmations through the public UiInterface;
 // a successful FileUndoManager command is pushed to the opposite stack.
class ServiceUndoUi final : public KIO::FileUndoManager::UiInterface
{
public:
    QString error;
    bool cancelled = false;

    void jobError(KIO::Job *job) override
    {
        error = job->errorString();
        if (error.isEmpty())
            error = QStringLiteral("L’opération KIO n’a pas abouti.");
        cancelled = job->error() == KJob::KilledJobError || job->error() == KIO::ERR_USER_CANCELED;
        // The requesting Mirivue window shows this error once.
    }

    bool copiedFileWasModified(const QUrl &src, const QUrl &dest,
                              const QDateTime &srcTime, const QDateTime &destTime) override
    {
        const bool accepted = KIO::FileUndoManager::UiInterface::copiedFileWasModified(src, dest, srcTime, destTime);
        if (!accepted)
            cancelled = true;
        return accepted;
    }
};

class KioService final : public QObject
{
public:
    explicit KioService(QApplication &application, const QString &inputPath, const QString &outputPath)
        : QObject(&application)
        , app(application)
        , inputFd(::open(inputPath.toLocal8Bit().constData(), O_RDWR | O_NONBLOCK | O_CLOEXEC))
        , outputFd(::open(outputPath.toLocal8Bit().constData(), O_RDWR | O_NONBLOCK | O_CLOEXEC))
        , input(inputFd, QSocketNotifier::Read, this)
        , undo(KIO::FileUndoManager::self())
    {
        if (inputFd < 0 || outputFd < 0) {
            fprintf(stderr, "KIO service pipe unavailable.\n");
            app.exit(2);
            return;
        }
        historyUi = new ServiceUndoUi;
        undo->setUiInterface(historyUi);
        QObject::connect(&input, &QSocketNotifier::activated, this, [this] { readInput(); });
        QObject::connect(undo, &KIO::FileUndoManager::undoAvailable, this, [this] { emitState(); });
        QObject::connect(undo, &KIO::FileUndoManager::undoTextChanged, this, [this] {
            if (!historyRequestId.isEmpty() && historyRedo)
                historyRecorded = true;
            emitState();
        });
        QObject::connect(undo, &KIO::FileUndoManager::redoAvailable, this, [this] { emitState(); });
        QObject::connect(undo, &KIO::FileUndoManager::redoTextChanged, this, [this] {
            if (!historyRequestId.isEmpty() && !historyRedo)
                historyRecorded = true;
            emitState();
        });
        QObject::connect(undo, &KIO::FileUndoManager::undoJobFinished, this, [this] {
            if (!historyRequestId.isEmpty()) {
                QJsonObject result;
                result.insert("event", "complete");
                result.insert("id", historyRequestId);
                const bool ok = historyRecorded && historyUi->error.isEmpty() && !historyUi->cancelled;
                result.insert("ok", ok);
                result.insert("history_consumed", true);
                if (!ok) {
                    result.insert("cancelled", historyUi->cancelled || historyUi->error.isEmpty());
                    result.insert("error", historyUi->error);
                }
                result.insert("undo_available", undo->isUndoAvailable());
                result.insert("undo_text", undo->undoText());
                result.insert("redo_available", undo->isRedoAvailable());
                result.insert("redo_text", undo->redoText());
                write(result);
                historyRequestId.clear();
            }
            emitState();
        });
    }

    bool ready() const { return inputFd >= 0 && outputFd >= 0; }

private:
    QApplication &app;
    int inputFd;
    int outputFd;
    QSocketNotifier input;
    KIO::FileUndoManager *undo;
    QByteArray buffer;
    QHash<QString, KJob *> jobs;
    QString historyRequestId;
    bool historyRedo = false;
    bool historyRecorded = false;
    ServiceUndoUi *historyUi = nullptr; // owned by FileUndoManager
    QString shutdownRequestId;

    static QUrl url(const QJsonValue &value)
    {
        // Requests carry complete URLs produced by Mirivue, not user input.
        // QUrl::fromUserInput() trims whitespace and would act on another
        // file when a name ends with a space (C1).
        return QUrl(value.toString(), QUrl::TolerantMode);
    }

    void write(const QJsonObject &object)
    {
        if (outputFd < 0)
            return;
        const QByteArray line = QJsonDocument(object).toJson(QJsonDocument::Compact) + '\n';
        qsizetype offset = 0;
        while (offset < line.size()) {
            const ssize_t count = ::write(outputFd, line.constData() + offset, static_cast<size_t>(line.size() - offset));
            if (count < 0 && errno == EINTR)
                continue;
            if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                QCoreApplication::processEvents(QEventLoop::AllEvents, 5);
                continue;
            }
            if (count <= 0)
                return;
            offset += static_cast<qsizetype>(count);
        }
    }

    void emitState()
    {
        QJsonObject state;
        state.insert("event", "state");
        state.insert("undo_available", undo->isUndoAvailable());
        state.insert("undo_text", undo->undoText());
        state.insert("redo_available", undo->isRedoAvailable());
        state.insert("redo_text", undo->redoText());
        write(state);
    }

    void complete(const QString &id, KJob *job)
    {
        jobs.remove(id);
        QJsonObject result;
        result.insert("event", "complete");
        result.insert("id", id);
        const bool partial = mirivueTransferPartial(job);
        // Leave KIO's native job and undo record intact; only the exported
        // outcome is incomplete. In particular, never authorize follow-up
        // disposal of an archive after a user skipped one of its members.
        result.insert("ok", !job->error() && !partial);
        result.insert("partial", partial);
        result.insert("cancelled", job->error() == KJob::KilledJobError || job->error() == KIO::ERR_USER_CANCELED);
        if (partial)
            result.insert("error", mirivueIncompleteTransferMessage());
        else if (job->error() == KIO::ERR_USER_CANCELED)
            result.insert("error", "Transfert annulé.");
        else if (job->error())
            // For KIO jobs errorText() is only the error argument (often a
            // bare URL); errorString() is the complete message. Keep an empty
            // text empty: Mirivue recognises a cancelled conflict by it.
            result.insert("error", job->errorText().isEmpty() ? QString() : job->errorString());
        result.insert("undo_available", undo->isUndoAvailable());
        result.insert("undo_text", undo->undoText());
        result.insert("redo_available", undo->isRedoAvailable());
        result.insert("redo_text", undo->redoText());
        write(result);
        // FileUndoManager finishes recording from its own result handler. Let
        // that handler run before reporting the state back to Mirivue.
        QTimer::singleShot(0, this, [this] { emitState(); });
        job->deleteLater();
        if (jobs.isEmpty() && !shutdownRequestId.isEmpty()) {
            write({{"event", "complete"}, {"id", shutdownRequestId}, {"ok", true}});
            app.quit();
        }
    }

    void startJob(const QJsonObject &request)
    {
        const QString id = request.value("id").toString();
        const QString command = request.value("command").toString();
        const bool trashing = command == "trash";
        const bool destinationless = trashing || command == "restore" || command == "delete";
        const QUrl destination = trashing ? QUrl(QStringLiteral("trash:/")) : url(request.value("destination"));
        if (id.isEmpty() || jobs.contains(id) || (!destinationless && (!destination.isValid() || destination.scheme().isEmpty()))) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false}, {"error", "Requête KIO invalide."}});
            return;
        }

        // A read-only mount cannot be made writable by a KIO authorization prompt.
        if (!destinationless && onReadOnlyFilesystem(destination)) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false},
                   {"error", "Le système de fichiers de destination est en lecture seule."}});
            return;
        }

        if (command == "mkdir") {
            auto *job = KIO::mkdir(destination);
            job->setUiDelegate(KIO::createDefaultJobUiDelegate(KJobUiDelegate::AutoHandlingEnabled, nullptr));
            jobs.insert(id, job);
            undo->recordJob(KIO::FileUndoManager::Mkdir, {}, destination, job);
            QObject::connect(job, &KJob::result, this, [this, id](KJob *done) { complete(id, done); });
            return;
        }

        if (command != "copy" && command != "move" && command != "copyas" && command != "moveas" && command != "link" && command != "trash" && command != "restore" && command != "delete") {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false}, {"error", "Commande KIO inconnue."}});
            return;
        }
        QList<QUrl> sources;
        bool invalidSource = false;
        for (const QJsonValue &value : request.value("sources").toArray()) {
            const QUrl source = url(value);
            if (source.isValid() && !source.scheme().isEmpty())
                sources.append(source);
            else
                invalidSource = true;
        }
        // All or nothing: never operate on a silently reduced selection.
        if (invalidSource) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false}, {"error", "Requête KIO invalide : une source n'est pas une URL complète."}});
            return;
        }
        if (sources.isEmpty()) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false}, {"error", "Aucune source KIO valide."}});
            return;
        }
        if ((command == "copyas" || command == "moveas") && sources.size() != 1) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false}, {"error", "Un seul élément est attendu pour ce nom de destination."}});
            return;
        }
        if ((command == "move" || command == "moveas")
            && !mirivueCanMoveOnSameVolume(sources, destination, command == "moveas")) {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"started", false},
                   {"requires_copy", true}, {"error", mirivueCopyRequiredMessage()}});
            return;
        }
        KJob *job = nullptr;
        if (command == "trash")
            job = new FileRemovalJob(sources, true, this);
        else if (command == "restore")
            job = KIO::restoreFromTrash(sources);
        else if (command == "delete")
            job = new FileRemovalJob(sources, false, this);
        else if (command == "link")
            job = KIO::link(sources, destination);
        else if (command == "copyas")
            job = KIO::copyAs(sources.first(), destination);
        else if (command == "moveas")
            job = KIO::moveAs(sources.first(), destination);
        else if (command == "move")
            job = KIO::move(sources, destination);
        else
            job = KIO::copy(sources, destination);
        // Keep the native KDE conflict dialog but fail closed on replacement:
        // KIO can discard the prior destination after mid-copy disk exhaustion.
        job->setUiDelegate(new MirivueSafeTransferDelegate);
        jobs.insert(id, job);
        if (command == "copy" || command == "copyas")
            undo->recordCopyJob(static_cast<KIO::CopyJob *>(job));
        else if (command == "link")
            undo->recordJob(KIO::FileUndoManager::Link, sources, destination, static_cast<KIO::CopyJob *>(job));
        else if (command == "move" || command == "moveas")
            undo->recordJob(KIO::FileUndoManager::Move, sources, destination, static_cast<KIO::CopyJob *>(job));
        QObject::connect(job, &KJob::percentChanged, this, [this, id](KJob *, unsigned long percent) {
            write({{"event", "progress"}, {"id", id}, {"value", static_cast<qint64>(percent)}});
        });
        QObject::connect(job, &KJob::result, this, [this, id](KJob *done) { complete(id, done); });
        if (command == "trash" || command == "delete")
            job->start();
    }

    void handle(const QJsonObject &request)
    {
        const QString command = request.value("command").toString();
        const QString id = request.value("id").toString();
        if (command == "copy" || command == "move" || command == "copyas" || command == "moveas" || command == "link" || command == "trash" || command == "restore" || command == "delete" || command == "mkdir") {
            startJob(request);
        } else if (command == "cancel") {
            const QString target = request.value("target").toString();
            if (KJob *job = jobs.value(target, nullptr))
                job->kill(KJob::EmitResult);
        } else if (command == "state") {
            emitState();
            write({{"event", "complete"}, {"id", id}, {"ok", true}});
        } else if (command == "undo" || command == "redo") {
            const bool redo = command == "redo";
            if (redo ? !undo->isRedoAvailable() : !undo->isUndoAvailable()) {
                write({{"event", "complete"}, {"id", id}, {"ok", false}, {"error", redo ? "Aucune opération KIO ne peut être rétablie." : "Aucune opération KIO ne peut être annulée."}});
                return;
            }
            if (!historyRequestId.isEmpty() || !jobs.isEmpty()) {
                write({{"event", "complete"}, {"id", id}, {"ok", false}, {"error", "Une opération de fichiers est déjà en cours."}});
                return;
            }
            historyRedo = redo;
            historyRecorded = false;
            historyUi->error.clear();
            historyUi->cancelled = false;
            historyRequestId = id;
            redo ? undo->redo() : undo->undo();
        } else if (command == "shutdown") {
            shutdownRequestId = id;
            if (jobs.isEmpty()) {
                write({{"event", "complete"}, {"id", id}, {"ok", true}});
                app.quit();
            } else {
                const auto activeJobs = jobs.values();
                for (KJob *job : activeJobs)
                    job->kill(KJob::EmitResult);
            }
        } else {
            write({{"event", "complete"}, {"id", id}, {"ok", false}, {"error", "Commande de service inconnue."}});
        }
    }

    void readInput()
    {
        if (inputFd < 0)
            return;
        while (true) {
            char chunk[8192];
            const ssize_t count = ::read(inputFd, chunk, sizeof(chunk));
            if (count < 0 && errno == EINTR)
                continue;
            if (count <= 0)
                break;
            buffer.append(chunk, static_cast<qsizetype>(count));
            if (count < static_cast<ssize_t>(sizeof(chunk)))
                break;
        }
        while (true) {
            const qsizetype newline = buffer.indexOf('\n');
            if (newline < 0)
                break;
            const QByteArray line = buffer.left(newline);
            buffer.remove(0, newline + 1);
            const QJsonDocument document = QJsonDocument::fromJson(line);
            if (document.isObject())
                handle(document.object());
        }
    }
};

int main(int argc, char **argv)
{
    if (argc != 4 || QByteArray(argv[1]) != "--service")
        return 2;
    QApplication app(argc, argv);
    app.setApplicationName("Mirivue KIO service");
    QGuiApplication::setDesktopFileName(QStringLiteral("org.pdenams.Mirivue.Qt"));
    app.setQuitOnLastWindowClosed(false);
    QCoreApplication::setQuitLockEnabled(false);
    KioService service(app, QString::fromLocal8Bit(argv[2]), QString::fromLocal8Bit(argv[3]));
    if (!service.ready())
        return 2;
    return app.exec();
}
