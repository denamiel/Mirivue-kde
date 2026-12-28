// Diagnostic only, uses the same native KIO delegate as Mirivue.
#include "safe-transfer-ui.h"
#include <QApplication>
#include <QAbstractButton>
#include <QLineEdit>
#include <QTimer>
#include <KIO/CopyJob>
#include <cstdio>

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    if (argc != 5)
        return 2;
    const QString mode = QString::fromUtf8(argv[1]);
    const bool moving = mode.startsWith("move");
    const bool attemptOverwrite = mode.endsWith("forbidden");
    const QUrl source = QUrl::fromLocalFile(QString::fromUtf8(argv[2]));
    const QUrl destination = QUrl::fromLocalFile(QString::fromUtf8(argv[3]));
    const QString alternateName = QString::fromUtf8(argv[4]);
    KIO::CopyJob *job = moving ? KIO::moveAs(source, destination) : KIO::copyAs(source, destination);
    job->setUiDelegate(new MirivueSafeTransferDelegate);
    QTimer watcher;
    QObject::connect(&watcher, &QTimer::timeout, &app, [&] {
        for (auto *widget : QApplication::topLevelWidgets()) {
            auto *dialog = qobject_cast<KIO::RenameDialog *>(widget);
            if (!dialog || !dialog->isVisible())
                continue;
            fprintf(stdout, "NATIVE_SAFE_CONFLICT_TITLE %s\n", qPrintable(dialog->windowTitle()));
            bool unsafeButton = false;
            for (auto *button : dialog->findChildren<QAbstractButton *>()) {
                const QString text = button->text().remove('&').toLower();
                if (button->isVisible() && (text.contains("overwrite") || text.contains("resume")
                        || text.contains("write into") || text.contains("écraser") || text.contains("remplacer"))) {
                    unsafeButton = true;
                }
            }
            if (unsafeButton || !dialog->windowTitle().contains(QStringLiteral("Remplacement désactivé")))
                app.exit(3);
            else if (attemptOverwrite) {
                // Simulate even a result not available from the UI.
                // The policy must turn it into cancel.
                dialog->overwritePressed();
            } else {
                const auto fields = dialog->findChildren<QLineEdit *>();
                if (fields.isEmpty()) {
                    app.exit(4);
                } else {
                    fields.first()->setText(alternateName);
                    dialog->renamePressed();
                }
            }
            fflush(stdout);
            watcher.stop();
        }
    });
    watcher.start(5);
    QObject::connect(job, &KJob::result, &app, [&](KJob *done) {
        fprintf(stdout, "NATIVE_SAFE_CONFLICT_RESULT %d %s\n", done->error(), qPrintable(done->errorString()));
        fflush(stdout);
        app.exit(done->error() ? 1 : 0);
    });
    QTimer::singleShot(10000, &app, [&] { app.exit(5); });
    return app.exec();
}
