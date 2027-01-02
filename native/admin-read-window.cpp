// SPDX-License-Identifier: MIT
// Experimental isolated administrative directory reader. No write, open,
// preview, clipboard, persistent session, directory watcher or auto-refresh.
#include "admin-read-window.h"

#include <QApplication>
#include <QDir>
#include <QElapsedTimer>
#include <QFileInfo>
#include <QHeaderView>
#include <QLabel>
#include <QPointer>
#include <QPushButton>
#include <QSet>
#include <QStringDecoder>
#include <QTreeWidget>
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QCloseEvent>
#include <QTimer>
#include <QUrl>

#include <KIO/JobUiDelegateFactory>
#include <KIO/ListJob>
#include <KIO/StatJob>
#include <KIO/UDSEntry>
#include <KProtocolInfo>
#include <KJob>
#include <unistd.h>
#include <sys/stat.h>
#include <poll.h>
#include <cerrno>

namespace
{
constexpr int MaxPathBytes = 4096;
constexpr qsizetype MaxEntries = 10000;
bool displayable(const QString &value)
{
    if (value.isEmpty()) return false;
    for (QChar ch : value) {
        if (ch.category() == QChar::Other_Control || ch.category() == QChar::Other_Format
            || ch.isNull()) return false;
    }
    return true;
}

bool validPath(const QString &path)
{
    return displayable(path) && path.startsWith(QLatin1Char('/'))
           && !path.startsWith(QStringLiteral("//")) && path != QStringLiteral("/")
           && QDir::cleanPath(path) == path && path.toUtf8().size() <= MaxPathBytes;
}

QUrl adminUrl(const QString &path)
{
    if (!validPath(path)) return {};
    QUrl url = QUrl::fromLocalFile(path);
    url.setScheme(QStringLiteral("admin"));
    if (!url.isValid() || !url.host().isEmpty() || url.hasQuery() || url.hasFragment()
        || url.path() != path) return {};
    return url;
}

struct Row {
    QString name;
    QString type;
    bool enter = false;
};

class AdminReadWindow final : public QWidget
{
public:
    explicit AdminReadWindow(const QString &root) : m_root(root), m_current(root)
    {
        setWindowTitle(QStringLiteral("Mirivue — Consultation administrative"));
        resize(740, 460);
        setObjectName(QStringLiteral("MirivueAdminReadWindow"));
        auto *layout = new QVBoxLayout(this);
        auto *banner = new QLabel(QStringLiteral("MODE ADMINISTRATEUR — lecture seule"));
        banner->setTextFormat(Qt::PlainText);
        banner->setStyleSheet(QStringLiteral("font-weight: bold; padding: 8px; border: 2px solid palette(highlight);"));
        layout->addWidget(banner);
        auto *notice = new QLabel(QStringLiteral(
            "Chaque consultation est volontaire. Aucun aperçu, transfert ou suivi automatique. "
            "La fermeture n'annule pas une éventuelle autorisation Polkit conservée par le système."));
        notice->setTextFormat(Qt::PlainText);
        notice->setWordWrap(true);
        layout->addWidget(notice);
        m_path = new QLabel(root);
        m_path->setObjectName(QStringLiteral("AdminReadPath"));
        m_path->setTextFormat(Qt::PlainText);
        m_path->setWordWrap(true);
        layout->addWidget(m_path);
        auto *buttons = new QHBoxLayout;
        m_read = new QPushButton(QStringLiteral("Consulter ce dossier"));
        m_read->setObjectName(QStringLiteral("AdminReadConsult"));
        m_child = new QPushButton(QStringLiteral("Consulter le sous-dossier sélectionné"));
        m_child->setObjectName(QStringLiteral("AdminReadChild"));
        m_parent = new QPushButton(QStringLiteral("Dossier parent"));
        m_parent->setObjectName(QStringLiteral("AdminReadParent"));
        m_cancel = new QPushButton(QStringLiteral("Annuler"));
        m_cancel->setObjectName(QStringLiteral("AdminReadCancel"));
        auto *close = new QPushButton(QStringLiteral("Quitter le mode administrateur"));
        close->setObjectName(QStringLiteral("AdminReadClose"));
        buttons->addWidget(m_read);
        buttons->addWidget(m_child);
        buttons->addWidget(m_parent);
        buttons->addWidget(m_cancel);
        layout->addLayout(buttons);
        m_tree = new QTreeWidget;
        m_tree->setObjectName(QStringLiteral("AdminReadEntries"));
        m_tree->setColumnCount(2);
        m_tree->setHeaderLabels({QStringLiteral("Nom"), QStringLiteral("Type")});
        m_tree->header()->setSectionResizeMode(0, QHeaderView::Stretch);
        m_tree->setRootIsDecorated(false);
        m_tree->setUniformRowHeights(true);
        m_tree->setSelectionMode(QAbstractItemView::SingleSelection);
        m_tree->setEditTriggers(QAbstractItemView::NoEditTriggers);
        m_tree->setDragEnabled(false);
        m_tree->setAcceptDrops(false);
        m_tree->setContextMenuPolicy(Qt::NoContextMenu);
        layout->addWidget(m_tree);
        m_status = new QLabel(QStringLiteral("Aucune lecture effectuée. Cliquez sur Consulter ce dossier."));
        m_status->setObjectName(QStringLiteral("AdminReadStatus"));
        m_status->setWordWrap(true);
        m_status->setTextFormat(Qt::PlainText);
        layout->addWidget(m_status);
        layout->addWidget(close, 0, Qt::AlignRight);

        connect(m_read, &QPushButton::clicked, this, [this] { browse(m_current); });
        connect(m_child, &QPushButton::clicked, this, [this] {
            auto *item = m_tree->currentItem();
            if (!m_ready || !item || !item->data(0, Qt::UserRole).toBool()) return;
            const QString name = item->text(0);
            if (!displayable(name) || name.contains(QLatin1Char('/'))
                || name == QStringLiteral(".") || name == QStringLiteral("..")) return;
            browse(m_current + QLatin1Char('/') + name);
        });
        connect(m_parent, &QPushButton::clicked, this, [this] {
            if (m_current != m_root) browse(QFileInfo(m_current).path());
        });
        connect(m_cancel, &QPushButton::clicked, this, [this] {
            stop(QStringLiteral("Consultation annulée. Aucun résultat conservé."));
        });
        connect(close, &QPushButton::clicked, this, &QWidget::close);
        connect(m_tree, &QTreeWidget::itemSelectionChanged, this, [this] { buttonsState(); });
        buttonsState();
    }

