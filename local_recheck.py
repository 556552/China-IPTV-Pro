"""Publish previously withheld or new routes only after a fresh full short decode."""
import argparse
import collections
import concurrent.futures
import datetime
import json
import pathlib
import re
from urllib.parse import urlsplit

import audit
from catalog import ATTR, group_title, load_catalog
from route_health import check_connection, url_digest


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def inspect_connections(rows, timeout):
    # Serialize the short HTTP requests per origin; stop on the first rate limit.
    limited = False
    for meta, url in rows:
        when = now()
        state = "deferred_after_429" if limited else check_connection((meta, url), timeout)
        limited = limited or state == "http_429"
        yield url_digest(url), {"checked_at_utc": None if state == "deferred_after_429" else when,
                                "connection": state}


def measure(rows, workers, timeout, observed=None):
    observed = {} if observed is None else observed
    origins = collections.defaultdict(list)
    for digest, row in rows.items():
        if digest not in observed:
            origins[urlsplit(row[1]).netloc].append(row)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for group in pool.map(lambda group: list(inspect_connections(group, timeout)), origins.values()):
            observed.update(group)
        # Decode a bounded batch at a time. A rate limit suppresses subsequent batches.
        ready = [d for d in rows if observed[d]["connection"] == "reached" and "decode" not in observed[d]]
        limited = set()
        for offset in range(0, len(ready), workers):
            batch = []
            for digest in ready[offset:offset + workers]:
                if urlsplit(rows[digest][1]).netloc in limited:
                    observed[digest]["decode_deferred"] = True
                else:
                    batch.append(digest)
            for digest, result in zip(batch, pool.map(lambda d: audit.decode(rows[d]), batch)):
                observed[digest].update(decode=result, decoded_at_utc=now())
                if result["result"] == "http_429":
                    limited.add(urlsplit(rows[digest][1]).netloc)
    return observed


def load_records(paths):
    rows = {}
    for path in paths:
        for meta, url in audit.records(path, allow_empty=True):
            if url.startswith(("http://", "https://")):
                rows.setdefault(url_digest(url), (meta, url))
    return rows


def publish(root, rows, observed, prior):
    catalog = load_catalog()
    published = []
    details = {}
    for digest in sorted(rows.keys() | prior.keys()):
        row = rows.get(digest)
        item = dict(observed.get(digest, {"checked_at_utc": None, "connection": "candidate_unavailable"}))
        if digest in prior:
            item["previous_reason"] = prior[digest]
        if row:
            meta, url = row
            match = re.search(r'tvg-name="([^"]+)"', meta[0])
            item["name"] = match[1] if match else meta[0].rsplit(",", 1)[-1]
        if item.get("decode", {}).get("result") == "passed" and row:
            item["status"] = "recovered" if digest in prior else "newly_verified"
            attrs = dict(ATTR.findall(meta[0]))
            station = catalog.rows[catalog.resolve(attrs.get("tvg-id", ""), item["name"], attrs.get("group-title", ""))]
            if station["level"] in ("city", "county"):
                item["group"] = group_title(station)
                tag = re.sub(r' group-title="[^"]*"', '', meta[0]).replace("#EXTINF:-1", f'#EXTINF:-1 group-title="{item["group"]}"', 1)
                published.append(([tag, *meta[1:]], url))
        elif not item.get("checked_at_utc") or item.get("decode_deferred"):
            item["status"] = "pending"
        else:
            item["status"] = "failed"
        details[digest] = item
    lines = ["#EXTM3U"]
    for meta, url in published:
        lines.extend([meta[0] + " [60秒音视频复检]", *meta[1:], url])
    report = {
        "checked_at_utc": now(), "decode_seconds": audit.SECONDS, "previous_routes": len(prior),
        "published_local_routes": len(published),
        "counts": dict(collections.Counter(x["status"] for x in details.values())), "lines": details,
    }
    (root / "Local-Recheck.m3u").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "local-recheck.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidates", type=pathlib.Path, nargs="+", help="targeted candidate M3U files")
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path("dist"))
    parser.add_argument("--prior", type=pathlib.Path, default=pathlib.Path("dist/connection-check.json"))
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout", type=float, default=5)
    args = parser.parse_args()
    rows = load_records(args.candidates)
    prior = json.loads(args.prior.read_text(encoding="utf-8"))["excluded_url_sha256"]
    observed = measure(rows, args.workers, args.timeout)
    report = publish(args.root, rows, observed, prior)
    print(report["counts"])


if __name__ == "__main__":
    main()