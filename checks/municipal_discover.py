import concurrent.futures
import html
import json
import re
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from regional_htv import report_public_url

MEDIA = re.compile(r'https?://[A-Za-z0-9.-]+(?::\d+)?/[-a-zA-Z0-9._/:]+\.m3u8(?=[\s"\'<>{},;\]]|$)', re.I)

def discover(target):
    row = {k: target[k] for k in ("name", "province", "city")}
    try:
        page = target["page"]
        req = urllib.request.Request(page, headers={"User-Agent": "Public HLS availability check"})
        with urllib.request.urlopen(req, timeout=15) as response:
            raw = response.read(2_000_000).decode("utf-8", "replace")
        content = html.unescape(raw).replace(r"\/", "/").replace(r"\u002f", "/").replace(r"\u002F", "/")
        addresses = {}
        for match in MEDIA.finditer(content):
            url = match[0]
            path = urlsplit(url).path
            if not report_public_url(url) or len(url) > 162:
                continue
            if re.search(r"/(?:vod|ad|archive|replay|demo|test)/|(?:bunny|bigbuck)", path, re.I):
                continue
            adjacent = content[max(0, match.start()-240):match.end()+240]
            label_nearby = target["name"] in adjacent
            addresses[url] = addresses.get(url, False) or label_nearby
        row["candidates"] = [u for u, named in addresses.items() if named or len(addresses) == 1][:8]
        row["unsigned_embedded_links"] = len(addresses)
    except (OSError, ValueError) as e:
        row["failure"] = type(e).__name__
    print("CITY_DISCOVERY " + json.dumps(row, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(discover, json.loads(Path("checks/municipal-pages.json").read_text())))