    ~AdminReadWindow() override { abortJob(); }

protected:
    void closeEvent(QCloseEvent *event) override
    {
        abortJob();
        m_tree->clear();
        m_rows.clear();
        QWidget::closeEvent(event);
    }

private:
    bool inScope(const QString &path) const
    {
        return validPath(path) && (path == m_root || path.startsWith(m_root + QLatin1Char('/')));
    }

    void buttonsState()
    {
        const bool busy = !m_job.isNull();
        auto *item = m_tree->currentItem();
        m_read->setEnabled(!busy);
        m_child->setEnabled(!busy && m_ready && item && item->data(0, Qt::UserRole).toBool());
        m_parent->setEnabled(!busy && m_current != m_root);
        m_cancel->setEnabled(busy);
        m_tree->setEnabled(!busy && m_ready);
    }

    void abortJob()
    {
        if (m_job) {
            auto *job = m_job.data();
            m_job.clear();
            job->disconnect(this);
            job->kill(KJob::Quietly);
        }
    }

    void clearRows()
    {
        m_ready = false;
        m_tree->clear();
        m_rows.clear();
        m_names.clear();
    }

    void stop(const QString &message)
    {
        abortJob();
        clearRows();
        m_status->setText(message);
        m_path->setText(m_current);
        buttonsState();
    }

    void attach(KIO::SimpleJob *job)
    {
        m_job = job;
        job->setRedirectionHandlingEnabled(false);
        job->setUiDelegate(KIO::createDefaultJobUiDelegate(KJobUiDelegate::AutoHandlingDisabled, this));
        buttonsState();
    }

    void rejectLater(KIO::SimpleJob *job, const QString &message)
    {
        m_rejected = true;
        QTimer::singleShot(0, this, [this, guard=QPointer<KIO::SimpleJob>(job), message] {
            if (guard && m_job == guard) stop(message);
        });
    }

    void browse(const QString &path)
    {
        if (m_job || !inScope(path)) return;
        const QUrl url = adminUrl(path);
        if (!url.isValid() || url.isEmpty()) return;
        clearRows();
        m_rejected = false;
        m_path->setText(path);
        m_status->setText(QStringLiteral("Vérification administrative du dossier…"));
        auto *job = KIO::stat(url, KIO::StatJob::SourceSide, KIO::StatBasic, KIO::HideProgressInfo);
        attach(job);
        connect(job, &KIO::StatJob::redirection, this, [this, job](KIO::Job *, const QUrl &) {
            rejectLater(job, QStringLiteral("Redirection refusée."));
        });
        connect(job, &KJob::result, this, [this, job, path, url](KJob *finished) {
            if (m_job != job) return;
            m_job.clear();
            if (m_rejected || finished->error() || job->url() != url) {
                stop(QStringLiteral("Consultation refusée, annulée ou indisponible."));
                return;
            }
            const auto entry = job->statResult();
            if (!entry.isDir() || entry.isLink() || !entry.stringValue(KIO::UDSEntry::UDS_TARGET_URL).isEmpty()) {
                stop(QStringLiteral("Ce chemin ne désigne pas un dossier direct non lié."));
                return;
            }
            list(path, url);
        });
    }

