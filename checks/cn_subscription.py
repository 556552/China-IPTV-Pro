import concurrent.futures
import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.globalping.io/v1/measurements"
TARGETS = {
    "subscription": "https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-300s-TV.m3u",
    "guangdong": "https://h5cul1yar48um3t.wcetv.com/hls/gdsatellite.m3u8",
    "hakka": "https://h5cul1yar48um3t.wcetv.com/hls/hakkatv.m3u8",
}

def request(url, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
        headers={"Content-Type":"application/json","User-Agent":"China-IPTV-Pro reception check"})
    with urllib.request.urlopen(req, timeout=20) as reply:
        return json.load(reply)

def check(item):
    name, url = item
    parsed = urllib.parse.urlsplit(url)
    try:
        ticket = request(BASE, {"type":"http","target":parsed.hostname,"locations":[{"country":"CN"}],
                        "limit":3,"measurementOptions":{"protocol":"HTTPS",
                        "request":{"method":"GET","path":parsed.path}}})
        result = None
        for _ in range(22):
            time.sleep(3)
            result = request(BASE+"/"+ticket["id"])
            if result["status"]=="finished": break
        entries=[]
        for row in (result or {}).get("results",[]):
            p,r=row["probe"],row["result"]
            body=r.get("rawBody") or ""
            entries.append({"country":p.get("country"),"city":p.get("city"),"network":p.get("network"),
                         "status":r.get("status"),"http":r.get("statusCode"),"m3u_header":body.lstrip().startswith("#EXTM3U"),
                         "returned_channel_lines":body.count("#EXTINF:") if name=="subscription" else None,
                         "truncated":r.get("truncated"),"response_ms":r.get("timings",{}).get("total")})
        return {"name":name,"measurement":ticket["id"],"results":entries}
    except urllib.error.HTTPError as e:
        return {"name":name,"api_error":e.code,"reason":e.read(500).decode(errors="replace")}
    except (OSError,ValueError,KeyError) as e:
        return {"name":name,"error":str(e)[:200]}
with concurrent.futures.ThreadPoolExecutor(3) as pool:
    for result in pool.map(check, TARGETS.items()):
        print("CN_RESULT",json.dumps(result,ensure_ascii=False),flush=True)
