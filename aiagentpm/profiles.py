"""Local display preferences for each connection: a color, a dev server port and related links.

They stay in the local index. Nothing here is written to a connected repository.
"""

import json
import re
from urllib.parse import urlsplit

from .protocol import CREDENTIAL

# The site's colors, in its order: lime, pink and blue as in Track / Guide / Improve, then the other colors
# of its numbered examples. Each new connection takes the least used color, earliest first.
PALETTE = ('#c8f53c', '#ff5fa2', '#3acde9', '#ff9a3c', '#3ee0ff', '#a98bff', '#ff8174', '#4ae0ae', '#ffd23f')
COLOR = re.compile(r'#[0-9a-f]{6}\Z')
MAX_LINKS = 20
MAX_LABEL = 80
MAX_NAME = 120
MAX_URL = 2048


def next_color(db):
    used = [row[0] for row in db.execute('SELECT color FROM repositories WHERE color IS NOT NULL')]
    return min(PALETTE, key=lambda color: (used.count(color), PALETTE.index(color)))


def custom_names(db):
    """Local display names that replace the name in .aiagentpm/project.md, by repository ID."""
    return {row[0]: row[1] for row in db.execute(
        "SELECT id,json_extract(profile,'$.name') FROM repositories WHERE json_type(profile,'$.name')='text'")}


def decoded(row):
    """Return a repository row with its profile as an object."""
    item = dict(row)
    try:
        profile = json.loads(item.get('profile') or '{}')
    except ValueError:
        profile = {}
    item['profile'] = profile if isinstance(profile, dict) else {}
    return item


def web_url(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_URL:
        raise ValueError('Enter each link as a full http or https address.')
    value = value.strip()
    if any(not char.isprintable() or char.isspace() for char in value) or CREDENTIAL.search(value):
        raise ValueError('Links cannot contain spaces, control characters or credentials.')
    try:
        parts = urlsplit(value)
        parts.port
    except ValueError:
        raise ValueError('Enter each link as a full http or https address.') from None
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        raise ValueError('Enter each link as a full http or https address.')
    if parts.username is not None or parts.password is not None:
        raise ValueError('Links cannot include a user name or password.')
    return value


def clean(body):
    """Validate a profile update and return (color, profile)."""
    name = body.get('name') or ''
    if not isinstance(name, str) or len(name.strip()) > MAX_NAME or any(not c.isprintable() for c in name):
        raise ValueError(f'Use a display name of at most {MAX_NAME} printable characters.')
    color = body.get('color')
    if not isinstance(color, str) or not COLOR.match(color.lower()):
        raise ValueError('Choose a color written as #rrggbb.')
    port = body.get('port')
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('Use a port from 1 to 65535, or leave it empty.')
    links = body.get('links', [])
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        raise ValueError(f'Add at most {MAX_LINKS} links.')
    cleaned = []
    for link in links:
        if not isinstance(link, dict):
            raise ValueError('Each link needs a label and an address.')
        label = link.get('label') or ''
        if not isinstance(label, str) or len(label) > MAX_LABEL or any(not c.isprintable() for c in label):
            raise ValueError(f'Use link labels of at most {MAX_LABEL} printable characters.')
        url = web_url(link.get('url'))
        cleaned.append({'label': label.strip() or urlsplit(url).hostname, 'url': url})
    profile = {'links': cleaned}
    if name.strip():
        profile['name'] = name.strip()
    if port is not None:
        profile['port'] = port
    return color.lower(), profile