    void list(const QString &path, const QUrl &url)
    {
        m_status->setText(QStringLiteral("Consultation administrative en cours…"));
        auto *job = KIO::listDir(url, KIO::HideProgressInfo);
        attach(job);
        connect(job, &KIO::ListJob::redirection, this, [this, job](KIO::Job *, const QUrl &) {
            rejectLater(job, QStringLiteral("Redirection refusée."));
        });
        connect(job, &KIO::ListJob::entries, this, [this, job](KIO::Job *, const KIO::UDSEntryList &entries) {
            if (m_job != job || m_rejected) return;
            for (const auto &entry : entries) {
                const QString name = entry.stringValue(KIO::UDSEntry::UDS_NAME);
                if (name == QStringLiteral(".") || name == QStringLiteral("..")) continue;
                if (!displayable(name) || name.contains(QLatin1Char('/')) || m_names.contains(name)
                    || m_rows.size() >= MaxEntries) {
                    rejectLater(job, QStringLiteral("Liste refusée : nom non affichable, doublon ou limite de 10 000 éléments atteinte."));
                    return;
                }
                const bool link = entry.isLink() || !entry.stringValue(KIO::UDSEntry::UDS_TARGET_URL).isEmpty();
                m_names.insert(name);
                m_rows.append(Row{name, link ? QStringLiteral("Lien (non accessible)") :
                                        entry.isDir() ? QStringLiteral("Dossier") : QStringLiteral("Fichier"),
                                  entry.isDir() && !link});
            }
        });
        connect(job, &KJob::result, this, [this, job, path, url](KJob *finished) {
            if (m_job != job) return;
            m_job.clear();
            if (m_rejected || finished->error() || job->url() != url) {
                stop(QStringLiteral("Consultation refusée, annulée ou indisponible. Aucun résultat conservé."));
                return;
            }
            for (const auto &row : m_rows) {
                auto *item = new QTreeWidgetItem(m_tree, {row.name, row.type});
                item->setData(0, Qt::UserRole, row.enter);
                item->setFlags(Qt::ItemIsSelectable | Qt::ItemIsEnabled);
            }
            m_current = path;
            m_path->setText(path);
            m_status->setText(QStringLiteral("%1 élément(s). Lecture seule ; aucune actualisation automatique.").arg(m_rows.size()));
            m_ready = true;
            m_rows.clear();
            m_names.clear();
            buttonsState();
        });
    }

    const QString m_root;
    QString m_current;
    QPointer<KIO::SimpleJob> m_job;
    QList<Row> m_rows;
    QSet<QString> m_names;
    bool m_ready = false;
    bool m_rejected = false;
    QLabel *m_path = nullptr, *m_status = nullptr;
    QPushButton *m_read = nullptr, *m_child = nullptr, *m_parent = nullptr, *m_cancel = nullptr;
    QTreeWidget *m_tree = nullptr;
};
} // namespace

QString readAdminDirectoryRequest()
{
    // Absolute local UTF-8 path only through a dedicated bounded stdin pipe.
    // No URI and no path in argv/récents. Reject root/suid before any KIO.
    if (getuid() == 0 || geteuid() != getuid()) return {};
    struct stat inputStat {};
    if (::fstat(STDIN_FILENO, &inputStat) != 0 || !S_ISFIFO(inputStat.st_mode)) return {};
    QElapsedTimer deadline;
    deadline.start();
    QByteArray bytes;
    char part[512];
    for (;;) {
        const qint64 remaining = 5000 - deadline.elapsed();
        if (remaining <= 0) return {};
        struct pollfd input {STDIN_FILENO, POLLIN, 0};
        const int ready = ::poll(&input, 1, static_cast<int>(remaining));
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0 || !(input.revents & (POLLIN | POLLHUP)) ||
            (input.revents & (POLLERR | POLLNVAL))) return {};
        const ssize_t n = ::read(STDIN_FILENO, part, sizeof(part));
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || bytes.size() + n > MaxPathBytes) return {};
        if (n == 0) break;
        bytes.append(part, n);
    }
    QStringDecoder decoder(QStringDecoder::Utf8);
    const QString path = decoder.decode(bytes);
    if (decoder.hasError() || !validPath(path)) return {};
    return path;
}

int runAdminReadWindow(QApplication &app, const QString &path)
{
    if (!validPath(path) || getuid() == 0 || geteuid() != getuid()
        || !KProtocolInfo::isKnownProtocol(QStringLiteral("admin"))) return 2;
    AdminReadWindow window(path);
    window.show();
    return app.exec();
}
