"""Recognize the public provider's station identifier without treating its rotating URLs as interchangeable."""
import hashlib
import re

FAVOURITE = re.compile(r"https://iptv-search\.com/live/fav/[A-Za-z0-9]{32}/([0-9a-f]{8})")

def station_key(name, url):
    match = FAVOURITE.fullmatch(url)
    if not match or not name:
        return None
    return f"{match[1]}:{name}"

def catalog_name(info):
    match = re.search(r'(?:^|\s)tvg-name="([^"]+)"', info)
    return match[1] if match else info.split(",", 1)[-1]

def published_favourites(path):
    """First (preferred) exact address per provider station in the published TV subscription."""
    found = {}
    if not path.exists():
        return found
    info = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("#EXTINF:"):
            info = line
        elif info and line.startswith("https://"):
            key = station_key(catalog_name(info), line)
            if key:
                found.setdefault(key, line)
            info = ""
    return found

def station_history(rows, passed):
    keys = set()
    for meta, url in rows:
        key = station_key(catalog_name(meta[0]), url)
        if key and hashlib.sha256(url.encode()).hexdigest() in passed:
            keys.add(key)
    return sorted(keys)
