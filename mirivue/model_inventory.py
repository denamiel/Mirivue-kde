# SPDX-FileCopyrightText: 2026 Mirivue contributors
# SPDX-License-Identifier: MIT
"""Indices and aggregate facts following the file model's Qt notifications."""
from PySide6.QtCore import QModelIndex, Qt


class ModelInventory:
    def restore_cached_row(self, cached):
        hidden = self.hidden_rows.get(cached.path)
        positions = [None] if hidden is not None else self.positions_for_path(cached.path)
        for index in positions:
            row = hidden if index is None else self.rows[index]
            if row.metadata_loaded or not row.is_hidden or row.file_signature != cached.file_signature:
                continue
            cached.duplicate_group = row.duplicate_group
            cached.personal_label = row.personal_label
            cached.personal_label_color = row.personal_label_color
            if index is None:
                self.hidden_rows[cached.path] = cached
                return
            self.rows[index] = cached
            self.dataChanged.emit(self.index(index, 0), self.index(index, self.columnCount() - 1))

    def inventory_rows(self):
        yield from self.rows
        yield from self.hidden_rows.values()

    def remove_paths(self, paths):
        paths = set(paths)
        for path in paths:
            self.hidden_rows.pop(path, None)
            self.row_icons.pop(path, None)
            self.preliminary.pop(path, None)
            self.thumbnails.pop(path, None)
        # A visibility toggle can hide thousands of adjacent rows at once.
        end = len(self.rows)
        while end:
            if self.rows[end - 1].path not in paths:
                end -= 1
                continue
            start = end - 1
            while start and self.rows[start - 1].path in paths:
                start -= 1
            self.beginRemoveRows(QModelIndex(), start, end - 1)
            del self.rows[start:end]
            self.endRemoveRows()
            end = start
        self.preliminary = {row.path: i for i, row in enumerate(self.rows) if row.path in self.preliminary}

    def clear(self):
        self.beginResetModel()
        self.rows.clear()
        self.hidden_rows.clear()
        self.deferred_media.clear()
        self.complete_inventory = False
        self.preliminary.clear()
        self.thumbnails.clear()
        self.row_icons.clear()
        self.endResetModel()

    def init_inventory(self):
        self.hidden_rows = {}
        self.deferred_media = set()
        self.complete_inventory = False
        self._path_positions = {}
        self._indexed_paths = []
        self._incomplete_flags = []
        self._incomplete_count = 0
        self._inventory_dirty = False
        self.modelReset.connect(self.invalidate_inventory)
        self.rowsRemoved.connect(self.invalidate_inventory)
        self.rowsInserted.connect(self.inventory_inserted)
        self.dataChanged.connect(self.inventory_changed)

    def invalidate_inventory(self, *_args):
        # A batch of removals can shift every remaining index. Rebuild once
        # when next requested, rather than after every individual removal.
        self._inventory_dirty = True
        self._path_positions.clear()
        self._indexed_paths.clear()
        self._incomplete_flags.clear()
        self._incomplete_count = 0

    def _ensure_inventory(self):
        if not self._inventory_dirty and len(self._indexed_paths) == len(self.rows):
            return
        self._path_positions = {}
        self._indexed_paths = []
        self._incomplete_flags = []
        self._incomplete_count = 0
        for index, row in enumerate(self.rows):
            self._append_inventory(index, row)
        self._inventory_dirty = False

    def _append_inventory(self, index, row):
        path = getattr(row, 'path', None)
        self._indexed_paths.append(path)
        if path is not None:
            self._path_positions.setdefault(path, set()).add(index)
        incomplete = self.inventory_is_incomplete(row)
        self._incomplete_flags.append(incomplete)
        self._incomplete_count += incomplete

    def inventory_inserted(self, parent, first, last):
        if self._inventory_dirty or first != len(self._indexed_paths):
            self.invalidate_inventory()
            return
        for index in range(first, last + 1):
            self._append_inventory(index, self.rows[index])

    def reindex_row(self, index):
        self._ensure_inventory()
        old = self._indexed_paths[index]
        row = self.rows[index]
        path = getattr(row, 'path', None)
        if old != path:
            positions = self._path_positions.get(old)
            if positions is not None:
                positions.discard(index)
                if not positions:
                    self._path_positions.pop(old)
            if path is not None:
                self._path_positions.setdefault(path, set()).add(index)
            self._indexed_paths[index] = path
        incomplete = self.inventory_is_incomplete(row)
        self._incomplete_count += incomplete - self._incomplete_flags[index]
        self._incomplete_flags[index] = incomplete

    def inventory_changed(self, first, last, roles=()):
        if not first.isValid() or not last.isValid():
            return
        # Preview/theme changes do not change media completeness or identity.
        if roles and all(role in (Qt.ItemDataRole.DecorationRole,
                                  Qt.ItemDataRole.ForegroundRole,
                                  Qt.ItemDataRole.BackgroundRole,
                                  Qt.ItemDataRole.FontRole) for role in roles):
            return
        self._ensure_inventory()
        for index in range(first.row(), last.row() + 1):
            self.reindex_row(index)

    def positions_for_path(self, path):
        self._ensure_inventory()
        return tuple(sorted(self._path_positions.get(path, ())))

    @property
    def incomplete_count(self):
        self._ensure_inventory()
        return self._incomplete_count
