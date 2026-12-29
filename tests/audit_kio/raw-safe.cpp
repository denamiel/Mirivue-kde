// Test the actual Mirivue native clipboard entry point and the real KIO history.
#include <QApplication>
#include <QBuffer>
#include <QClipboard>
#include <QDialog>
#include <QFile>
#include <QImage>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QMimeData>
#include <QTimer>
#include <QUrl>
#include <KIO/FileUndoManager>
#include <KIO/RenameDialog>
#include <cstdio>

extern "C" void *mirivue_clipboard_start(void *, const char *, int);
extern "C" const char *mirivue_clipboard_status(void *);
extern "C" void mirivue_clipboard_release(void *);

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    QWidget window;
    window.show();
    if (argc != 3)
        return 2;
    const QString mode = QString::fromUtf8(argv[1]);
    const QString directory = QString::fromUtf8(argv[2]);
    const QString name = mode == "image" ? "image.png" : "same.txt";
    const QString intended = directory + "/" + name;
    auto *data = new QMimeData;
    if (mode == "image") {
        QImage image(4, 3, QImage::Format_ARGB32);
        image.fill(Qt::red);
        QByteArray bytes;
        QBuffer buffer(&bytes);
        buffer.open(QIODevice::WriteOnly);
        image.save(&buffer, "PNG");
        data->setData("image/png", bytes);
    } else {
        data->setText(QStringLiteral("Été 日本 — Mirivue"));
    }
    QApplication::clipboard()->setMimeData(data);
    auto *manager = KIO::FileUndoManager::self();
    bool injected = false;
    QObject::connect(manager, &KIO::FileUndoManager::jobRecordingStarted, &app,
                     [&](KIO::FileUndoManager::CommandType kind) {
        if (kind == KIO::FileUndoManager::Put && mode.startsWith("race") && !injected) {
            // Actual atomic publication has been recorded but not started.
            // Another writer creates the final filename at exactly this boundary.
            QFile file(intended);
            if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly)) {
                app.exit(3);
                return;
            }
            file.write("external-file-must-survive");
            file.close();
            injected = true;
            fprintf(stdout, "RACE_INJECTED_BEFORE_ATOMIC_PUBLICATION\n");
            fflush(stdout);
        }
    });
    if (mode == "existing") {
        QFile file(intended);
        if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly)) return 3;
        file.write("external-file-must-survive");
    }
    void *operation = mirivue_clipboard_start(&window, QUrl::fromLocalFile(directory).toString().toUtf8().constData(), 0);
    if (!operation) return 4;
    QTimer dialogs;
    bool choseName = false;
    bool answered = false;
    int phase = 0;
    QObject::connect(&dialogs, &QTimer::timeout, &app, [&] {
        for (auto *widget : QApplication::topLevelWidgets()) {
            if (!widget->isVisible()) continue;
            if (auto *rename = qobject_cast<KIO::RenameDialog *>(widget)) {
                if (answered) continue;
                answered = true;
                fprintf(stdout, "SAFE_RAW_CONFLICT %s\n", qPrintable(rename->windowTitle()));
                fflush(stdout);
                if (mode == "race-cancel") {
                    rename->cancelPressed();
                } else {
                    const auto edits = rename->findChildren<QLineEdit *>();
                    if (edits.isEmpty()) { app.exit(5); return; }
                    edits.first()->setText("keep-both.txt");
                    rename->renamePressed();
                }
            } else if (auto *dialog = qobject_cast<QDialog *>(widget)) {
                if (choseName || !dialog->windowTitle().contains(QStringLiteral("Coller"))) continue;
                const auto edits = dialog->findChildren<QLineEdit *>();
                if (!edits.isEmpty()) {
                    choseName = true;
                    edits.first()->setText(name);
                    dialog->accept();
                }
            }
        }
        const QJsonObject status = QJsonDocument::fromJson(mirivue_clipboard_status(operation)).object();
        if (status.value("done").toBool()) {
            fprintf(stdout, "SAFE_RAW_FINAL %s\n", QJsonDocument(status).toJson(QJsonDocument::Compact).constData());
            fflush(stdout);
            mirivue_clipboard_release(operation);
            if (mode.startsWith("race") && !injected) { app.exit(6); return; }
            const bool success = status.value("ok").toBool();
            const bool undo = status.value("undo").toBool();
            if (mode == "text-history") {
                if (!success) { app.exit(9); return; }
                if (phase == 0) {
                    if (!undo || !QFile::exists(intended)) { app.exit(10); return; }
                    phase = 1;
                    operation = mirivue_clipboard_start(&window, "", 1);
                    if (!operation) app.exit(11);
                    return;
                }
                if (phase == 1) {
                    if (QFile::exists(intended) || !status.value("redo").toBool()) {
                        app.exit(12);
                        return;
                    }
                    phase = 2;
                    operation = mirivue_clipboard_start(&window, "", 2);
                    if (!operation) app.exit(13);
                    return;
                }
                if (!undo || !QFile::exists(intended)) { app.exit(14); return; }
                fprintf(stdout, "SAFE_RAW_NATIVE_PUT_UNDO_REDO_OK\n");
                fflush(stdout);
                app.exit(0);
                return;
            }
            app.exit(mode == "race-cancel" ? (success || undo ? 7 : 0) : (success && undo ? 0 : 7));
        }
    });
    dialogs.start(10);
    QTimer::singleShot(15000, &app, [&] { app.exit(8); });
    return app.exec();
}
