import concurrent.futures
import hashlib
import json
import sys
from pathlib import Path
import audit

def measure(item):
    url = item["url"]
    assert hashlib.sha256(url.encode()).hexdigest() == item["hash"]
    meta = [f'#EXTINF:-1,{item["name"]}']
    rounds = []
    for _ in range(2 if item["kind"] == "current" else 1):
        result = audit.staged_decode((meta, url))
        rounds.append(result)
        short, long = result, result["long_test"]
        if not (long["result"] == "passed" and long.get("tv_media_compatible") and
                long.get("hls_input") and long["decoded_seconds"] >= 300 and
                max(short["first_progress_seconds"], long["first_progress_seconds"]) < 12):
            break
    print("HTV_MEASURE " + json.dumps({"hash": item["hash"], "rounds": rounds},separators=(",",":")),flush=True)

if __name__ == "__main__":
    targets = json.loads(Path("checks/rotation-targets.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(measure, targets[int(sys.argv[1])::32]))
