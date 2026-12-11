import concurrent.futures
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

import audit
from regional_htv import report_public_url

def av_details(url):
    try:
        cp = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height", "-of", "json", url],
                            capture_output=True, text=True, timeout=14, check=True)
        return json.loads(cp.stdout).get("streams", [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return []

def avc_variants(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HTV playlist compatibility check"})
        with urllib.request.urlopen(req, timeout=12) as response:
            lines = response.read(65536).decode("utf-8", "replace").splitlines()
            final = response.geturl()
        if not report_public_url(final) or not lines or not lines[0].startswith("#EXTM3U"):
            return []
        return [child for meta, link in zip(lines, lines[1:])
                if meta.startswith("#EXT-X-STREAM-INF:") and "avc1" in meta.lower()
                and link and not link.startswith("#")
                and report_public_url(child := urljoin(final, link))][:2]
    except (ValueError, OSError):
        return []

def check(item):
    url = item["url"]
    if not report_public_url(url):
        return
    record = [f'#EXTINF:-1,{item["name"]}']
    first = audit.staged_decode((record, url))
    outcomes = [(url, first)]
    if first["long_test"]["result"] == "passed" and not first["long_test"].get("tv_media_compatible"):
        for child in avc_variants(url):
            outcomes.append((child, audit.staged_decode((record, child))))
    for address, test in outcomes:
        result = {k: item[k] for k in ("name", "province", "city", "source")}
        result.update(url=address, test=test)
        if test["long_test"]["result"] == "passed" and not test["long_test"].get("tv_media_compatible"):
            result["streams"] = av_details(address)
        print("CITY_RESULT " + json.dumps(result, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    candidates = json.loads(Path("checks/municipal-candidates.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(check, candidates[int(sys.argv[1])::14]))
