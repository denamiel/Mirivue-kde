// SPDX-FileCopyrightText: 2026 Mirivue contributors
// SPDX-License-Identifier: MIT
// Adapter around the public KF6 directory model; no Dolphin private code.
#include <KDirLister>
#include <KDirModel>
#include <KDirSortFilterProxyModel>
#include <QTreeView>
#include <QTimer>
#include <QUrl>

namespace {
class FolderTree : public QTreeView {
public:
    explicit FolderTree(QWidget *parent) : QTreeView(parent)
    {
        directory = new KDirModel(this);
        directory->dirLister()->setDirOnlyMode(true);
        directory->dirLister()->emitChanges();
        proxy = new KDirSortFilterProxyModel(this);
        proxy->setSourceModel(directory);
        proxy->sort(0, Qt::AscendingOrder);
        setModel(proxy);
        setHeaderHidden(true);
        for (int c = 1; c < proxy->columnCount(); ++c)
            hideColumn(c);
        setEditTriggers(QAbstractItemView::NoEditTriggers);
        setDragDropMode(QAbstractItemView::NoDragDrop);
        const auto queue = [this] { QTimer::singleShot(0, this, [this] { synchronize(); }); };
        connect(directory, &QAbstractItemModel::rowsInserted, this, queue);
        connect(directory, &QAbstractItemModel::modelReset, this, queue);
        connect(directory, &KDirModel::expand, this, [this](const QModelIndex &index) {
            const auto url = directory->itemForIndex(index).url();
            if (url.isParentOf(target))
                expand(proxy->mapFromSource(index));
            synchronize();
        });
    }

    void setPath(const QString &path)
    {
        const auto url = QUrl::fromLocalFile(path);
        if (!url.isValid() || !path.startsWith(QLatin1Char('/')))
            return;
        if (target != url) {
            target = url;
            requested = false;
        }
        if (!opened) {
            opened = true;
            directory->openUrl(root, KDirModel::ShowRoot);
        }
        synchronize();
    }

    void setHiddenFiles(bool hidden)
    {
        if (directory->dirLister()->showHiddenFiles() == hidden)
            return;
        directory->dirLister()->setShowHiddenFiles(hidden);
        directory->dirLister()->emitChanges();
        requested = false;
        synchronize();
    }

    QAbstractItemModel *sourceModel() const { return directory; }
    QAbstractItemModel *proxyModel() const { return proxy; }

    QByteArray currentPath() const
    {
        const auto index = proxy->mapToSource(currentIndex());
        return index.isValid() ? directory->itemForIndex(index).url().toLocalFile().toUtf8() : QByteArray();
    }

private:
    void synchronize()
    {
        if (!opened || target.isEmpty() || syncing)
            return;
        syncing = true;
        const auto index = proxy->mapFromSource(directory->indexForUrl(target));
        if (index.isValid()) {
            for (auto parent = index.parent(); parent.isValid(); parent = parent.parent())
                expand(parent);
            if (currentIndex() != index) {
                setCurrentIndex(index);
                scrollTo(index);
            }
        } else if (!requested && directory->indexForUrl(root).isValid()) {
            requested = true;
            directory->expandToUrl(target);
        }
        syncing = false;
    }

    KDirModel *directory;
    KDirSortFilterProxyModel *proxy;
    const QUrl root = QUrl::fromLocalFile(QStringLiteral("/"));
    QUrl target;
    bool opened = false;
    bool requested = false;
    bool syncing = false;
};
}

extern "C" {
void *mirivue_folder_tree_create(void *parent)
{
    return new FolderTree(static_cast<QWidget *>(parent));
}
void *mirivue_folder_tree_source_model(void *view)
{
    return static_cast<FolderTree *>(view)->sourceModel();
}
void *mirivue_folder_tree_proxy_model(void *view)
{
    return static_cast<FolderTree *>(view)->proxyModel();
}
void mirivue_folder_tree_set_path(void *view, const char *path)
{
    static_cast<FolderTree *>(view)->setPath(QString::fromUtf8(path));
}
void mirivue_folder_tree_set_hidden(void *view, int hidden)
{
    static_cast<FolderTree *>(view)->setHiddenFiles(hidden != 0);
}
const char *mirivue_folder_tree_current_path(void *view)
{
    static thread_local QByteArray path;
    path = static_cast<FolderTree *>(view)->currentPath();
    return path.constData();
}
}
