"""Strict per-line live decoding audit. No claim of TV/device playback."""
import concurrent.futures as cf
import datetime, hashlib, json, os, pathlib, re, selectors, subprocess, sys, tempfile, time
ROOT = pathlib.Path("dist")
SECONDS = 60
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
    cmd += ["-threads", "1", "-i", url, "-map", "0:v:0", "-map", "0:a:0",
            "-t", str(seconds), "-threads", "1", "-c:v", "wrapped_avframe",
            "-c:a", "pcm_s16le", "-f", "null", "-"]
    start = time.monotonic()
    last, media, frames, max_gap = start, 0, 0, 0.0
    reason, rc = "decoder_error", -1
    try:
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors) as p:
                try:
                    with selectors.DefaultSelector() as sel:
                        sel.register(p.stdout, selectors.EVENT_READ)
                        buf = b""
                        while True:
                            now = time.monotonic()
                            if now - start > seconds + 55:
                                reason = "overall_timeout"; break
                            if now - last > (15 if media > 0 else 35):
                                reason = "progress_stalled" if media > 0 else "startup_timeout"; break
                            events = sel.select(timeout=1)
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
            errors.seek(0, os.SEEK_END)
            size = errors.tell()
            errors.seek(max(0, size - 65536))
            log = errors.read().decode("utf-8", "replace")
        audio = any(float(x) > 0 for x in re.findall(r"audio:\s*([0-9.]+)\s*(?:KiB|kB|B)", log, flags=re.I))
        if rc == 0 and media >= (seconds - 0.5) * 1000000 and frames >= seconds * 5 and audio and max_gap <= 15:
            reason = "passed"
        elif rc == 0:
            reason = "insufficient_decoded_media"
    except (OSError, ValueError, subprocess.SubprocessError):
        audio = False
        reason = "test_error"
    return {"result":reason,"decoded_seconds":round(media/1000000,2),
            "video_frames":frames,"audio_output":audio,"elapsed_seconds":round(time.monotonic()-start,2),
            "max_progress_gap_seconds":round(max_gap,2)}

def publish(name, records_, results, global_only=False):
    lines = ["#EXTM3U"]; seen = set()
    for (meta, url), result in zip(records_, results):
        if result["result"] != "passed": continue
        if global_only and "区域限制" in meta[0]: continue
        if "非全天" in meta[0]: continue
        key = (re.search(r'tvg-id="([^"]*)"',meta[0]).group(1).split("@")[0] if 'tvg-id="' in meta[0] else "",url)
        if key in seen: continue
        seen.add(key)
        title = re.sub(r" · 线路(\d+)\]", r" · 线路\1]", meta[0])
        title = title.replace("本轮未通过", "60秒解码通过").replace("线·探测通过","线·60秒解码通过")
        if "60秒解码通过" not in title: title += " [60秒解码通过]"
        lines.extend([title,*meta[1:],url])
    path=ROOT/name
    if len(lines)==1:
        old=sum(x.startswith("#EXTINF:") for x in path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
        return {"status":"retained_previous" if old else "not_created","lines":old}
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")
    return {"status":"updated","lines":len(seen)}

def run_shard(index):
    path = ROOT/"China-All.m3u"
    rows = records(path)
    if not 0 <= index < SHARDS:
        raise ValueError("Invalid shard index")
    selected = list(range(index, len(rows), SHARDS))
    results = {}
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(decode, rows[i]):i for i in selected}
        for f in cf.as_completed(futures):
            results[str(futures[f])] = f.result()
            if len(results)%5 == 0 or len(results)==len(selected):
                print(f"Shard {index}: audited {len(results)}/{len(selected)}",flush=True)
    assert len(results)==len(selected)
    output=pathlib.Path("shard-results")
    output.mkdir(exist_ok=True)
    (output/f"shard-{index}.json").write_text(json.dumps({"shard":index,"input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"total":len(rows),"results":results}),encoding="utf-8")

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
             "seconds_target":SECONDS,"outputs":{},"lines":details,
             "scope":"Cloud runner real-time-paced decoding, video and audio output, progress timeout. Not a guarantee of uninterrupted playback, correct content or home TV compatibility."}
    summary["outputs"]["China-Verified.m3u"]=publish("China-Verified.m3u",rows,results)
    summary["outputs"]["China-Verified-Global.m3u"]=publish("China-Verified-Global.m3u",rows,results,True)
    (ROOT/"playback-audit.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print({k:v for k,v in summary.items() if k!="lines"},flush=True)

def self_test():
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d)/"clip.mkv"
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","testsrc2=size=160x120:rate=15",
                        "-f","lavfi","-i","sine=frequency=440","-t","3","-c:v","mpeg4","-c:a","pcm_s16le",str(p)],check=True)
        ok=decode((["#EXTINF:-1,Test"],str(p)),seconds=3,realtime=False)
        assert ok["result"]=="passed",ok
        bad=decode((["#EXTINF:-1,Missing"],str(p)+".missing"),seconds=3,realtime=False)
        assert bad["result"]!="passed",bad
    print("Local audio/video decoder self-test passed")
if __name__=="__main__":
    if "--self-test" in sys.argv: self_test()
    elif len(sys.argv)==3 and sys.argv[1]=="--shard": run_shard(int(sys.argv[2]))
    else: main()
