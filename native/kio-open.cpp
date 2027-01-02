// SPDX-License-Identifier: MIT
#include "location-url.h"
#include "admin-read-window.h"
#include <QApplication>
#include <QFileInfo>
#include <QUrl>

#include <KIO/JobUiDelegateFactory>
#include <KIO/OpenUrlJob>
#include <KIO/StatJob>
#include <KProtocolInfo>
#include <KTerminalLauncherJob>
#include <QDir>
#include <QProcess>
#include <QStandardPaths>
#include <cstdio>

int main(int argc, char **argv)
{
    const bool adminRead = argc == 2 && QByteArray(argv[1]) == "--admin-read-only";
    const QString adminPath = adminRead ? readAdminDirectoryRequest() : QString();
    if (adminRead && adminPath.isEmpty()) return 2;
    QApplication app(argc, argv);
    if (adminRead) return runAdminReadWindow(app, adminPath);
    // Administrative access is delegated explicitly to the native KDE file
    // manager. Never start Mirivue (or a whole desktop application) as root.
    if (argc == 2 && QByteArray(argv[1]) == "--admin-available") {
        return (KProtocolInfo::isKnownProtocol(QStringLiteral("admin"))
                && !QStandardPaths::findExecutable(QStringLiteral("dolphin")).isEmpty()) ? 0 : 1;
    }
    const bool adminTarget = argc == 3 && QByteArray(argv[1]) == "--admin-target";
    const bool adminOpen = argc == 3 && QByteArray(argv[1]) == "--open-admin-dolphin";
    if (adminTarget || adminOpen) {
        const QString path = QString::fromLocal8Bit(argv[2]);
        // Only a local absolute pathname; no arbitrary URL, authority,
        // query, shell interpretation or implicit protocol conversion.
        if (!path.startsWith(QLatin1Char('/')) || path.startsWith(QStringLiteral("//"))) return 2;
        QUrl target = QUrl::fromLocalFile(path);
        target.setScheme(QStringLiteral("admin"));
        if (!target.isValid() || !target.host().isEmpty() || target.hasQuery() || target.hasFragment()) return 2;
        const QByteArray encoded = target.toEncoded(QUrl::FullyEncoded);
        if (adminTarget) {
            // Pure conversion; used by compatibility checks without elevation.
            std::fwrite(encoded.constData(), 1, encoded.size(), stdout);
            std::fputc('\n', stdout);
            return 0;
        }
        const QString dolphin = QStandardPaths::findExecutable(QStringLiteral("dolphin"));
        if (dolphin.isEmpty() || !KProtocolInfo::isKnownProtocol(QStringLiteral("admin"))) return 1;
        return QProcess::startDetached(dolphin,
            {QStringLiteral("--new-window"), QString::fromUtf8(encoded)}) ? 0 : 1;
    }
    const bool terminal = argc == 3 && QByteArray(argv[1]) == "--terminal";
    if (argc != 2 && !terminal) {
        qCritical("usage: mirivue-kio-open [--terminal] FILE_OR_URI");
        return 2;
    }

    const QString argument = QString::fromLocal8Bit(argv[terminal ? 2 : 1]);
    const QUrl url = mirivueLocationUrl(argument);
    if (!url.isValid()) {
        qCritical("invalid URL");
        return 2;
    }

    const auto start = [&app](KJob *job) {
        job->setUiDelegate(KIO::createDefaultJobUiDelegate(KJobUiDelegate::AutoHandlingEnabled, nullptr));
        QObject::connect(job, &KJob::result, &app, [&app](KJob *finished) {
            app.exit(finished->error() ? 1 : 0);
        });
        job->start();
    };
    if (!terminal) {
        start(new KIO::OpenUrlJob(url));
    } else {
        const auto launch = [start](const QUrl &location) {
            auto *job = new KTerminalLauncherJob(QString());
            job->setWorkingDirectory(location.isLocalFile() ? location.toLocalFile() : QDir::homePath());
            start(job);
        };
        // Same resolution as DolphinMainWindow::openTerminalJob().
        if (!url.isLocalFile() && KProtocolInfo::protocolClass(url.scheme()) == QLatin1String(":local")) {
            auto *stat = KIO::mostLocalUrl(url);
            QObject::connect(stat, &KJob::result, &app, [stat, launch] {
                launch(stat->error() ? QUrl() : stat->mostLocalUrl());
            });
        } else {
            launch(url);
        }
    }
    return app.exec();
}
