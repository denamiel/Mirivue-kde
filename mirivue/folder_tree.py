"""Native KF6 folder tree, with a Qt fallback for unsupported sessions."""
import ctypes
import os

import shiboken6
from PySide6.QtCore import QAbstractItemModel, QDir, QSortFilterProxyModel
from PySide6.QtWidgets import QAbstractItemView, QFileSystemModel, QTreeView

from .platform_services import services


class FolderTree:
    def __init__(self, parent, navigate):
        self.native = False
        self.opened = False
        self.model = None
        self.library = None
        path = services.tool_path('libmirivue-kio-places-widget.so')
        if (services.name == 'linux' and path
                and os.environ.get('QT_QPA_PLATFORM', '').casefold() not in {'offscreen', 'minimal'}):
            try:
                self.library = ctypes.CDLL(path)
                create = self.library.mirivue_folder_tree_create
                create.argtypes = [ctypes.c_void_p]
                create.restype = ctypes.c_void_p
                self.library.mirivue_folder_tree_set_path.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
                self.library.mirivue_folder_tree_set_hidden.argtypes = [ctypes.c_void_p, ctypes.c_int]
                self.library.mirivue_folder_tree_current_path.argtypes = [ctypes.c_void_p]
                self.library.mirivue_folder_tree_current_path.restype = ctypes.c_char_p
                source = self.library.mirivue_folder_tree_source_model
                source.argtypes = [ctypes.c_void_p]
                source.restype = ctypes.c_void_p
                proxy = self.library.mirivue_folder_tree_proxy_model
                proxy.argtypes = [ctypes.c_void_p]
                proxy.restype = ctypes.c_void_p
                self.pointer = create(shiboken6.getCppPointer(parent)[0])
                if not self.pointer:
                    raise RuntimeError('KDirModel returned no tree')
                self.widget = shiboken6.wrapInstance(self.pointer, QTreeView)
                # C++ owns both models. Retain the Python wrappers explicitly:
                # chained temporary model()/sourceModel() wrappers can invalidate
                # the source wrapper on destruction in Shiboken.
                self.model = shiboken6.wrapInstance(proxy(self.pointer), QSortFilterProxyModel)
                self.source_model = shiboken6.wrapInstance(source(self.pointer), QAbstractItemModel)
                self.native = True
            except (AttributeError, OSError, RuntimeError, ValueError) as error:
                from .diagnostics import native_fallback
                native_fallback('KDirModel', error)
        if not self.native:
            self.widget = QTreeView(parent)
            self.model = QFileSystemModel(self.widget)
            self.model.setReadOnly(True)
            self.widget.setModel(self.model)
            self.widget.setHeaderHidden(True)
            for column in range(1, self.model.columnCount()):
                self.widget.hideColumn(column)
        self.widget.setMinimumWidth(180)
        self.widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.widget.clicked.connect(lambda index: self._activate(navigate, index))

    def _activate(self, navigate, index):
        path = self.current_path() if self.native else self.model.filePath(index)
        if path:
            navigate(path)

    def set_hidden(self, hidden):
        if self.native:
            self.library.mirivue_folder_tree_set_hidden(self.pointer, int(hidden))
        else:
            flags = QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot
            if hidden:
                flags |= QDir.Filter.Hidden
            if self.model.filter() != flags:
                self.model.setFilter(flags)

    def set_path(self, folder):
        # The previous sidebar was local-only. Mounted/remote URLs must not
        # initiate a second authentication or network listing via the tree.
        if not folder or not os.path.isabs(str(folder)):
            return
        if self.native:
            self.library.mirivue_folder_tree_set_path(self.pointer, os.fsencode(folder))
        else:
            if not self.opened:
                self.opened = True
                self.model.setRootPath('/')
            index = self.model.index(str(folder))
            self.widget.setCurrentIndex(index)
            self.widget.scrollTo(index)

    def current_path(self):
        if self.native:
            return os.fsdecode(self.library.mirivue_folder_tree_current_path(self.pointer) or b'')
        return self.model.filePath(self.widget.currentIndex())
