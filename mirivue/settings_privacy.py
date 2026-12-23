"""Keep KIO authentication data out of Mirivue's persistent locations."""
import json
import re


# Only touch the authority. Re-encoding a whole URL can change escaped paths,
# queries or fragments. A local filename containing ':' or '@' is not a URL.
_CREDENTIALS = re.compile(r'^([a-zA-Z][a-zA-Z0-9+.-]*://)([^:/?#@]*):[^/?#]*@')


def saved_location(value):
    if not isinstance(value, str) or '@' not in value:
        return value
    return _CREDENTIALS.sub(lambda m: m[1] + (m[2] + '@' if m[2] else ''), value)


def clean_locations(value):
    """Clean URL values and URL keys without changing live session objects."""
    if isinstance(value, dict):
        return {saved_location(k): clean_locations(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_locations(v) for v in value]
    return saved_location(value)


def clean_saved_settings(settings):
    # Read only location-bearing preferences. Leave opaque Qt state untouched.
    changed = False
    for key in settings.allKeys():
        encoded = key in ('session/tabs-v1', 'favorites/labels') or key.startswith('library-v1/')
        if not (encoded or key in ('folder', 'startup/path', 'favorites/paths',
                                    'view/folder-styles-v1', 'view/folder-modes-v1')
                or (key.startswith('panes/') and key.endswith('-folder'))):
            continue
        old = settings.value(key)
        if encoded and isinstance(old, str):
            if '://' not in old or '@' not in old:
                continue
            try:
                data = json.loads(old)
                clean = clean_locations(data)
            except (ValueError, RecursionError):
                continue
            if data == clean:
                continue
            new = json.dumps(clean, ensure_ascii=False)
        else:
            new = clean_locations(old)
        if new != old:
            settings.setValue(key, new)
            changed = True
    if changed:
        settings.sync()
