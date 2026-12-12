"""Recheck HTTP routes at publication time without replaying the full media audit."""
import collections
import concurrent.futures
import datetime
import errno
import hashlib
import http.client
import json
import os
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

CANDIDATE_PLAYLIST = "audit-candidates.m3u"


def url_digest(url):
    return hashlib.sha256(url.encode()).hexdigest()


def check_connection(record, timeout):
    meta, url = record
    headers = {"User-Agent": "Lavf/61"}
    for option in meta[1:]:
        if option.startswith("#EXTVLCOPT:http-user-agent="):
            headers["User-Agent"] = option.split("=", 1)[1]
        elif option.startswith("#EXTVLCOPT:http-referrer="):
            headers["Referer"] = option.split("=", 1)[1]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            head = response.read(512).lstrip()
            mime_type = response.headers.get_content_type()
        if not head:
            return "empty_response"
        if head.lower().startswith((b"<!doctype html", b"<html")) or (mime_type == "text/html" and head.startswith(b"<")):
            return "html_instead_of_media"
        if mime_type == "application/json" or head.startswith((b"{", b"[")) and mime_type.startswith("text/"):
            return "unexpected_response"
        return "reached"
    except urllib.error.HTTPError as exc:
        return f"http_{exc.code}"
    except (OSError, ValueError, http.client.HTTPException) as exc:
        cause = getattr(exc, "reason", exc)
        if getattr(cause, "errno", None) == errno.ECONNREFUSED:
            return "connection_refused"
        if isinstance(cause, (TimeoutError, socket.timeout)):
            return "timeout"
        return "unconfirmed"


def check_origin(records, timeout):
    # One request at a time per origin; defer the rest after a rate-limit response.
    results = {}
    limited = False
    for record in records:
        state = "deferred_after_429" if limited else check_connection(record, timeout)
        limited = limited or state == "http_429"
        results[url_digest(record[1])] = state
    return results


def check_routes(root, rows, results):
    """Keep original decode evidence while limiting exports to reachable routes."""
    excluded, candidates = {}, {}
    for record, result in zip(rows, results, strict=True):
        url = record[1]
        reason = result["long_test"]["result"] if result["result"] == "passed" else result["result"]
        if reason == "connection_refused" or reason.startswith("http_"):
            excluded[url_digest(url)] = reason
        elif result["result"] == "passed" and url.startswith(("http://", "https://")):
            candidates.setdefault(url, record)
    origins = collections.defaultdict(list)
    for url, record in candidates.items():
        parsed = urlsplit(url)
        origins[(parsed.scheme, parsed.netloc)].append(record)
    counts = collections.Counter()
    workers = int(os.environ.get("IPTV_CONNECTION_WORKERS", 24))
    timeout = float(os.environ.get("IPTV_CONNECTION_TIMEOUT", 5))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for group in pool.map(lambda rows: check_origin(rows, timeout), origins.values()):
            counts.update(group.values())
            excluded.update((key, state) for key, state in group.items() if state != "reached")
    report = {
        "checked_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "method": "Publication-network HTTP GET and response prefix check after the playback audit. Failed and deferred routes are held until the next run.",
        "eligible_http_routes": len(candidates), "checked_http_routes": len(candidates) - counts["deferred_after_429"],
        "http_results": dict(sorted(counts.items())), "excluded_url_sha256": dict(sorted(excluded.items())),
    }
    (root / "connection-check.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return excluded