# SPDX-FileCopyrightText: 2026 Mirivue contributors
# SPDX-License-Identifier: MIT
"""Validate a remote KIO delta against its current inventory before editing Qt."""
from PySide6.QtCore import QUrl
from .metadata import remote_entry


def remote_delta_row(folder, item):
    """Only direct SMB/SFTP children, with exact encoded identities."""
    root, url = QUrl(str(folder)), QUrl(item['url'])
    encoded = QUrl.ComponentFormattingOption.FullyEncoded
    if (root.scheme() not in ('smb', 'sftp') or not root.isValid()
            or not url.isValid() or url.hasQuery() or url.hasFragment()
            or root.hasQuery() or root.hasFragment()):
        raise ValueError('Unsupported KIO delta')
    # Preserve encoded path segments: a literal %2F must never become a
    # separator. Ambiguous names, redirections and renamed entries rescan.
    path = url.path(encoded)
    flags = QUrl.UrlFormattingOption.RemoveFilename | QUrl.UrlFormattingOption.StripTrailingSlash
    parent = url.adjusted(QUrl.ComponentFormattingOption(flags.value))
    root_flags = QUrl.ComponentFormattingOption(QUrl.UrlFormattingOption.StripTrailingSlash.value)
    if (parent != root.adjusted(root_flags)
            or not path or path.endswith('/') or url.fileName() != item['realName']
            or '/' in item['realName'] or item['realName'] in ('', '.', '..', '.hidden')
            or not isinstance(item.get('name'), str) or not item['name']
            or type(item.get('hidden')) is not bool
            or type(item.get('directory')) is not bool):
        raise ValueError('Inconsistent KIO delta')
    return remote_entry(item['url'], item['name'], item['directory'], item.get('size', 0),
                        item.get('modified', 0), item.get('mime', ''),
                        accessed=item.get('accessed', 0), original_path=item.get('originalPath', ''),
                        deleted=item.get('deleted', ''), local_path=item.get('localPath', ''),
                        hidden=item['hidden'], real_name=item['realName'], remote_link=bool(item.get('link')))


def remote_delta_plan(folder, entries, lookup):
    """Return final edits or None for a rescan; never mutate during validation.

    Existing rows can contain UI information. Compare the inventory facts
    only; unchanged notifications leave the original object untouched.
    """
    if entries is None or len(entries) > 256:
        return None
    original, current = {}, {}

    def facts(row):
        return (row.path, row.real_name, row.is_dir, row.remote_link, row.is_hidden, row.values[0],
                row.sort_values[1] if not row.is_dir else None, row.modified_ns)

    try:
        for event in entries:
            op = event['op']
            before = remote_delta_row(folder, event['before']) if op != 'add' else None
            after = remote_delta_row(folder, event['after']) if op != 'remove' else None
            if op not in ('add', 'remove', 'refresh'):
                return None
            path = (before or after).path
            if after is not None and after.path != path:
                return None
            if path not in current:
                original[path] = current[path] = lookup(path)
            previous = current[path]
            if before is None:
                if previous is not None or original[path] is not None:
                    return None
            elif previous is None or facts(previous) != facts(before):
                return None
            if before is not None and after is not None:
                # A changed type or hidden membership requires reconciliation.
                if (before.is_dir, before.remote_link, before.is_hidden) != (after.is_dir, after.remote_link, after.is_hidden):
                    return None
                if event['before'] == event['after']:
                    continue
                # A remote row enriched after listing must not silently lose
                # those facts. The established refresh path handles that case.
                if (previous.metadata_loaded or previous.personal_label
                        or previous.file_signature is not None):
                    return None
            current[path] = after
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    for path, row in current.items():
        previous = original[path]
        if (previous is not None and row is not None
                and (previous.is_hidden, previous.is_dir) != (row.is_hidden, row.is_dir)):
            return None
    return {path: row for path, row in current.items() if row is not original[path]}


def local_delta_paths(folder, entries):
    """Extract exact local direct-child identities, or require reconciliation."""
    from pathlib import Path
    if entries is None or len(entries) > 256:
        return None
    root = Path(folder)
    paths = set()
    try:
        for event in entries:
            keys = {'add': ('after',), 'remove': ('before',),
                    'refresh': ('before', 'after')}[event['op']]
            for key in keys:
                item = event[key]
                url = QUrl(item['url'])
                if not url.isValid() or not url.isLocalFile() or url.hasQuery() or url.hasFragment():
                    return None
                path = Path(url.toLocalFile())
                if (path.parent != root or path.name != item['realName']
                        or path.name in ('', '.', '..', '.hidden')):
                    return None
                paths.add(path)
    except (ValueError, KeyError, TypeError):
        return None
    return paths
