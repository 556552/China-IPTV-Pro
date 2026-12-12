"""Import iptv-org's public directory and rotate international routes through playback checks."""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import shutil
import tempfile
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cctv_htv import public_stream

ROOT = Path(__file__).resolve().parent / "dist"
API = "https://iptv-org.github.io/api/"
TERRITORIES = "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-localenames-full/main/zh/territories.json"
REGIONS = {"HK": "香港", "MO": "澳门", "TW": "台湾"}
PARTS = ("channels", "feeds", "countries", "streams", "blocklist")
INTERNATIONAL = re.compile(r"\binternational\b|\bCGTN\b|国际|國際", re.I)
ACCESS_PATH = re.compile(r"^/(?:live|movie|series)/[^/]+/[^/]+/\d+(?:\.\w+)?$|(?:auth|hdnts|sig|token|expires|password|username)=|eyJ[A-Za-z0-9_-]{15}|/(?:drm|widevine|playready)/", re.I)


def read_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "China-IPTV-Pro/catalog"})
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.load(response)


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def write_rows(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def classify(channel, feeds, country_name):
    cc = channel["country"]
    if cc != "CN" and cc not in REGIONS:
        return "foreign", "国外频道 · " + country_name
    # broadcast_area describes a feed's intended audience. A mere stream relay
    # or an English-language name alone does not indicate an international service.
    area_prefixes = ("c/", "ct/", "s/")
    abroad = any(code.startswith("r/") or (code.startswith(area_prefixes)
                 and code.split("/", 1)[1][:2] not in {"CN", *REGIONS})
                 for feed in feeds for code in feed["broadcast_area"])
    names = " ".join([channel["name"], *channel["alt_names"]])
    if abroad or INTERNATIONAL.search(names):
        return "international", "中国国际频道" + (" · " + REGIONS[cc] if cc in REGIONS else "")
    if cc in REGIONS:
        return "region", "港澳台 · " + REGIONS[cc]
    return "unassigned", "国内 · 层级待核实"


def route_allowed(row):
    url = row["url"]
    # The snapshot can be downloaded publicly. Keep standalone HTTP routes and
    # omit custom headers, signed links and credentials, including Xtream paths.
    try:
        return (not row.get("referrer") and not row.get("user_agent") and public_stream(url)
                and not ACCESS_PATH.search(unquote(urlsplit(url).path)))
    except ValueError:
        return False


def convert(data, translations):
    countries = {r["code"]: translations.get("GB" if r["code"] == "UK" else r["code"], r["name"])
                 for r in data["countries"]}
    by_channel = defaultdict(list)
    by_feed = {}
    for item in data["feeds"]:
        by_channel[item["channel"]].append(item)
        by_feed[item["channel"], item["id"]] = item
    channels = {}
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    for item in data["channels"]:
        if item["closed"] and item["closed"] <= today or item["launched"] and item["launched"] > today:
            continue
        key, name, cc = item["id"], item["name"], item["country"]
        aliases = [name, *item["alt_names"]]
        if cc == "CN" or cc in REGIONS:
            # Generic aliases such as “国际频道” can belong to several stations.
            name = next((n for n in aliases if re.search(r"[\u3400-\u9fff]", n)
                         and n not in ("国际频道", "國際頻道")), name)
        level, group = classify(item, by_channel[key], countries[cc])
        channels[key] = dict(id=key, name=name, aliases=list(dict.fromkeys(aliases)),
                             country=cc.lower(), level=level, group=group)
    blocked = {item["channel"] for item in data["blocklist"]}
    routes = {}
    for item in data["streams"]:
        key, feed, url = item["channel"], item["feed"], item["url"]
        if key not in channels or key in blocked or not route_allowed(item):
            continue
        fid = key + "@" + feed if feed else key
        route = {"id": fid, "url": url}
        version = by_feed.get((key, feed))
        if version and not version["is_main"]:
            route["feed_name"] = version["name"]
        elif feed and version is None:
            route["feed_name"] = feed
        if item["labels"]:
            route["flags"] = " ".join(item["labels"])
        routes[fid, url] = route
    return channels, routes


def refresh(root=ROOT, api=API, territories=TERRITORIES):
    endpoints = [api.rstrip("/") + "/" + part + ".json" for part in PARTS]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        *values, cldr = pool.map(read_json, [*endpoints, territories])
    if not all(isinstance(x, list) and x for x in values):
        raise ValueError("Incomplete iptv-org API response")
    data = dict(zip(PARTS, values))
    countries = cldr["main"]["zh"]["localeDisplayNames"]["territories"]
    channels, routes = convert(data, countries)
    if not channels or not routes:
        raise ValueError("Empty channel or route directory")
    root.mkdir(parents=True, exist_ok=True)
    # Validate all inputs before replacing either published snapshot.
    with tempfile.TemporaryDirectory(dir=root) as stage:
        files = {"world-channels.jsonl": (channels[k] for k in sorted(channels)),
                 "world-streams.jsonl": (routes[k] for k in sorted(routes))}
        for name, rows in files.items():
            write_rows(Path(stage) / name, rows)
        for name in files:
            (Path(stage) / name).replace(root / name)
    print(f"iptv-org: {len(channels)} current channels, {len(routes)} public candidate routes")


def load_channels(root=ROOT):
    return read_rows(root / "world-channels.jsonl")


def load_candidates(root=ROOT):
    channels = {c["id"]: c for c in load_channels(root)}
    for route in read_rows(root / "world-streams.jsonl"):
        c = channels.get(route["id"].partition("@")[0])
        if c:
            name = c["name"] + (" · " + route["feed_name"] if route.get("feed_name") else "")
            yield dict(id=route["id"], name=name, country=c["country"], group=c["group"],
                       level=c["level"], url=route["url"], flags=route.get("flags", ""),
                       extra=[], logo="", height=0, awaiting_decode=True)


def spread(rows):
    """Interleave countries across a stable cyclic list, preserving every route."""
    countries = defaultdict(list)
    for row in rows:
        countries[row["country"]].append(row)
    order = []
    for country, items in countries.items():
        items.sort(key=lambda item: (bool(item["flags"]), not item["url"].startswith("https://"),
                                     item["id"], item["url"]))
        for i, row in enumerate(items):
            order.append(((i + 0.5) / len(items), country, row))
    return [row for _, _, row in sorted(order, key=lambda x: x[:2])]


def window(rows, slot, size, stride):
    if not rows:
        return []
    start = (slot * stride) % len(rows)
    return [rows[(start + i) % len(rows)] for i in range(min(size, len(rows)))]


def select_routes(rows, winners, limit, slot):
    if limit < 1:
        return []
    # Reserve at least half of each audit for discovery, even once the number
    # of successful routes exceeds the audit budget. Both windows wrap around.
    keep = spread(r for r in rows if r["url"] in winners)
    fresh = spread(r for r in rows if r["url"] not in winners)
    if limit == 1 and keep and fresh:
        return window(keep if slot % 2 else fresh, slot // 2, 1, 1)
    new_quota = max(1, (limit + 1) // 2)
    keep_quota = min(max(limit - new_quota, limit - len(fresh)), len(keep))
    return (window(keep, slot, keep_quota, max(1, limit - new_quota))
            + window(fresh, slot, limit - keep_quota, new_quota))


def eligible(rows, existing):
    urls = set(existing)
    for row in rows:
        if row["level"] != "unassigned" and row["url"] not in urls:
            urls.add(row["url"])
            yield row


def audit_candidates(existing_urls=(), limit=None, root=ROOT, slot=None):
    if limit is None:
        limit = int(os.environ.get("WORLD_AUDIT_LIMIT", "160"))
    if slot is None:
        slot = int(time.time() // (6 * 3600))
    winners = set()
    for name in ("China-Verified.m3u", "World-Sample.m3u"):
        path = root / name
        if path.exists():
            winners.update(l for l in path.read_text(encoding="utf-8").splitlines()
                           if l.startswith(("https://", "http://")))
    return select_routes(list(eligible(load_candidates(root), existing_urls)), winners, limit, slot)


def check_sample(root=ROOT, limit=80):
    from audit import decode

    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to check the live sample")
    previous = root / "World-Sample.m3u"
    winners = set(previous.read_text(encoding="utf-8").splitlines()) if previous.exists() else set()
    rows = [r for r in eligible(load_candidates(root), ()) if r["url"].startswith("https://")
            and ".m3u8" in r["url"].lower() and not r["flags"] and r["level"] == "foreign"]
    batch = select_routes(rows, winners, limit, int(time.time() // (6 * 3600)))
    check_time = datetime.datetime.now(datetime.timezone.utc).isoformat()
    seconds = 8
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        tests = pool.map(lambda item: decode(([], item["url"]), seconds=seconds), batch)
        passed = [{k: row[k] for k in ("id", "name", "country", "group", "url")} | result
                  for row, result in zip(batch, tests)
                  if result["result"] == "passed" and result["hls_input"]]
    passed.sort(key=lambda x: (x["group"], x["name"], x["id"], x["url"]))
    evidence = dict(checked_at_utc=check_time, seconds=seconds, method="ffmpeg_realtime_hls_av",
                    checked=len(batch), lines=passed)
    (root / "world-live-check.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    lines = ["#EXTM3U"]
    for item in passed:
        name = item["name"].replace('"', "'").replace("\n", " ").replace("\r", " ")
        lines += [f'#EXTINF:-1 tvg-id="{item["id"]}" tvg-name="{name}" group-title="{item["group"]}",{name} [8秒音视频快检]', item["url"]]
    previous.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"International sample: {len(passed)}/{len(batch)} passed {seconds}s of live A/V decode")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--api", default=API)
    parser.add_argument("--territories", default=TERRITORIES)
    parser.add_argument("--check-sample", action="store_true")
    parser.add_argument("--sample-limit", default=80, type=int)
    args = parser.parse_args()
    if args.refresh:
        refresh(api=args.api, territories=args.territories)
    if args.check_sample:
        check_sample(limit=args.sample_limit)
    if not (args.refresh or args.check_sample):
        parser.error("select --refresh or --check-sample")