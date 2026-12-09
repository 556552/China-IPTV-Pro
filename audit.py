"""Strict per-line live decoding audit. No claim of TV/device playback."""
import concurrent.futures as cf
import datetime, hashlib, json, math, os, pathlib, re, selectors, subprocess, sys, tempfile, time
ROOT = pathlib.Path("dist")
SECONDS = 60
LONG_SECONDS = 300
MAX_GAP = 5
SILENCE_DB = -60
POLICY_VERSION = 2
WORKERS = 4
SHARDS = 12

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
    audio = False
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
                            if now - last > MAX_GAP:
                                if media > 0: max_gap = max(max_gap, now - last)
                                reason = "progress_stalled" if media > 0 else "startup_timeout"; break
                            events = sel.select(timeout=min(1, MAX_GAP - (now - last)))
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
                if first_progress is None or first_progress > MAX_GAP:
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
            "video_frames":frames,"audio_output":audio,"elapsed_seconds":round(time.monotonic()-start,2),
            "max_progress_gap_seconds":round(max_gap,2),
            "first_progress_seconds":round(first_progress,2) if first_progress is not None else None}

def staged_decode(record):
    result=decode(record)
    result["long_test"]=decode(record,seconds=LONG_SECONDS) if result["result"]=="passed" else {"result":"not_eligible"}
    return result

def publish(name, records_, results, global_only=False, label="60秒解码通过"):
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
        title = title.replace("本轮未通过",label).replace("线·探测通过","线·"+label)
        if label not in title: title += " ["+label+"]"
        lines.extend([title,*meta[1:],url])
    path=ROOT/name
    if not seen and not path.exists():
        return {"status":"not_created","lines":0}
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")
    return {"status":"updated" if seen else "empty","lines":len(seen)}

