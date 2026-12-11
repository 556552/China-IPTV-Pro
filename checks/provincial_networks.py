import concurrent.futures
import hashlib
import json
import sys
from pathlib import Path

import audit
from regional_htv import report_public_url

def check(candidate):
    name, url = candidate["name"], candidate["url"]
    if not report_public_url(url):
        return
    result = audit.staged_decode(([f"#EXTINF:-1,{name}"], url))
    print("PROVINCE_RESULT " + json.dumps({
        "name": name,
        "province": candidate["province"],
        "sha256": hashlib.sha256(url.encode()).hexdigest(),
        "test": result,
    }, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    candidates = json.loads(Path("checks/provincial-candidates.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(check, candidates[int(sys.argv[1])::24]))
