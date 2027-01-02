// SPDX-License-Identifier: MIT
#include "location-url.h"
#include <QCoreApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QUrl>
#include <KCoreDirLister>
#include <KDirWatch>
#include <KIO/Job>
#include <KIO/Global>
#include <KIO/ListJob>
#include <QFile>
#include <QTextStream>
#include <QSet>
#include <fcntl.h>
#include <memory>

#include <QSocketNotifier>
#include <QHash>
#include <QTimer>
#include <QFileSystemWatcher>
#include <unistd.h>

static QJsonObject serializeItem(const KFileItem &item)
{
    const auto entry = item.entry();
    return QJsonObject{
        {"name", item.text()}, {"realName", item.name()}, {"url", item.url().toString()},
        {"hidden", item.isHidden()}, {"directory", item.isDir()},
        {"link", item.isLink()}, {"sizeKnown", entry.contains(KIO::UDSEntry::UDS_SIZE)},
        {"size", static_cast<qint64>(item.size())},
        {"device", QString::number(entry.numberValue(KIO::UDSEntry::UDS_DEVICE_ID, 0))},
        {"inode", QString::number(entry.numberValue(KIO::UDSEntry::UDS_INODE, 0))},
        {"modified", static_cast<qint64>(entry.numberValue(KIO::UDSEntry::UDS_MODIFICATION_TIME))},
        {"accessed", static_cast<qint64>(entry.numberValue(KIO::UDSEntry::UDS_ACCESS_TIME))},
        {"localPath", entry.stringValue(KIO::UDSEntry::UDS_LOCAL_PATH)},
        {"originalPath", entry.stringValue(KIO::UDSEntry::UDS_EXTRA)},
        {"deleted", entry.stringValue(KIO::UDSEntry::UDS_EXTRA + 1)},
        {"mime", entry.stringValue(KIO::UDSEntry::UDS_MIME_TYPE)}
    };
}

static FILE *protocol = stdout;

static void sendEvent(const QString &id, const QString &event, const QJsonArray &entries = {}, const QString &error = {}, bool accessDenied = false)
{
    const QJsonObject message{{"id", id}, {"event", event}, {"entries", entries}, {"error", error}, {"accessDenied", accessDenied}};
    const auto bytes = QJsonDocument(message).toJson(QJsonDocument::Compact);
    fprintf(protocol, "%s\n", bytes.constData());
    fflush(protocol);
}

// One process shares the KIO cache and workers. A request remains subscribed
// after completion only when its pane needs directory notifications.
class Inventory : public QObject
{
    QHash<QString, KCoreDirLister *> active;

    QHash<QString, KIO::ListJob *> snapshots;

    void release(const QString &id)
    {
        if (auto *job = snapshots.take(id)) {
            job->disconnect(this);
            job->kill();
        }
        if (auto *lister = active.take(id)) {
            lister->disconnect(this);
            lister->deleteLater();
        }
    }

    void announceWatchReady(const QString &id)
    {
        auto *lister = active.value(id, nullptr);
        if (!lister || !lister->property("guardElapsed").toBool() ||
            !lister->property("listed").toBool() || snapshots.contains(id) ||
            lister->property("watchReady").toBool()) return;
        const auto folder = QFileInfo(lister->url().toLocalFile()).canonicalFilePath();
        if (folder.isEmpty() || !KDirWatch::self()->contains(folder)) return;
        lister->setProperty("watchReady", true);
        // Reconcile changes that may precede the initial KIO baseline before
        // asking the GUI to retire its redundant directory watcher.
        sendEvent(id, "changed");
        sendEvent(id, "watch-ready");
    }

    // A cached completed() can precede a pending update shared with a
    // different lister. Read an independent, streaming snapshot in this case.
    void snapshot(const QString &id, const QUrl &url)
    {
        auto *job = KIO::listDir(url, KIO::HideProgressInfo, KIO::ListJob::ListFlag::IncludeHidden);
        snapshots.insert(id, job);
        QSet<QString> hidden;
        if (url.isLocalFile()) {
            QFile file(QDir(url.toLocalFile()).filePath(".hidden"));
            if (QFileInfo(file).isFile() && file.open(QIODevice::ReadOnly | QIODevice::Text)) {
                QTextStream lines(&file);
                while (!lines.atEnd()) hidden.insert(lines.readLine());
            }
        }
        connect(job, &KIO::ListJob::entries, this, [=](KIO::Job *, const KIO::UDSEntryList &entries) {
            QJsonArray batch;
            for (const auto &entry : entries) {
                const auto name = entry.stringValue(KIO::UDSEntry::UDS_NAME);
                if (name.isEmpty() || name == "." || name == "..") continue;
                auto row = serializeItem(KFileItem(entry, job->url(), url.isLocalFile(), true));
                if (hidden.contains(name)) row.insert("hidden", true);
                batch.append(row);
                if (batch.size() == 256) {
                    sendEvent(id, "items", batch);
                    batch = {};
                }
            }
            if (!batch.isEmpty()) sendEvent(id, "items", batch);
        });
        connect(job, &KJob::result, this, [=](KJob *) {
            snapshots.remove(id);
            if (job->error()) {
                sendEvent(id, "error", {}, job->errorString());
                release(id);
            } else {
                sendEvent(id, "done");
                announceWatchReady(id);
            }
        });
    }

