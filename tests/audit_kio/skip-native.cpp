// Native skip regression, only disposable files.
#include "safe-transfer-ui.h"
#include <QApplication>
#include <QAbstractButton>
#include <QCheckBox>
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
    const bool autoSkip = mode == "auto";
    const QString conflict = directory ? "folder" : "conflict.txt";
    const QString old = dst + "/" + conflict;
    const QString incoming = src + "/" + conflict;
    if (directory && (!QDir().mkpath(old) || !QDir().mkpath(incoming))) return 23;
    const QString oldFile = directory ? old + "/note.txt" : old;
    const QString newFile = directory ? incoming + "/note.txt" : incoming;
    if (!put(oldFile, "existing bytes") || !put(newFile, "incoming bytes") ||
        !put(src + "/normal.txt", "normal bytes")) return 24;
    QList<QUrl> sources{QUrl::fromLocalFile(incoming), QUrl::fromLocalFile(src + "/normal.txt")};
    if (autoSkip) {
        if (!put(src + "/conflict-2.txt", "incoming second") || !put(dst + "/conflict-2.txt", "existing second")) return 27;
        sources.append(QUrl::fromLocalFile(src + "/conflict-2.txt"));
    }
    auto *job = KIO::copy(sources, QUrl::fromLocalFile(dst));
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
                    if (autoSkip) {
                        // KIO 6.33 uses an Apply to All checkbox plus Skip.
                        bool applied = false;
                        for (auto *check : dialog->findChildren<QCheckBox *>()) {
                            const QString label = check->text().remove('&').trimmed().toLower();
                            if (check->isVisible() && check->isEnabled() && label == "apply to all") {
                                if (!check->isChecked()) check->click();
                                applied = check->isChecked();
                                break;
                            }
                        }
                        if (!applied) { fprintf(stderr, "Apply to All unavailable\n"); app.exit(28); return; }
                    }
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
        const bool partial = mirivueTransferPartial(done);
        const bool ok = !done->error() && !partial;
        const bool preserved = get(oldFile) == "existing bytes" && get(newFile) == "incoming bytes";
        const bool ordinaryCopied = get(dst + "/normal.txt") == "normal bytes";
        const bool secondPreserved = !autoSkip || (get(src + "/conflict-2.txt") == "incoming second" && get(dst + "/conflict-2.txt") == "existing second");
        fprintf(stdout, "SKIP_REGRESSION mode=%s clicked=%d native_ok=%d exported_ok=%d partial=%d preserved=%d ordinary_copied=%d second_preserved=%d\n",
            qPrintable(mode), clicked, !done->error(), ok, partial, preserved, ordinaryCopied, secondPreserved);
        fflush(stdout);
        // Native KIO success must be exported as a partial operation, not a
        // successful operation eligible for destructive follow-up.
        app.exit(clicked && !ok && partial && preserved && ordinaryCopied && secondPreserved ? 0 : 25);
    });
    watcher.start(10);
    QTimer::singleShot(15000, &app, [&] { app.exit(26); });
    return app.exec();
}

