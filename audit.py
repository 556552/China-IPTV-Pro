"""Strict per-line live decoding audit. No claim of TV/device playback."""
import concurrent.futures as cf
import datetime, hashlib, json, math, os, pathlib, re, selectors, subprocess, sys, tempfile, time
from urllib.parse import urlsplit
from htv_routes import catalog_name, published_favourites, station_history, station_key

ROOT = pathlib.Path("dist")
SECONDS = 60
LONG_SECONDS = 300
MAX_GAP = 5
MAX_STARTUP = 18
SILENCE_DB = -60
POLICY_VERSION = 3
# Version 2 used the same playback gates with a stricter startup deadline.
COMPATIBLE_HISTORY_POLICIES = {2, POLICY_VERSION}
WORKERS = 4
SHARDS = 50

def records(path):
    data = path.read_text(encoding="utf-8-sig").splitlines()
    if not data or data[0] != "#EXTM3U":
        raise ValueError("Invalid M3U header")
    result, pending = [], None
    for line in data[1:]:
        line = line.strip()
        if line.startswith("#EXTINF:"):
            if pending is not None:
                raise ValueError("Missing stream URL")
            pending = [line]
        elif pending is not None and line.startswith("#"):
            pending.append(line)
        elif line and not line.startswith("#"):
            if pending is None or not line.startswith(("http://", "https://", "rtmp://", "rtmps://")):
                raise ValueError("Invalid M3U record")
            result.append((pending, line))
            pending = None
    if pending is not None or not result:
        raise ValueError("Incomplete or empty playlist")
    return result

def track_complete(path, seconds):
    # Inspect timestamps before the muxer can pad video or hide a missing track.
    previous = None
    with path.open(encoding="utf-8") as stamps:
        for line in stamps:
            if not line.startswith("frame:"):
                continue
            stamp = float(line.split("pts_time:", 1)[1])
            if not math.isfinite(stamp) or stamp - (previous or 0) > MAX_GAP:
                return False
            if previous is not None and stamp < previous:
                return False
            previous = stamp
    return previous is not None and previous >= seconds - 0.5


def tv_media_compatible(info):
    """Match the first mapped video and audio streams in FFmpeg input metadata."""
    source = info.split(b"Input #0, ", 1)[-1].split(b"Output #0, ", 1)[0]
    video = re.search(rb"(?m)^\s*Stream #0:\d+[^\n]*?: Video: (\w+)([^\n]*)", source)
    audio = re.search(rb"(?m)^\s*Stream #0:\d+[^\n]*?: Audio: (\w+)", source)
    size = re.search(rb"\b(\d+)x(\d+)\b", video[2]) if video else None
    return bool(video and audio and video[1] == b"h264" and audio[1] == b"aac"
                and size and int(size[1]) <= 1920 and int(size[2]) <= 1080)