    // KIO owns recursion and worker scheduling (including non-following of
    // directory symlinks). It prefixes UDS_NAME for descendants. Only the
    // supported hierarchical remote protocols use this path; the local
    // lister still handles .hidden files and special KIO schemes separately.
    void recursiveSnapshot(const QString &id, const QUrl &url, bool showHidden)
    {
        auto flags = KIO::ListJob::ListFlags{};
        if (showHidden) flags |= KIO::ListJob::ListFlag::IncludeHidden;
        auto *job = KIO::listRecursive(url, KIO::HideProgressInfo, flags);
        snapshots.insert(id, job);
        struct State {
            QSet<QString> seen;
            QSet<QString> hiddenFolders;
            bool partial = false;
        };
        auto state = std::make_shared<State>();
        connect(job, &KIO::ListJob::subError, this, [state](KIO::ListJob *, KIO::ListJob *) {
            // ListJob documents that a subdirectory error need not fail the
            // parent. Do not silently report an incomplete result as complete.
            state->partial = true;
        });
        connect(job, &KIO::ListJob::entries, this, [=](KIO::Job *, const KIO::UDSEntryList &entries) {
            QJsonArray batch;
            for (const auto &entry : entries) {
                const auto relative = entry.stringValue(KIO::UDSEntry::UDS_NAME);
                if (relative == "." || relative == "..") continue;
                const auto segments = relative.split(QLatin1Char('/'));
                if (segments.contains(QString()) || segments.contains(QStringLiteral(".")) ||
                    segments.contains(QStringLiteral(".."))) {
                    state->partial = true;
                    continue;
                }
                const auto item = KFileItem(entry, job->url(), true, true);
                auto expected = url;
                auto base = expected.path();
                if (!base.endsWith(QLatin1Char('/'))) base += QLatin1Char('/');
                expected.setPath(base + relative);
                // Reject a worker's unexpected cross-directory/host identity.
                if (!item.url().matches(expected, QUrl::StripTrailingSlash | QUrl::RemoveUserInfo)) {
                    state->partial = true;
                    continue;
                }
                if (state->seen.contains(relative)) continue;
                state->seen.insert(relative);
                const auto leaf = segments.constLast();
                const auto parent = relative.section(QLatin1Char('/'), 0, -2);
                bool hidden = item.isHidden();
                QString ancestor;
                for (qsizetype i = 0; i + 1 < segments.size(); ++i) {
                    if (!ancestor.isEmpty()) ancestor += QLatin1Char('/');
                    ancestor += segments.at(i);
                    if (state->hiddenFolders.contains(ancestor)) hidden = true;
                }
                if (item.isDir() && hidden) state->hiddenFolders.insert(relative);
                if (!showHidden && hidden) continue;
                auto row = serializeItem(item);
                row.insert("url", expected.toString());
                row.insert("name", item.text().section(QLatin1Char('/'), -1));
                row.insert("realName", leaf);
                row.insert("relativeParent", segments.size() > 1 ? parent : QStringLiteral("."));
                row.insert("hidden", hidden);
                batch.append(row);
                if (batch.size() == 256) {
                    sendEvent(id, "items", batch);
                    batch = {};
                }
            }
            if (!batch.isEmpty()) sendEvent(id, "items", batch);
        });
        connect(job, &KJob::result, this, [=](KJob *) {
            snapshots.remove(id);
            if (job->error() || state->partial)
                sendEvent(id, "error", {}, QStringLiteral("Recursive inventory incomplete"));
            else
                sendEvent(id, "done");
        });
    }

public:
    void request(const QJsonObject &message)
    {
        const auto id = message.value("id").toString();
        release(id);
        if (message.value("cancel").toBool()) return;
        const auto url = mirivueLocationUrl(message.value("url").toString());
        if (!url.isValid() || url.scheme().isEmpty()) {
            sendEvent(id, "error", {}, "Invalid URL");
            return;
        }
        const bool watch = message.value("watch").toBool();
        if (message.value("recursive").toBool()) {
            if (watch || (url.scheme() != "smb" && url.scheme() != "sftp")) {
                sendEvent(id, "error", {}, QStringLiteral("Unsupported recursive inventory"));
                return;
            }
            recursiveSnapshot(id, url, message.value("showHidden").toBool());
            return;
        }
        // One-shot requests have no subscription lifecycle. Use the same
        // independent, streaming KIO snapshot whether the folder is shared
        // with a watched pane or not.
        if (!watch) {
            snapshot(id, url);
            return;
        }
        // An in-use URL can report a cached completion *before* KIO
        // reconciles its contents, even with Reload.
        bool shared = false;
        for (auto *other : active) {
            if (other->url().matches(url, QUrl::StripTrailingSlash)) shared = true;
        }
        auto *lister = new KCoreDirLister(this);
        active.insert(id, lister);
        lister->setAutoErrorHandlingEnabled(false);
        lister->setAutoUpdate(true);
        lister->setShowHiddenFiles(true);
        if (url.isLocalFile()) {
            lister->setDelayedMimeTypes(true);
            lister->setRequestMimeTypeWhileListing(false);
        }
        auto changed = [=] {
            if (active.value(id) == lister && lister->property("listed").toBool())
                sendEvent(id, "changed");
        };
        // Events that arrive during an independent shared snapshot cannot be
        // ordered relative to that baseline. Send an invalidation instead.
        auto delta = [=](const QJsonArray &entries) {
            if (active.value(id) != lister || !lister->property("listed").toBool()) return;
            if (snapshots.contains(id)) { changed(); return; }
            for (const auto &value : entries) {
                const auto row = value.toObject();
                for (const auto key : {"before", "after"}) {
                    const auto item = row.value(key).toObject();
                    if (item.isEmpty()) continue;
                    const auto name = item.value("realName").toString();
                    const QUrl itemUrl(item.value("url").toString());
                    if (name.isEmpty() || name == "." || name == ".." ||
                        name == ".hidden" || !itemUrl.isValid() || itemUrl.scheme().isEmpty()) {
                        changed();
                        return;
                    }
                }
            }
            if (!entries.isEmpty()) sendEvent(id, "delta", entries);
        };
        auto itemDelta = [=](const KFileItemList &items, const char *op, const char *key) {
            if (items.size() > 256) { changed(); return; }
            QJsonArray entries;
            for (const auto &item : items)
                entries.append(QJsonObject{{"op", QString::fromLatin1(op)},
                                           {QString::fromLatin1(key), serializeItem(item)}});
            delta(entries);
        };
        if (url.isLocalFile()) {
            // Observe the existing KDE directory watch; do not add another
            // watch. A directory membership notification cannot prove that
            // every old/new item delta was delivered (e.g. external rename).
            // Preserve item deltas for consumers, but request reconciliation
            // of directory membership through the independent snapshot.
            const auto directory = QFileInfo(url.toLocalFile()).canonicalFilePath();
            auto membership = [=](const QString &path) {
                if (active.value(id) == lister && lister->property("listed").toBool()
                        && QDir::cleanPath(path) == directory)
                    sendEvent(id, "reconcile");
            };
            auto *watcher = KDirWatch::self();
            connect(watcher, &KDirWatch::dirty, lister, membership);
            connect(watcher, &KDirWatch::created, lister, membership);
            connect(watcher, &KDirWatch::deleted, lister, membership);
            // Cover the interval before the KDirWatch backend is armed.
            auto *guard = new QFileSystemWatcher({url.toLocalFile()}, lister);
            connect(guard, &QFileSystemWatcher::directoryChanged, lister, changed);
            QTimer::singleShot(1500, guard, [=] {
                lister->setProperty("guardElapsed", true);
                announceWatchReady(id);
                guard->deleteLater();
            });
        }
        connect(lister, &KCoreDirLister::itemsDeleted, this, [=](const KFileItemList &items) {
            itemDelta(items, "remove", "before");
        });
        connect(lister, &KCoreDirLister::refreshItems, this,
                [=](const QList<std::pair<KFileItem, KFileItem>> &items) {
            if (items.size() > 256) { changed(); return; }
            QJsonArray entries;
            for (const auto &pair : items)
                entries.append(QJsonObject{{"op", "refresh"}, {"before", serializeItem(pair.first)},
                                           {"after", serializeItem(pair.second)}});
            delta(entries);
        });
        connect(lister, &KCoreDirLister::clear, this, changed);
        connect(lister, &KCoreDirLister::clearDir, this, changed);
        connect(lister, &KCoreDirLister::redirection, this, changed);
        auto publish = [id](const KFileItemList &items) {
            QJsonArray batch;
            for (const auto &item : items) {
                batch.append(serializeItem(item));
                if (batch.size() == 256) {
                    sendEvent(id, "items", batch);
                    batch = {};
                }
            }
            if (!batch.isEmpty()) sendEvent(id, "items", batch);
        };
        connect(lister, &KCoreDirLister::newItems, this, [=](const KFileItemList &items) {
            if (lister->property("listed").toBool()) itemDelta(items, "add", "after");
            else if (!shared) publish(items);
        });
        connect(lister, qOverload<>(&KCoreDirLister::completed), this, [=] {
            QTimer::singleShot(0, lister, [=] {
                if (active.value(id) != lister || !lister->isFinished() || lister->property("listed").toBool()) return;
                lister->setProperty("listed", true);
                if (shared) {
                    snapshot(id, url);
                    return;
                }
                sendEvent(id, "done");
                announceWatchReady(id);
            });
        });
        auto fail = [=](const QString &reason, bool accessDenied = false) {
            sendEvent(id, "error", {}, reason, accessDenied);
            release(id);
        };
        connect(lister, &KCoreDirLister::jobError, this, [=](KIO::Job *job) { fail(job->errorString(), job->error() == KIO::ERR_ACCESS_DENIED); });
        connect(lister, qOverload<>(&KCoreDirLister::canceled), this, [=] { fail("Listing cancelled"); });
        if (!lister->openUrl(url, KCoreDirLister::Reload) && active.contains(id)) fail("Cannot open URL");
    }
};