def run_shard(index):
    path = ROOT/"China-All.m3u"
    rows = records(path)
    if not 0 <= index < SHARDS:
        raise ValueError("Invalid shard index")
    selected = list(range(index, len(rows), SHARDS))
    results = {}
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(staged_decode, rows[i]):i for i in selected}
        for f in cf.as_completed(futures):
            results[str(futures[f])] = f.result()
            if len(results)%5 == 0 or len(results)==len(selected):
                print(f"Shard {index}: audited {len(results)}/{len(selected)}",flush=True)
    assert len(results)==len(selected)
    output=pathlib.Path("shard-results")
    output.mkdir(exist_ok=True)
    (output/f"shard-{index}.json").write_text(json.dumps({"shard":index,"input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"total":len(rows),"results":results}),encoding="utf-8")


def export_tv_playlists(source, source_count):
    """Write TV import files from the exact five-minute playlist just published."""
    rows = records(source) if source_count else []
    if len(rows) != source_count:
        raise ValueError("Verified playlist count changed before TV export")
    m3u = ["#EXTM3U"]
    txt = ["全部频道,#genre#"]
    occurrences = {}
    for (info, *options), url in rows:
        match = re.search(r'(?:^|\s)tvg-name="([^"]+)"', info)
        name = match[1] if match else info.rsplit(",", 1)[-1]
        name = name.strip().replace(",", "，")
        occurrences[name] = occurrences.get(name, 0) + 1
        if occurrences[name] > 1:
            name = f"{name}（线路{occurrences[name]}）"
        m3u.extend([f'#EXTINF:-1 group-title="全部频道",{name}', *options, url])
        # The two-column TV format cannot carry per-stream player options.
        if not options:
            txt.append(f"{name},{url}")

    outputs = {}
    for extension, lines, count in (("m3u", m3u, len(rows)), ("txt", txt, len(txt)-1)):
        path = source.with_name(f"{source.stem}-TV.{extension}")
        status = "not_created"
        if count or path.exists():
            path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
            status = "updated" if count else "empty"
        outputs[path.name] = {"status": status, "lines": count}
    return outputs

def main():
    path = ROOT/"China-All.m3u"
    rows = records(path)
    fingerprint=hashlib.sha256(path.read_bytes()).hexdigest()
    merged={}
    for index in range(SHARDS):
        part=json.loads((pathlib.Path("shard-results")/f"shard-{index}.json").read_text(encoding="utf-8"))
        if part["shard"]!=index or part["total"]!=len(rows) or part["input_sha256"]!=fingerprint:
            raise ValueError("Shard input mismatch")
        expected=set(range(index,len(rows),SHARDS))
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
             "max_startup_seconds":MAX_GAP,"silence_threshold_db":SILENCE_DB,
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
    history["runs"].append({"run_id":run_id,"checked_at_utc":now.isoformat(),"policy_version":POLICY_VERSION,"passed_300s":sorted(long_pass),"candidates":len(rows)})
    (ROOT/"stability-history.json").write_text(json.dumps(history,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    recent=history["runs"][-3:]
    current_policy_runs = [r for r in history["runs"] if r.get("policy_version")==POLICY_VERSION]
    premium = set()
    if len(recent)==3 and all(r.get("policy_version")==POLICY_VERSION for r in recent):
        premium = set.intersection(*(set(r["passed_300s"]) for r in recent))
    ranked=sorted(range(len(rows)),key=lambda i:(-sum(ids[i] in r["passed_300s"] for r in current_policy_runs),long_results[i].get("max_progress_gap_seconds",999),long_results[i].get("first_progress_seconds") or 999))
    ranked_rows=[rows[i] for i in ranked]
    ranked_long=[long_results[i] for i in ranked]
    premium_results=[long_results[i] if ids[i] in premium else {"result":"not_qualified"} for i in ranked]
    summary["long_test"]={"seconds_target":LONG_SECONDS,"max_progress_gap_seconds":MAX_GAP,"eligible":passed,"tested":sum(x["result"]!="not_eligible" for x in long_results),"passed":sum(x["result"]=="passed" for x in long_results),"distinct_history_runs":len(current_policy_runs),"three_consecutive_pass_urls":len(premium)}
    summary["outputs"]["China-300s.m3u"]=publish("China-300s.m3u",ranked_rows,ranked_long,label="300秒解码通过")
    summary["outputs"].update(export_tv_playlists(ROOT/"China-300s.m3u", summary["outputs"]["China-300s.m3u"]["lines"]))
    summary["outputs"]["China-Premium.m3u"]=publish("China-Premium.m3u",ranked_rows,premium_results,label="连续3轮300秒通过")
    (ROOT/"playback-audit.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print({k:v for k,v in summary.items() if k!="lines"},flush=True)

def self_test():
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

        source = pathlib.Path(d)/"China-300s.m3u"
        source.write_text('#EXTM3U\n#EXTINF:-1 tvg-name="台,一",台一\nhttps://example.invalid/1\n'
                          '#EXTINF:-1 tvg-name="台,一",台一\n#EXTVLCOPT:http-referrer=https://example.invalid/\n'
                          'https://example.invalid/2\n', encoding="utf-8")
        outputs = export_tv_playlists(source, 2)
        tv_m3u = source.with_name("China-300s-TV.m3u")
        tv_txt = source.with_name("China-300s-TV.txt")
        assert outputs[tv_txt.name]["lines"] == 1
        assert tv_txt.read_text(encoding="utf-8").splitlines() == ["全部频道,#genre#", "台，一,https://example.invalid/1"]
        parsed = records(tv_m3u)
        assert len(parsed) == 2 and parsed[1][0][0].endswith("台，一（线路2）")
        assert parsed[1][0][1] == "#EXTVLCOPT:http-referrer=https://example.invalid/"
        source.write_text("#EXTM3U\n", encoding="utf-8")
        assert all(o["lines"] == 0 for o in export_tv_playlists(source, 0).values())
        assert tv_m3u.read_bytes() == b"#EXTM3U\r\n"
        assert tv_txt.read_text(encoding="utf-8").splitlines() == ["全部频道,#genre#"]
    print("Decoder, media continuity and empty playlist checks passed")
if __name__=="__main__":
    if "--self-test" in sys.argv: self_test()
    elif len(sys.argv)==3 and sys.argv[1]=="--shard": run_shard(int(sys.argv[2]))
    else: main()
