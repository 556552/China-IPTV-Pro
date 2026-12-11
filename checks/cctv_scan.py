import concurrent.futures
import hashlib
import json
import sys
from pathlib import Path

import audit

def check(item):
    url = item["url"]
    test = audit.staged_decode(([f'#EXTINF:-1,{item["name"]}'], url))
    print("CCTV_RESULT " + json.dumps({
        "sha256": hashlib.sha256(url.encode()).hexdigest(),
        "name": item["name"],
        "test": test,
    }, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    rows = json.loads(Path("checks/cctv-candidates.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(check, rows[int(sys.argv[1])::20]))
