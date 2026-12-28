// Diagnostic only, calls native PasteJob with actual non-URL clipboard content.
#include <QApplication>
#include <QClipboard>
#include <QDialog>
#include <QLineEdit>
#include <QMimeData>
#include <QTimer>
#include <QUrl>
#include <KIO/PasteJob>
#include <KIO/Paste>
#include <KIO/RenameDialog>
#include <cstdio>

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    if (argc != 3)
        return 2;
    const QString mode = QString::fromUtf8(argv[1]);
    const QUrl destination = QUrl::fromLocalFile(QString::fromUtf8(argv[2]));
    auto *mime = new QMimeData;
    mime->setText(QString(32 * 1024 * 1024, QLatin1Char('x')));
    mime->setData("application/x-kde-suggestedfilename", "same.txt");
    QApplication::clipboard()->setMimeData(mime);
    auto *job = KIO::paste(QApplication::clipboard()->mimeData(), destination);
    bool filenameChosen = false;
    bool overwriteChosen = false;
    QTimer watcher;
    QObject::connect(&watcher, &QTimer::timeout, &app, [&] {
        for (auto *widget : QApplication::topLevelWidgets()) {
            if (!widget->isVisible())
                continue;
            if (auto *rename = qobject_cast<KIO::RenameDialog *>(widget)) {
                if (overwriteChosen)
                    continue;
                fprintf(stdout, "RAW_NATIVE_CONFLICT %s\n", qPrintable(rename->windowTitle()));
                fflush(stdout);
                overwriteChosen = true;
                if (mode == "existing") {
                    rename->overwritePressed();
                } else {
                    rename->cancelPressed();
                }
            } else if (auto *dialog = qobject_cast<QDialog *>(widget)) {
                if (filenameChosen || !dialog->windowTitle().contains("Paste Clipboard Content"))
                    continue;
                const auto fields = dialog->findChildren<QLineEdit *>();
                if (!fields.isEmpty()) {
                    fprintf(stdout, "RAW_NATIVE_FILENAME %s\n", qPrintable(dialog->windowTitle()));
                    fflush(stdout);
                    filenameChosen = true;
                    fields.first()->setText("same.txt");
                    dialog->accept();
                }
            }
        }
    });
    watcher.start(5);
    QObject::connect(job, &KJob::result, &app, [&](KJob *done) {
        fprintf(stdout, "RAW_NATIVE_RESULT %d %s\n", done->error(), qPrintable(done->errorString()));
        fflush(stdout);
        app.exit(done->error() ? 1 : 0);
    });
    QTimer::singleShot(15000, &app, [&] { app.exit(5); });
    return app.exec();
}
