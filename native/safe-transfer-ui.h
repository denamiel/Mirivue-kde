// SPDX-License-Identifier: MIT
// Temporary fail-closed policy until the KIO local worker no longer removes
// the prior destination when a replacement encounters insufficient space.
#pragma once

#include <QApplication>
#include <QDateTime>
#include <QDialog>
#include <QPointer>
#include <QUrl>
#include <QVariant>
#include <QWidget>
#include <KIO/CopyJob>
#include <KIO/DropJob>
#include <KIO/AskUserActionInterface>
#include <KIO/JobUiDelegate>
#include <KIO/RenameDialog>
#include <KIO/WidgetsAskUserActionHandler>

inline bool mirivueTransferSkipped(const KJob *job)
{
    return job && job->property("mirivueSkippedItem").toBool();
}

inline bool mirivueTransferPartial(const KJob *job)
{
    return job && !job->error() && mirivueTransferSkipped(job);
}

inline QString mirivueIncompleteTransferMessage()
{
    return QStringLiteral("Transfert incomplet : des éléments ont été ignorés.");
}

class MirivueSafeTransferHandler final : public KIO::WidgetsAskUserActionHandler
{
public:
    explicit MirivueSafeTransferHandler(QWidget *window = nullptr, KJob *aggregate = nullptr)
        : parentWindow(window), aggregateJob(aggregate)
    {
        // KIO also offers Skip/Skip All on non-conflict errors. Observe the
        // native handler's answer before the job consumes it; never count
        // automatic skips as a known number of files.
        QObject::connect(this, &KIO::AskUserActionInterface::askUserSkipResult,
                         this, [this](KIO::SkipDialog_Result result, KJob *job) {
            if (result == KIO::Result_Skip || result == KIO::Result_AutoSkip)
                markSkipped(job);
        });
    }

    void askUserRename(KJob *job, const QString &title, const QUrl &src,
                       const QUrl &dest, KIO::RenameDialog_Options options,
                       KIO::filesize_t sizeSrc, KIO::filesize_t sizeDest,
                       const QDateTime &ctimeSrc = {}, const QDateTime &ctimeDest = {},
                       const QDateTime &mtimeSrc = {}, const QDateTime &mtimeDest = {}) override
    {
        const bool restricted = options.testFlag(KIO::RenameDialog_Overwrite)
                             || options.testFlag(KIO::RenameDialog_Resume);
        // Until upstream KIO has a safe replacement implementation, every
        // conflicting URL (including nested folders and remote URLs) is
        // restricted to keeping both, skipping or cancelling. Do not expose
        // Overwrite All, overwrite-older, merge-as-overwrite, or resume.
        options.setFlag(KIO::RenameDialog_Overwrite, false);
        options.setFlag(KIO::RenameDialog_Resume, false);
        const QPointer<KJob> live(job);
        const QString safeTitle = restricted
            ? QStringLiteral("Remplacement désactivé — conserver les deux éléments") : title;
        QMetaObject::invokeMethod(this, [=, this] {
            if (!live)
                return;
            auto *dialog = new KIO::RenameDialog(
                parentWindow ? parentWindow.data() : QApplication::activeWindow(),
                safeTitle, src, dest, options, sizeSrc, sizeDest,
                ctimeSrc, ctimeDest, mtimeSrc, mtimeDest);
            dialog->setAttribute(Qt::WA_DeleteOnClose);
            dialog->setWindowModality(Qt::WindowModal);
            QObject::connect(live.data(), &KJob::finished, dialog, [dialog] {
                dialog->blockSignals(true);
                dialog->reject();
            });
            QObject::connect(dialog, &QDialog::finished, this, [this, live, dialog, options, dest](int code) {
                if (!live)
                    return;
                auto result = static_cast<KIO::RenameDialog_Result>(code);
                QUrl renamed;
                // Defence in depth: even an unexpected dialog result may
                // never grant an overwrite or resume to the native job.
                switch (result) {
                case KIO::Result_Rename:
                case KIO::Result_AutoRename:
                    if (options.testFlag(KIO::RenameDialog_NoRename)) {
                        result = KIO::Result_Cancel;
                        break;
                    }
                    renamed = result == KIO::Result_AutoRename ? dialog->autoDestUrl() : dialog->newDestUrl();
                    if (!renamed.isValid() || renamed.isEmpty() || renamed == dest)
                        result = KIO::Result_Cancel;
                    break;
                case KIO::Result_Skip:
                case KIO::Result_AutoSkip:
                    if (!options.testFlag(KIO::RenameDialog_Skip))
                        result = KIO::Result_Cancel;
                    else
                        markSkipped(live.data());
                    break;
                case KIO::Result_Cancel:
                    break;
                default:
                    result = KIO::Result_Cancel;
                    break;
                }
                Q_EMIT askUserRenameResult(result, renamed, live.data());
            });
            dialog->show();
        }, Qt::QueuedConnection);
    }

private:
    void markSkipped(KJob *job)
    {
        if (job)
            job->setProperty("mirivueSkippedItem", true);
        if (aggregateJob)
            aggregateJob->setProperty("mirivueSkippedItem", true);
    }
    QPointer<QWidget> parentWindow;
    QPointer<KJob> aggregateJob;
};

class MirivueSafeTransferDelegate final : public KIO::JobUiDelegate
{
public:
    explicit MirivueSafeTransferDelegate(QWidget *window = nullptr, KJob *aggregate = nullptr)
        : KIO::JobUiDelegate(KJobUiDelegate::AutoHandlingEnabled, window,
                             {new MirivueSafeTransferHandler(window, aggregate)})
    {}
};

inline void mirivueProtectDropJob(KIO::DropJob *job, QWidget *window)
{
    job->setUiDelegate(new MirivueSafeTransferDelegate(window));
    const QPointer<QWidget> parent(window);
    // CopyJob is created by the native action chooser. Give the child its
    // own delegate as well; KIO could otherwise install a default handler.
    QObject::connect(job, &KIO::DropJob::copyJobStarted, job, [parent, job](KIO::CopyJob *copy) {
        copy->setUiDelegate(new MirivueSafeTransferDelegate(parent.data(), job));
    });
}
