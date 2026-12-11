"""Add verified CCTV broadcasts to the HTV subscription."""
import ipaddress
import re
from urllib.parse import urlsplit

GROUP = "央视频道"
LABELS = {
    "1": "综合", "2": "财经", "3": "综艺", "4": "中文国际",
    "4eu": "中文国际欧洲", "4us": "中文国际美洲",
    "5": "体育", "5+": "体育赛事", "6": "电影", "7": "国防军事",
    "8": "电视剧", "9": "纪录", "10": "科教", "11": "戏曲", "12": "社会与法",
    "13": "新闻", "14": "少儿", "15": "音乐", "16": "奥林匹克", "17": "农业农村",
}
CHANNEL = re.compile(r"^CCTV[-_ ]?(1[0-7]|[1-9])(?:\s*(\+|Plus))?(?![\dK])", re.I)
TVG_NAME = re.compile(r'(?:^|\s)tvg-name="([^"]+)"')
FEATURED_GROUP = re.compile(r'group-title="精选\d+台"')

def channel_id(name):
    match = CHANNEL.match(name.strip())
    if not match:
        return None
    number, suffix = match.groups()
    if suffix:
        return "5+" if number == "5" else None
    if number == "4":
        if re.search(r"美洲|[（(]美[）)]|America", name, re.I):
            return "4us"
        if re.search(r"欧洲|[（(]欧[）)]|Europe", name, re.I):
            return "4eu"
    return number

def display_name(key):
    return f"CCTV-{key[:1] if key in ('4us', '4eu') else key} {LABELS[key]}"

def public_stream(url):
    parts = urlsplit(url)
    host = parts.hostname
    if (parts.scheme not in ("http", "https") or not host
            or parts.username or parts.password or parts.query or parts.fragment
            or ";" in url or any(c.isspace() for c in url)):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith((".localhost", ".local", ".lan", ".internal"))

def publish(path, records, results, reachable=(), featured_reachable=()):
    """Prefer mainland-tested HLS routes and keep up to three per station."""
    routes = {}
    for (metadata, url), tested in zip(records, results, strict=True):
        info = metadata[0]
        match = TVG_NAME.search(info)
        name = match[1] if match else info.rsplit(",", 1)[-1]
        key = channel_id(name)
        if not key or len(metadata) != 1 or "非全天" in info or not public_stream(url):
            continue
        # Known duplicate catalogs occasionally label a 5+ relay as CCTV-5.
        if key == "5" and re.search(r"cctv[-_]?5(?:p|plus|%2b|\+)", urlsplit(url).path, re.I):
            continue
        video = tested["long_test"]
        if not (tested["result"] == video["result"] == "passed"
                and video.get("hls_input") and video.get("tv_media_compatible")
                and video["audio_output"] and video["video_frames"] > 0
                and video["decoded_seconds"] >= 300):
            continue
        gap = max(tested["max_progress_gap_seconds"], video["max_progress_gap_seconds"])
        startup = max(tested["first_progress_seconds"], video["first_progress_seconds"])
        if gap > 5 or startup >= 12:
            continue
        routes.setdefault(key, {})[url] = (url not in reachable, not url.startswith("https://"), gap, startup)

    source = path.read_text(encoding="utf-8").splitlines()
    original = []
    for info, url in zip(source[1::2], source[2::2], strict=True):
        name = info.split(",", 1)[1]
        key = channel_id(name)
        if not key or (key not in routes and f'group-title="{GROUP}"' not in info):
            original.append((info, url))
    new_rows = []
    for key in LABELS:
        group = routes.get(key, {})
        seen_hosts = set()
        for url in sorted(group, key=group.get):
            host = urlsplit(url).hostname
            if host in seen_hosts:
                continue
            seen_hosts.add(host)
            new_rows.append((f'#EXTINF:-1 group-title="{GROUP}",{display_name(key)}', url))
            if len(seen_hosts) == 3:
                break
    new_urls = {url for _, url in new_rows}
    # URLs copied from the existing subscription can contain expiring access parameters.
    # Publish independently playable URLs without those parameters.
    remaining = [(info, url) for info, url in original if url not in new_urls and public_stream(url)]
    featured = {}
    for info, url in remaining:
        if FEATURED_GROUP.search(info):
            featured.setdefault(info.split(",", 1)[1], url)
    rows = new_rows + [(FEATURED_GROUP.sub(f'group-title="精选{len(featured)}台"', info), url)
                       for info, url in remaining]
    names = {info.split(",", 1)[1] for info, _ in rows}
    path.write_bytes(("\n".join(["#EXTM3U", *(line for row in rows for line in row)]) + "\n").encode("utf-8"))
    return {
        "cctv_channels": len(routes),
        "cctv_missing": [display_name(k) for k in LABELS if k not in routes],
        "featured_channels": len(featured),
        "featured_cn_manifest_checked": sum(url in featured_reachable for url in featured.values()),
        "lines": len(rows), "channels": len(names),
    }