def decode(record, seconds=SECONDS, realtime=True):
    meta, url = record
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-nostats",
           "-xerror", "-progress", "pipe:1", "-stats_period", "1"]
    if url.startswith(("http://", "https://")):
        cmd += ["-rw_timeout", "12000000"]
        for line in meta[1:]:
            if line.startswith("#EXTVLCOPT:http-user-agent="):
                cmd += ["-user_agent", line.split("=", 1)[1].removeprefix("#EXTVLCOPT:http-user-agent=")]
            elif line.startswith("#EXTVLCOPT:http-referrer="):
                cmd += ["-referer", line.split("=", 1)[1]]
    if realtime:
        cmd += ["-readrate", "1"]
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = os.path.abspath(url)
    video_filter = (f"trim=duration={seconds},freezedetect=n=-60dB:d={MAX_GAP},"
                    "metadata=add:key=audit:value=1,metadata=print:key=audit:file=video.pts")
    audio_filter = (f"atrim=duration={seconds},silencedetect=n={SILENCE_DB}dB:d={MAX_GAP},"
                    "ametadata=add:key=audit:value=1,ametadata=print:key=audit:file=audio.pts")
    cmd += ["-threads", "1", "-i", url, "-map", "0:v:0", "-map", "0:a:0",
            "-vf", video_filter, "-af", audio_filter,
            "-t", str(seconds), "-threads", "1", "-c:v", "wrapped_avframe",
            "-c:a", "pcm_s16le", "-f", "null", "-"]
    start = time.monotonic()
    last, media, frames, max_gap = start, 0, 0, 0.0
    first_progress = None
    reason, rc = "decoder_error", -1
    audio = compatible = hls_input = False
    try:
        with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as errors:
            with subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=errors) as p:
                try:
                    with selectors.DefaultSelector() as sel:
                        sel.register(p.stdout, selectors.EVENT_READ)
                        buf = b""
                        while True:
                            now = time.monotonic()
                            if now - start > seconds + 55:
                                reason = "overall_timeout"; break
                            timeout = MAX_GAP if first_progress is not None else MAX_STARTUP
                            if now - last >= timeout:
                                if media > 0: max_gap = max(max_gap, now - last)
                                reason = "progress_stalled" if media > 0 else "startup_timeout"; break
                            events = sel.select(timeout=min(1, timeout - (now - last)))
                            if not events:
                                if p.poll() is not None: break
                                continue
                            chunk = os.read(p.stdout.fileno(), 65536)
                            if not chunk: break
                            buf += chunk
                            while b"\n" in buf:
                                raw, buf = buf.split(b"\n", 1)
                                key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
                                if key == "frame" and value.strip().isdigit():
                                    frames = max(frames, int(value))
                                if key == "out_time_us":
                                    try: t = int(value)
                                    except ValueError: continue
                                    if t > media:
                                        if first_progress is None: first_progress = time.monotonic() - start
                                        if media > 0: max_gap = max(max_gap, time.monotonic() - last)
                                        media, last = t, time.monotonic()
                        if p.poll() is None:
                            if reason in ("overall_timeout", "progress_stalled", "startup_timeout"):
                                p.kill()
                            else:
                                try: p.wait(timeout=5)
                                except subprocess.TimeoutExpired: p.kill()
                        rc = p.wait()
                finally:
                    if p.poll() is None: p.kill(); p.wait()
            errors.seek(0)
            input_log = errors.read(65536)
            compatible = tv_media_compatible(input_log)
            hls_input = bool(re.search(rb'(?m)^Input #0, (?:hls|applehttp),', input_log))
            errors.seek(0)
            silent = frozen = False
            for line in errors:
                match = re.search(rb"audio:\s*([0-9.]+)\s*(?:KiB|kB|B)", line, flags=re.I)
                if match and float(match[1]) > 0:
                    audio = True
                if b"silencedetect" in line and b"silence_start:" in line:
                    silent = True
                if b"freezedetect" in line and b"freeze_start:" in line:
                    frozen = True
            if rc == 0 and reason == "decoder_error":
                if first_progress is None or first_progress > MAX_STARTUP:
                    reason = "startup_timeout"
                elif max_gap > MAX_GAP:
                    reason = "progress_stalled"
                elif silent:
                    reason = "sustained_silence"
                elif frozen:
                    reason = "frozen_video"
                elif not track_complete(pathlib.Path(work)/"audio.pts", seconds):
                    reason = "audio_discontinuity"
                elif not track_complete(pathlib.Path(work)/"video.pts", seconds):
                    reason = "video_discontinuity"
                elif (media >= (seconds - 0.5) * 1000000 and frames >= seconds * 5
                      and audio and (not realtime or time.monotonic()-start >= seconds-2)):
                    reason = "passed"
                else:
                    reason = "insufficient_decoded_media"
    except (OSError, ValueError, subprocess.SubprocessError):
        audio = False
        reason = "test_error"
    return {"result":reason,"decoded_seconds":round(media/1000000,2),
            "video_frames":frames,"audio_output":audio,"tv_media_compatible":compatible,"hls_input":hls_input,"elapsed_seconds":round(time.monotonic()-start,2),
            "max_progress_gap_seconds":round(max_gap,2),
            "first_progress_seconds":round(first_progress,2) if first_progress is not None else None}

def staged_decode(record):
    result=decode(record)
    result["long_test"]=decode(record,seconds=LONG_SECONDS) if result["result"]=="passed" else {"result":"not_eligible"}
    return result

def publish(name, records_, results, global_only=False, label="60秒解码通过", always_create=False):
    lines = ["#EXTM3U"]; seen = set()
    for (meta, url), result in zip(records_, results):
        if result["result"] != "passed": continue
        if global_only and "区域限制" in meta[0]: continue
        if "非全天" in meta[0]: continue
        match=re.search(r'tvg-id="([^"]*)"',meta[0])
        channel_id=match.group(1).split("@")[0] if match else ""
        match_name=re.search(r'tvg-name="([^"]*)"',meta[0])
        key=(channel_id or (match_name.group(1) if match_name else meta[0].rsplit(",",1)[-1]),url)
        if key in seen: continue
        seen.add(key)
        title = re.sub(r" · 线路(\d+)\]", r" · 线路\1]", meta[0])
        title = title.replace("本轮未通过",label).replace("待解码",label).replace("线·探测通过","线·"+label)
        if label not in title: title += " ["+label+"]"
        lines.extend([title,*meta[1:],url])
    path=ROOT/name
    if not seen and not always_create and not path.exists():
        return {"status":"not_created","lines":0}
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")
    return {"status":"updated" if seen else "empty","lines":len(seen)}

