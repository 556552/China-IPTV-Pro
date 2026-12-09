import concurrent.futures
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from audit import records
from build import extra_candidates

out = pathlib.Path("samples")
out.mkdir(exist_ok=True)
all_rows = records(pathlib.Path("dist/China-All.m3u"))
chosen = []
for station in ("广东卫视", "CCTV-2 财经", "CCTV-6 电影", "Hakka TV"):
    found = [u for (info,*_),u in all_rows if ('tvg-name="'+station+'"') in info]
    chosen.extend((station,u) for u in found[:2])
extras, _ = extra_candidates([])
for label, fragment in (("地方台入口","iptv-search.com"), ("浙江直连","cztvcloud.com"), ("吉林直连","jlntv.cn")):
    seen = set()
    for entry in extras:
        if fragment not in entry["url"] or not entry["url"].startswith("https:") or entry["name"] in seen:
            continue
        seen.add(entry["name"])
        chosen.append((label+" "+entry["name"], entry["url"]))
        if len(seen) == 4:
            break

def sample(item):
    idx, (name, url) = item
    result = {"index":idx,"channel":name}
    with tempfile.TemporaryDirectory() as directory:
        image = pathlib.Path(directory)/"sample.rgb"
        pcm = pathlib.Path(directory)/"sample.pcm"
        cmd = ["ffmpeg","-v","info","-hide_banner","-nostdin","-threads","1","-i",url,
               "-map","0:v:0","-an","-vf","fps=1,scale=240:136","-t","5","-pix_fmt","rgb24","-threads","1","-f","rawvideo",str(image),
               "-map","0:a:0","-vn","-t","5","-ac","1","-ar","8000","-f","s16le",str(pcm)]
        try:
            job = subprocess.run(cmd, capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            result["status"]="timeout"
            return result
        if job.returncode or not image.exists():
            log = job.stderr.decode(errors="replace")
            codes = re.findall(r'(?:HTTP error |returned )(\d{3})', log)
            result["status"] = "http_"+codes[-1] if codes else "decoder_error"
            return result
        frames = image.read_bytes()
        size = 240*136*3
        n = len(frames)//size
        audio = pcm.read_bytes()
        result.update(frames=n,audio_bytes=len(audio),status="sampled")
        if n:
            pixels = frames[(n//2)*size:(n//2+1)*size]
            result["near_black_pct"] = round(sum(p<16 for p in pixels)*100/size,1)
            result["distinct_frames"] = len({hashlib.sha256(frames[i*size:(i+1)*size]).digest() for i in range(n)})
            # Save one small frame for content comparison in the short-lived artifact.
            (out/f"{idx:02}.ppm").write_bytes(b"P6\n240 136\n255\n"+pixels)
        if not n or not audio:
            result["status"]="incomplete"
    return result

with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    for result in pool.map(sample,enumerate(chosen)):
        print("RECEPTION_RESULT "+json.dumps(result,ensure_ascii=False),flush=True)
