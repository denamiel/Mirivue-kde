// Disposable native KIO test executable: no user files or sessions.
#include <QApplication>
#include <QFileInfo>
#include <QUrl>
#include <KIO/CopyJob>
#include <KIO/JobUiDelegateFactory>
#include <cstdio>

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    if (argc != 4) return 2;
    const QString mode = QString::fromUtf8(argv[1]);
    const QUrl src = QUrl::fromLocalFile(QString::fromUtf8(argv[2]));
    const QUrl dst = QUrl::fromLocalFile(QString::fromUtf8(argv[3]));
    const auto flags = mode.endsWith("-overwrite") ? KIO::Overwrite : KIO::DefaultFlags;
    auto *job = mode.startsWith("move") ? KIO::moveAs(src, dst, flags) : KIO::copyAs(src, dst, flags);
    const bool ok = job->exec();
    fprintf(stderr, "KIO result: %d %s\n", ok, qPrintable(job->errorString()));
    return ok ? 0 : 1;
}