def shard_ids():
    return list(range(SHARDS))


def shard_indices(total, index):
    if not 0 <= index < SHARDS:
        raise ValueError("Invalid shard index")
    return range(index, total, SHARDS)


def good_htv_round(result):
    long = result.get("long_test", {})
    return (result.get("result") == "passed" and long.get("result") == "passed"
            and long.get("tv_media_compatible") and long.get("hls_input")
            and result.get("audio_output") and long.get("audio_output")
            and result.get("video_frames", 0) > 0 and long.get("video_frames", 0) > 0
            and result["decoded_seconds"] >= SECONDS and long["decoded_seconds"] >= LONG_SECONDS
            and max(result["max_progress_gap_seconds"], long["max_progress_gap_seconds"]) <= MAX_GAP
            and max(result["first_progress_seconds"], long["first_progress_seconds"]) < 12)


def rotation_rechecks(root, rows, now):
    path = root / "stability-history.json"
    history = json.loads(path.read_text(encoding="utf-8"))["runs"] if path.exists() else []
    previous = history[-2:]
    if len(previous) < 2 or any(r.get("policy_version") not in COMPATIBLE_HISTORY_POLICIES
                                or not datetime.timedelta() <= now - datetime.datetime.fromisoformat(r["checked_at_utc"])
                                <= datetime.timedelta(days=7) for r in previous):
        return set()
    established = set.intersection(*(set(r.get("passed_tv_favourites", [])) for r in previous))
    served = published_favourites(root / "China-300s-TV.m3u")
    already_passed = set.intersection(*(set(r["passed_300s"]) for r in previous))
    already_passed.update(htv_history_passes(history[-3:]))
    targets = set()
    for meta, url in rows:
        key = station_key(catalog_name(meta[0]), url)
        if key in established and key in served and served[key] != url:
            digest = hashlib.sha256(url.encode()).hexdigest()
            if digest not in already_passed:
                targets.add(url)
    return targets


def audit_candidate(record, rotated):
    result = staged_decode(record)
    if record[1] in rotated and good_htv_round(result):
        result["htv_rechecks"] = []
        for _ in range(2):
            test = staged_decode(record)
            result["htv_rechecks"].append(test)
            if not good_htv_round(test):
                break
    return result


def htv_history_passes(recent):
    """Each exact URL needs actual tests. A later missed or failed full round breaks its streak."""
    if len(recent) != 3 or any(r.get("policy_version") not in COMPATIBLE_HISTORY_POLICIES for r in recent):
        return set()
    clean = [(set(r["passed_300s"]) | set(r.get("htv_supplemental_passes", [])))
             - set(r.get("htv_recheck_failures", [])) for r in recent]
    direct = set.intersection(*clean)
    extra = set()
    for run, passed in zip(recent, clean):
        extra.intersection_update(passed)
        extra.update(passed.intersection(run.get("htv_exact_rechecks", [])))
    return direct | extra


