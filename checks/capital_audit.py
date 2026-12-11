import concurrent.futures
import hashlib
import json
import sys
from pathlib import Path

import audit
from cctv_htv import public_stream

def check(item):
    name, url = item["name"], item["url"]
    if not public_stream(url):
        return
    outcome = audit.staged_decode(([f"#EXTINF:-1,{name}"], url))
    print("CAPITAL_RESULT " + json.dumps({"sha256": hashlib.sha256(url.encode()).hexdigest(),
        "name": name, "test": outcome}, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    candidates = json.loads(Path("checks/capital-candidates.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as workers:
        list(workers.map(check, candidates[int(sys.argv[1])::25]))
