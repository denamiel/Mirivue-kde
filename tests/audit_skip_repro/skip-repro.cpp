// Standalone reproduction, only disposable files; no production changes.
#include "safe-transfer-ui.h"
#include <QApplication>
#include <QAbstractButton>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QTemporaryDir>
#include <QTimer>
#include <cstdio>

static bool put(const QString &path, const QByteArray &value) {
    QFile f(path);
    return f.open(QIODevice::WriteOnly) && f.write(value) == value.size();
}
static QByteArray get(const QString &path) {
    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) return {};
    return f.readAll();
}

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    if (argc != 2) return 20;
    const QString mode = QString::fromUtf8(argv[1]);
    QTemporaryDir root;
    if (!root.isValid()) return 21;
    const QString src = root.filePath("src"), dst = root.filePath("dst");
    if (!QDir().mkpath(src) || !QDir().mkpath(dst)) return 22;
    const bool directory = mode == "directory";
    const QString conflict = directory ? "folder" : "conflict.txt";
    const QString old = dst + "/" + conflict;
    const QString incoming = src + "/" + conflict;
    if (directory && (!QDir().mkpath(old) || !QDir().mkpath(incoming))) return 23;
    const QString oldFile = directory ? old + "/note.txt" : old;
    const QString newFile = directory ? incoming + "/note.txt" : incoming;
    if (!put(oldFile, "existing bytes") || !put(newFile, "incoming bytes") ||
        !put(src + "/normal.txt", "normal bytes")) return 24;
    auto *job = KIO::copy({QUrl::fromLocalFile(incoming), QUrl::fromLocalFile(src + "/normal.txt")},
                          QUrl::fromLocalFile(dst));
    job->setUiDelegate(new MirivueSafeTransferDelegate);
    bool clicked = false;
    QTimer watcher;
    QObject::connect(&watcher, &QTimer::timeout, &app, [&] {
        for (auto *widget : QApplication::topLevelWidgets()) {
            auto *dialog = qobject_cast<KIO::RenameDialog *>(widget);
            if (!dialog || !dialog->isVisible()) continue;
            // Use the real native button, not a fabricated completion.
            for (auto *button : dialog->findChildren<QAbstractButton *>()) {
                const QString text = button->text().remove('&').trimmed().toLower();
                if (button->isVisible() && button->isEnabled()
                    && (text == "skip" || text == "ignorer")) {
                    clicked = true;
                    fprintf(stdout, "NATIVE_SKIP_CLICK %s\n", qPrintable(dialog->windowTitle()));
                    fflush(stdout);
                    watcher.stop();
                    button->click();
                    return;
                }
            }
        }
    });
    QObject::connect(job, &KJob::result, &app, [&](KJob *done) {
        const bool ok = !done->error(); // exact candidate service's completion test
        const bool preserved = get(oldFile) == "existing bytes" && get(newFile) == "incoming bytes";
        const bool ordinaryCopied = get(dst + "/normal.txt") == "normal bytes";
        fprintf(stdout, "SKIP_REPRO mode=%s clicked=%d native_ok=%d preserved=%d ordinary_copied=%d\n",
            qPrintable(mode), clicked, ok, preserved, ordinaryCopied);
        fflush(stdout);
        // Reproduced iff a skipped conflict still yields the native success
        // used by Mirivue, while only the non-conflicting file was copied.
        app.exit(clicked && ok && preserved && ordinaryCopied ? 0 : 25);
    });
    watcher.start(10);
    QTimer::singleShot(15000, &app, [&] { app.exit(26); });
    return app.exec();
}