def run_shard(index):
    path = ROOT/"China-All.m3u"
    rows = records(path)
    selected = shard_indices(len(rows), index)
    rotated = rotation_rechecks(ROOT, rows, datetime.datetime.now(datetime.timezone.utc))
    results = {}
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(audit_candidate, rows[i], rotated):i for i in selected}
        for f in cf.as_completed(futures):
            results[str(futures[f])] = f.result()
            if len(results)%5 == 0 or len(results)==len(selected):
                print(f"Shard {index}: audited {len(results)}/{len(selected)}",flush=True)
    assert len(results)==len(selected)
    output=pathlib.Path("shard-results")
    output.mkdir(exist_ok=True)
    (output/f"shard-{index}.json").write_text(json.dumps({"shard":index,"input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"total":len(rows),"results":results}),encoding="utf-8")


def tv_url_compatible(record, observed_hls=False):
    meta, url = record
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return (parsed.scheme == "https" and bool(parsed.hostname)
            and not parsed.username and not parsed.password
            and (observed_hls or parsed.path.lower().endswith(".m3u8")) and len(meta) == 1
            and ";" not in url and not any(c.isspace() for c in url)
            and "非全天" not in meta[0])


def export_tv_playlists(root, rows, short_results, long_results):
    """Stable TV imports, kept separate from the strict five-minute tier."""
    if len(rows) != len(short_results) or len(rows) != len(long_results):
        raise ValueError("TV results do not match input rows")
    preferred, fallback = [], []
    for record, short, long in zip(rows, short_results, long_results):
        tested = long if long["result"] == "passed" else short
        if not tv_url_compatible(record, tested.get("hls_input", False)):
            continue
        if long["result"] == "passed":
            if long.get("tv_media_compatible"):
                preferred.append(record)
        elif short["result"] == "passed" and short.get("tv_media_compatible"):
            fallback.append(record)

    def write_pair(stem, playable):
        m3u, txt = ["#EXTM3U"], ["全部频道,#genre#"]
        seen, stations = set(), {}
        for (info,), url in playable:
            match = re.search(r'(?:^|\s)tvg-name="([^"]+)"', info)
            name = re.sub(r"[,，]+", " ", match[1] if match else info.rsplit(",",1)[-1]).strip()
            key = re.sub(r"[\s_-]+|超高清|高清|标清", "", name).casefold()
            if not key or url in seen:
                continue
            if key not in stations:
                stations[key] = name
            seen.add(url)
            # Identical display names let HTV merge the tested backup URLs.
            label = stations[key]
            m3u.extend([f'#EXTINF:-1 group-title="全部频道",{label}', url])
            if "," not in url:
                txt.append(f"{label},{url}")
        outputs = {}
        for ext, lines, count in (("m3u", m3u, len(seen)), ("txt", txt, len(txt)-1)):
            path = root / f"{stem}.{ext}"
            path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
            channels = len(stations) if ext == "m3u" else len({line.split(",",1)[0] for line in txt[1:]})
            outputs[path.name] = {"status": "updated" if count else "empty", "lines": count, "channels": channels}
        return outputs

    outputs = write_pair("China-TV", preferred + fallback)
    outputs.update(write_pair("China-300s-TV", preferred))
    return outputs


def prioritize_htv(root, details, premium, now, excluded=(), retained=()):
    """Publish at most 100 triple-tested stations first, with all other verified entries retained."""
    path = root / "China-300s-TV.m3u"
    playable = records(path) if path.read_bytes() != b"#EXTM3U\n" else []
    by_digest = {
        line["url_sha256"]: line for line in details
        if line["result"] == "passed" and line["long_test"]["result"] == "passed"
        and line["long_test"].get("tv_media_compatible")
    }
    listed = {url for _, url in playable}
    for name, url, result in retained:
        digest = hashlib.sha256(url.encode()).hexdigest()
        by_digest[digest] = result
        if url not in listed:
            playable.append(([f"#EXTINF:-1,{name}"], url))
            listed.add(url)
    checks = {}
    evidence_path = root / "htv-mainland-check.json"
    if evidence_path.exists():
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        for digest, observation in evidence["lines"].items():
            checked = datetime.datetime.fromisoformat(observation.get("checked_at_utc", evidence["checked_at_utc"]))
            if datetime.timedelta() <= now - checked <= datetime.timedelta(days=2):
                checks[digest] = observation

    groups = {}
    for (info,), url in playable:
        name = info.split(",", 1)[1]
        digest = hashlib.sha256(url.encode()).hexdigest()
        if digest in excluded or digest not in by_digest:
            continue
        line = by_digest[digest]
        long = line["long_test"]
        startup = max(line["first_progress_seconds"], long["first_progress_seconds"])
        gap = max(line["max_progress_gap_seconds"], long["max_progress_gap_seconds"])
        state = checks.get(digest, {}).get("state")
        eligible = (digest in premium and long["decoded_seconds"] >= LONG_SECONDS
                    and gap <= MAX_GAP and startup < 12 and state != "failed")
        rank = (not eligible, state != "reachable", state == "failed", gap, startup)
        groups.setdefault(name, []).append((rank, url))
    for routes in groups.values():
        routes.sort(key=lambda entry: entry[0])

    aliases = {
        "CCTV-4 America": "CCTV-4 中文国际美洲",
        "CGTN": "中国国际电视台",
        "CGTN English": "中国国际电视台",
        "CGTN Documentary": "CGTN 纪录频道",
        "CGTN纪录": "CGTN 纪录频道",
        "CGTN西语": "CGTN Spanish",
        "CGTN阿语": "CGTN Arabic",
        "Harbin Comprehensive News Channel": "哈尔滨新闻综合",
        "哈尔滨新闻": "哈尔滨新闻综合",
        "Harbin Movie Channel": "哈尔滨影视",
        "Siping TV": "四平新闻综合",
        "南京教科频道": "南京教科",
        "海南广播电视总台少儿频道": "海南少儿",
        "海南广播电视总台新闻频道": "海南新闻",
        "陕西秦腔频道": "陕西秦腔",
        "广安公共频道": "广安公共",
        "成都简阳新闻综合": "简阳新闻综合",
    }
    featured = []
    station_keys = set()
    for name in sorted(groups, key=lambda n: (groups[n][0][0], n)):
        rank = groups[name][0][0]
        key = re.sub(r"[\s_-]+|超高清|高清|标清", "", aliases.get(name, name)).casefold()
        if rank[0] or key in station_keys or re.search(r"购物|慢直播", name):
            continue
        featured.append(name)
        station_keys.add(key)
        if len(featured) == 100:
            break
    chosen = set(featured)
    lines = ["#EXTM3U"]
    for group, members in ((f"精选{len(featured)}台", featured),
                           ("其他已验证", [name for name in groups if name not in chosen])):
        for name in members:
            for _, url in groups[name]:
                lines.extend([f'#EXTINF:-1 group-title="{group}",{name}', url])
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return {"status": "updated" if groups else "empty", "channels": len(groups),
            "lines": sum(len(routes) for routes in groups.values()), "featured_channels": len(featured),
            "featured_cn_manifest_checked": sum(not groups[name][0][0][1] for name in featured)}


def refresh_htv(root, now):
    """Apply independent address rechecks to their originating full audit without changing that audit's inputs."""
    receipt = json.loads((root / "htv-address-rechecks.json").read_text())
    history_path = root / "stability-history.json"
    report_path = root / "playback-audit.json"
    history = json.loads(history_path.read_text())
    recent = history["runs"][-3:]
    report = json.loads(report_path.read_text())
    catalog = root / "China-All.m3u"
    checked = datetime.datetime.fromisoformat(receipt["checked_at_utc"])
    if (len(recent) != 3 or recent[-1]["run_id"] != receipt["base_run_id"]
            or any(r.get("policy_version") not in COMPATIBLE_HISTORY_POLICIES for r in recent)
            or receipt["policy_version"] != POLICY_VERSION
            or not datetime.datetime.fromisoformat(recent[-1]["checked_at_utc"]) <= checked <= now
            or now - checked > datetime.timedelta(days=7)
            or hashlib.sha256(catalog.read_bytes()).hexdigest() != report["input_sha256"]):
        raise ValueError("Address rechecks do not match the current full audit")
    rows = records(catalog)
    tested = {}
    listed_names = set()
    for (meta, url), result in zip(rows, report["lines"], strict=True):
        key = station_key(catalog_name(meta[0]), url)
        if key:
            digest = hashlib.sha256(url.encode()).hexdigest()
            if digest != result["url_sha256"]:
                raise ValueError("Playback evidence belongs to another URL")
            tested[digest] = (key, result)
            listed_names.add(key)
    established = set.intersection(*(set(r["passed_tv_favourites"]) for r in recent[:-1]))
    previous_exact = set.intersection(*(set(r["passed_300s"]) for r in recent[:-1]))
    latest = recent[-1]
    verified = set(latest.get("htv_exact_rechecks", []))
    failures = set(latest.get("htv_recheck_failures", []))
    retained = []
    seen = set()
    for item in receipt["lines"]:
        url, name = item["url"], item["name"]
        digest = hashlib.sha256(url.encode()).hexdigest()
        key = station_key(name, url)
        if digest in seen or digest != item["sha256"] or key not in established or key not in listed_names:
            raise ValueError("Unexpected provider station in address rechecks")
        seen.add(digest)
        rounds = item["rounds"]
        if digest in tested:
            recorded_key, baseline = tested[digest]
            if key != recorded_key:
                raise ValueError("Address recheck station does not match the full audit")
            if not (good_htv_round(baseline) and len(rounds) == 2 and all(map(good_htv_round, rounds))):
                failures.add(digest)
                verified.discard(digest)
                continue
            verified.add(digest)
        elif digest in previous_exact and len(rounds) == 1 and good_htv_round(rounds[0]):
            retained.append((name, url, rounds[0]))
    latest["htv_exact_rechecks"] = sorted(verified)
    latest["htv_recheck_failures"] = sorted(failures)
    latest["htv_supplemental_passes"] = sorted(hashlib.sha256(url.encode()).hexdigest() for _, url, _ in retained)
    out = report["outputs"]["China-300s-TV.m3u"]
    out.update(prioritize_htv(root, report["lines"], htv_history_passes(recent), now, failures, retained))
    out["supplemental_run_id"] = receipt["run_id"]
    out["supplemental_checked_at_utc"] = receipt["checked_at_utc"]
    history_path.write_text(json.dumps(history, ensure_ascii=False, separators=(",", ":")) + "\n")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return out


def main():
    path = ROOT/"China-All.m3u"
    rows = records(path)
    fingerprint=hashlib.sha256(path.read_bytes()).hexdigest()
    merged={}
    for index in shard_ids():
        part=json.loads((pathlib.Path("shard-results")/f"shard-{index}.json").read_text(encoding="utf-8"))
        if part["shard"]!=index or part["total"]!=len(rows) or part["input_sha256"]!=fingerprint:
            raise ValueError("Shard input mismatch")
        expected=set(shard_indices(len(rows),index))
        if set(map(int,part["results"]))!=expected or any(i in merged for i in expected):
            raise ValueError("Missing, duplicated or unexpected audit results")
        merged.update({int(i):v for i,v in part["results"].items()})
    if set(merged)!=set(range(len(rows))):
        raise ValueError("Incomplete audit; refusing to publish")
    results=[merged[i] for i in range(len(rows))]
    print(f"Audited {len(results)}/{len(rows)} (all shards verified)",flush=True)
    details=[]
    for i, ((meta,url),result) in enumerate(zip(rows,results),1):
        details.append({"line":i,"name":meta[0].rsplit(",",1)[-1],
                        "url_sha256":hashlib.sha256(url.encode()).hexdigest(),**result})
    passed=sum(x["result"]=="passed" for x in results)
    summary={"checked_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
             "total":len(rows),"passed":passed,"not_passed":len(rows)-passed,
             "policy_version":POLICY_VERSION,"seconds_target":SECONDS,"max_progress_gap_seconds":MAX_GAP,
             "max_startup_seconds":MAX_STARTUP,"silence_threshold_db":SILENCE_DB,
             "silence_freeze_seconds":MAX_GAP,"outputs":{},"lines":details,
             "scope":"Cloud runner real-time-paced decoding, video and audio output, progress timeout. Not a guarantee of uninterrupted playback, correct content or home TV compatibility."}
    summary["outputs"]["China-Verified.m3u"]=publish("China-Verified.m3u",rows,results)
    summary["outputs"]["China-Verified-Global.m3u"]=publish("China-Verified-Global.m3u",rows,results,True)
    now=datetime.datetime.now(datetime.timezone.utc)
    run_id=os.environ.get("GITHUB_RUN_ID") or now.isoformat()
    history_path=ROOT/"stability-history.json"
    history=json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else {"runs":[]}
    cutoff=now-datetime.timedelta(days=7)
    history["runs"]=[r for r in history["runs"] if datetime.datetime.fromisoformat(r["checked_at_utc"])>=cutoff and r["run_id"]!=run_id]
    history["runs"].sort(key=lambda r:r["checked_at_utc"])
    long_results=[x["long_test"] for x in results]
    ids=[hashlib.sha256(url.encode()).hexdigest() for _,url in rows]
    long_pass={h for h,x in zip(ids,long_results) if x["result"]=="passed"}
    tv_pass = {digest for digest, test in zip(ids, long_results)
               if test["result"] == "passed" and test.get("tv_media_compatible") and test.get("hls_input")}
    rechecked = {digest for digest, test in zip(ids, results) if good_htv_round(test)
                 and len(test.get("htv_rechecks", [])) == 2 and all(map(good_htv_round, test["htv_rechecks"]))}
    recheck_failures = {digest for digest, test in zip(ids, results) if test.get("htv_rechecks") and digest not in rechecked}
    history["runs"].append({"run_id": run_id, "checked_at_utc": now.isoformat(), "policy_version": POLICY_VERSION,
                            "passed_300s": sorted(long_pass), "candidates": len(rows),
                            "passed_tv_favourites": station_history(rows, tv_pass),
                            "htv_exact_rechecks": sorted(rechecked), "htv_recheck_failures": sorted(recheck_failures)})
    (ROOT/"stability-history.json").write_text(json.dumps(history,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    recent=history["runs"][-3:]
    current_policy_runs = [r for r in history["runs"] if r.get("policy_version") in COMPATIBLE_HISTORY_POLICIES]
    premium = set()
    if len(recent)==3 and all(r.get("policy_version") in COMPATIBLE_HISTORY_POLICIES for r in recent):
        premium = set.intersection(*(set(r["passed_300s"]) for r in recent))
    ranked=sorted(range(len(rows)),key=lambda i:(-sum(ids[i] in r["passed_300s"] for r in current_policy_runs),long_results[i].get("max_progress_gap_seconds",999),long_results[i].get("first_progress_seconds") or 999))
    ranked_rows=[rows[i] for i in ranked]
    ranked_long=[long_results[i] for i in ranked]
    premium_results=[long_results[i] if ids[i] in premium else {"result":"not_qualified"} for i in ranked]
    summary["long_test"]={"seconds_target":LONG_SECONDS,"max_progress_gap_seconds":MAX_GAP,"eligible":passed,"tested":sum(x["result"]!="not_eligible" for x in long_results),"passed":sum(x["result"]=="passed" for x in long_results),"distinct_history_runs":len(current_policy_runs),"three_consecutive_pass_urls":len(premium)}
    summary["outputs"]["China-300s.m3u"]=publish("China-300s.m3u",ranked_rows,ranked_long,label="300秒解码通过")
    summary["outputs"].update(export_tv_playlists(ROOT, ranked_rows, [results[i] for i in ranked], ranked_long))
    summary["outputs"]["China-300s-TV.m3u"].update(prioritize_htv(ROOT, details, htv_history_passes(recent), now, recheck_failures))
    summary["outputs"]["China-Premium.m3u"]=publish("China-Premium.m3u",ranked_rows,premium_results,label="连续3轮300秒通过",always_create=True)
    (ROOT/"playback-audit.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print({k:v for k,v in summary.items() if k!="lines"},flush=True)

def self_test():
    assert shard_ids() == list(range(50))
    for total in (0, 1, 49, 50, 51, 2422):
        parts = [shard_indices(total, i) for i in shard_ids()]
        assert sorted(j for part in parts for j in part) == list(range(total))
        assert max(map(len, parts)) - min(map(len, parts)) <= 1
    for invalid in (-1, 50):
        try:
            shard_indices(2422, invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("Out-of-range shard was accepted")
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d)/"clip.mkv"
        motion = "testsrc2=size=160x120:rate=15"
        tone = "sine=frequency=440"
        for video, sound, expected in (
            (motion, tone, "passed"),
            (motion, "anullsrc=r=44100:cl=mono", "sustained_silence"),
            ("color=blue:size=160x120:rate=15", tone, "frozen_video"),
            (motion, tone + ":duration=2", "audio_discontinuity"),
            (motion + ":duration=2", tone, "video_discontinuity"),
        ):
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",video,
                            "-f","lavfi","-i",sound,"-t","8","-c:v","mpeg4",
                            "-c:a","pcm_s16le",str(p)],check=True)
            result=decode((["#EXTINF:-1,Test"],str(p)),seconds=8,realtime=False)
            assert result["result"]==expected,(expected,result)
        bad=decode((["#EXTINF:-1,Missing"],str(p)+".missing"),seconds=3,realtime=False)
        assert bad["result"]!="passed",bad

        playlist=pathlib.Path(d)/"China-Premium.m3u"
        assert publish(playlist, [], [])=={"status":"not_created","lines":0}
        assert not playlist.exists()
        rows=[(["#EXTINF:-1,Test"],"https://example.invalid/live")]
        assert publish(playlist, rows, [{"result":"passed"}])["lines"]==1
        assert publish(playlist, rows, [{"result":"not_qualified"}])=={"status":"empty","lines":0}
        assert playlist.read_text()=="#EXTM3U\n"

        root = pathlib.Path(d)
        healthy = {"result": "passed", "tv_media_compatible": True}
        other_codec = {"result": "passed", "tv_media_compatible": False}
        nope = {"result": "not_eligible"}
        supported = '#EXTINF:-1 tvg-name="台,一",台一'
        test_rows = [
            ([supported], "https://example.invalid/a.m3u8"),
            ([supported], "https://example.invalid/b.M3U8?token=1"),
            ([supported], "https://example.invalid/a.m3u8"),
            ([supported, "#EXTVLCOPT:http-referrer=https://example.invalid/"], "https://example.invalid/options.m3u8"),
            ([supported], "rtmp://example.invalid/a.m3u8"),
            ([supported], "http://example.invalid/a.m3u8"),
            ([supported], "https://example.invalid/s.flv"),
            ([supported], "https://example.invalid/codec.m3u8"),
            ([supported], "https://example.invalid/with-comma.m3u8?a=1,2"),
            ([supported + " 非全天"], "https://example.invalid/region.m3u8"),
            ([supported], "https://example.invalid/stale.m3u8"),
        ]
        outputs = export_tv_playlists(root, test_rows, [healthy]*7+[other_codec, healthy, healthy, nope],
                                      [healthy]+[nope]*10)
        assert outputs["China-TV.m3u"]["lines"] == 3
        assert outputs["China-TV.txt"]["lines"] == 2
        assert outputs["China-300s-TV.m3u"]["lines"] == 1
        assert (root/"China-TV.txt").read_text().splitlines() == [
            "全部频道,#genre#", "台 一,https://example.invalid/a.m3u8",
            "台 一,https://example.invalid/b.M3U8?token=1"]
        assert len(records(root/"China-TV.m3u")) == 3
        assert b"\r" not in (root/"China-TV.m3u").read_bytes()
        assert outputs["China-TV.m3u"]["channels"] == 1
        assert tv_url_compatible(([supported], "https://example.invalid/live"), observed_hls=True)
        assert all(o["lines"] == 0 for o in export_tv_playlists(root, [], [], []).values())
        assert (root/"China-300s-TV.m3u").read_bytes() == b"#EXTM3U\n"
        assert (root/"China-300s-TV.txt").read_text().splitlines() == ["全部频道,#genre#"]
        assert publish(root/"never-published.m3u", [], [], always_create=True) == {"status":"empty","lines":0}

        names = ["CGTN", "中国国际电视台", "湖南卫视", "湖南卫视"] + [f"Station {i}" for i in range(100)]
        routes = [([f"#EXTINF:-1,{name}"], f"https://example.invalid/{i}.m3u8")
                  for i, name in enumerate(names)]
        timing = dict(healthy, first_progress_seconds=1.0, max_progress_gap_seconds=2.0,
                      decoded_seconds=300.0)
        details = [dict(timing, url_sha256=hashlib.sha256(url.encode()).hexdigest(),
                        long_test=timing) for _, url in routes]
        export_tv_playlists(root, routes, [timing] * len(routes), [timing] * len(routes))
        all_pass = {line["url_sha256"] for line in details}
        now = datetime.datetime.now(datetime.timezone.utc)
        counts = prioritize_htv(root, details, all_pass, now)
        selected = [meta[0].split(",", 1)[1] for meta, _ in records(root/"China-300s-TV.m3u")
                    if 'group-title="精选100台"' in meta[0]]
        assert counts["featured_channels"] == len(set(selected)) == 100
        assert len(set(selected) & {"CGTN", "中国国际电视台"}) <= 1
        assert len(records(root/"China-300s-TV.m3u")) == len(routes)
        assert prioritize_htv(root, details, set(), now)["featured_channels"] == 0
        export_tv_playlists(root, [], [], [])
        assert prioritize_htv(root, [], set(), now)["featured_channels"] == 0

        # A rotated provider address only earns HTV history from its own checks.
        earlier = "https://iptv-search.com/live/fav/" + "a" * 32 + "/1234abcd"
        changed = earlier.replace("a" * 32, "b" * 32)
        station = station_key("示例台", earlier)
        assert station == station_key("示例台", changed) and station != station_key("其他台", changed)
        assert station_key("示例台", changed.replace("iptv-search.com", "example.com")) is None
        old_hash = hashlib.sha256(earlier.encode()).hexdigest()
        new_hash = hashlib.sha256(changed.encode()).hexdigest()
        old_run = {"policy_version": POLICY_VERSION, "checked_at_utc": now.isoformat(),
                   "passed_300s": [old_hash], "passed_tv_favourites": [station]}
        new_run = dict(old_run, passed_300s=[new_hash], htv_exact_rechecks=[new_hash])
        sample = [(['#EXTINF:-1 tvg-name="示例台",示例台'], changed)]
        (root/"China-300s-TV.m3u").write_text("#EXTM3U\n#EXTINF:-1,示例台\n" + earlier + "\n")
        (root/"stability-history.json").write_text(json.dumps({"runs": [old_run, old_run]}))
        assert rotation_rechecks(root, sample, now) == {changed}
        assert htv_history_passes([old_run, old_run, dict(old_run, passed_300s=[new_hash])]) == set()
        assert htv_history_passes([old_run, old_run, new_run]) == {new_hash}
        assert not htv_history_passes([old_run, new_run, dict(new_run, htv_recheck_failures=[new_hash])])
        assert not htv_history_passes([old_run, new_run, old_run])
        assert not good_htv_round({"result": "decoder_error", "long_test": {"result": "not_eligible"}})

        compatible = b"""Input #0, hls, from 'test':
  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 25 fps
  Stream #0:1(eng): Audio: aac (LC), 48000 Hz
Output #0, null, to 'pipe:':
  Stream #0:0: Video: wrapped_avframe, yuv420p, 1920x1080, 25 fps
"""
        assert tv_media_compatible(compatible)
        assert not tv_media_compatible(compatible.replace(b"h264", b"hevc"))
        assert not tv_media_compatible(compatible.replace(b"1920x1080", b"3840x2160"))
        assert not tv_media_compatible(compatible.replace(b"aac", b"ac3"))
    print("Decoder, media continuity and empty playlist checks passed")
if __name__=="__main__":
    if sys.argv[1:] == ["--list-shards"]: print(json.dumps(shard_ids()))
    elif sys.argv[1:] == ["--refresh-htv"]:
        print(refresh_htv(ROOT, datetime.datetime.now(datetime.timezone.utc)))
    elif "--self-test" in sys.argv: self_test()
    elif len(sys.argv)==3 and sys.argv[1]=="--shard": run_shard(int(sys.argv[2]))
    else: main()