static int serve(QCoreApplication &app)
{
    // KIO jobs release a QEventLoopLocker on completion. Only stdin EOF
    // should terminate the service, including between unobserved searches.
    QCoreApplication::setQuitLockEnabled(false);
    Inventory inventory;
    QByteArray input;
    QSocketNotifier notifier(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&notifier, &QSocketNotifier::activated, [&] {
        char buffer[8192];
        const auto n = read(STDIN_FILENO, buffer, sizeof(buffer));
        if (n <= 0) { app.quit(); return; }
        input.append(buffer, n);
        while (true) {
            const auto end = input.indexOf('\n');
            if (end < 0) break;
            inventory.request(QJsonDocument::fromJson(input.left(end)).object());
            input.remove(0, end + 1);
        }
    });
    return app.exec();
}

int main(int argc, char **argv)
{
    // Keep plugin diagnostics out of the protocol, including during startup.
    if (argc == 2 && QByteArray(argv[1]) == "--serve") {
        const int fd = fcntl(STDOUT_FILENO, F_DUPFD_CLOEXEC, 3);
        if (fd < 0 || !(protocol = fdopen(fd, "w")) || dup2(STDERR_FILENO, STDOUT_FILENO) < 0) return 2;
    }
    QCoreApplication app(argc, argv);
    if (argc == 2 && QByteArray(argv[1]) == "--serve") return serve(app);
    if (argc != 2) { qCritical("usage: mirivue-kio-list URI"); return 2; }
    // Absolute paths and complete URLs are parsed exactly (C1).
    const QUrl url = mirivueLocationUrl(QString::fromLocal8Bit(argv[1]));
    if (!url.isValid() || url.scheme().isEmpty()) { qCritical("invalid URI"); return 2; }
    QJsonArray entries;
    KCoreDirLister lister;
    // As in Dolphin, let the lister combine UDS_HIDDEN, dot names and .hidden.
    // Return the fact, and let the requesting pane choose its visibility.
    lister.setAutoErrorHandlingEnabled(false);
    lister.setAutoUpdate(false);
    if (url.isLocalFile()) {
        // Ordinary inventory must not sniff every media file before showing it.
        lister.setDelayedMimeTypes(true);
        lister.setRequestMimeTypeWhileListing(false);
    }
    lister.setShowHiddenFiles(true);
    bool done = false;
    auto finish = [&](const QString &error) {
        if (done) return;
        done = true;
        QJsonObject result{{"ok", error.isEmpty()}};
        if (error.isEmpty()) result.insert("entries", entries);
        else result.insert("error", error);
        const auto output = QJsonDocument(result).toJson(QJsonDocument::Compact);
        fprintf(stdout, "%s\n", output.constData()); fflush(stdout);
        app.quit();
    };
    QObject::connect(&lister, &KCoreDirLister::newItems, [&](const KFileItemList &items) {
        for (const KFileItem &item : items) {
            entries.append(serializeItem(item));
        }
    });
    QObject::connect(&lister, qOverload<>(&KCoreDirLister::completed), [&] { finish({}); });
    QObject::connect(&lister, &KCoreDirLister::jobError, [&](KIO::Job *job) { finish(job->errorString()); });
    QObject::connect(&lister, qOverload<>(&KCoreDirLister::canceled), [&] { finish(QStringLiteral("Listing cancelled")); });
    if (!lister.openUrl(url)) return 2;
    return app.exec();
}
