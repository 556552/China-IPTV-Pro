import concurrent.futures
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import ipaddress
from pathlib import Path

API = "https://api.globalping.io/v1/measurements"
lock = threading.Lock()
used = 0
blocked = False
def request(url, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
        headers={"Content-Type":"application/json","User-Agent":"China-IPTV-Pro reception check"})
    with urllib.request.urlopen(req, timeout=18) as reply:
        return json.load(reply)

def safe_url(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme not in {"https","http"} or not p.hostname or p.username or p.password:
        return False
    try: return ipaddress.ip_address(p.hostname).is_global
    except ValueError: return "." in p.hostname and not p.hostname.endswith((".local",".internal",".localhost"))

def measure(url, country_from=None, remaining=2):
    global used, blocked
    p = urllib.parse.urlsplit(url)
    if not safe_url(url): return {"state":"unverified_redirect"}
    with lock:
        if used >= 240 or blocked: return {"state":"budget"}
        used += 1
    test = {"type":"http","target":p.hostname,"locations":[{"magic":country_from} if country_from else {"country":"CN"}],"limit":1,
            "measurementOptions":{"protocol":p.scheme.upper(),"port":p.port or (443 if p.scheme=="https" else 80),
            "request":{"method":"GET","path":p.path or "/", **({"query":p.query} if p.query else {})}}}
    try:
        ident = request(API,test)["id"]
        for _ in range(14):
            time.sleep(2)
            data = request(API+"/"+ident)
            if data["status"]=="finished": break
        else: return {"state":"probe_timeout","id":ident}
        if not data["results"]: return {"state":"no_probe","id":ident}
        item=data["results"][0]; r=item["result"]; probe=item["probe"]
        body=(r.get("rawBody") or "").strip()
        code=r.get("statusCode")
        hls=body.startswith("#EXTM3U") and ("#EXTINF:" in body or "#EXT-X-STREAM-INF" in body)
        result={"state":"live_manifest" if code==200 and hls and "#EXT-X-ENDLIST" not in body else "no_live_manifest",
                "code":code,"city":probe["city"],"cc":probe["country"],"ms":(r.get("timings") or {}).get("total"),
                "id":ident}
        redirect=(r.get("headers") or {}).get("location")
        if code in (301,302,303,307,308) and isinstance(redirect,str) and remaining > 0 and probe['country'] == 'CN':
            result=measure(urllib.parse.urljoin(url,redirect),ident,remaining-1)
            result["redirect_id"]=ident
        return result
    except urllib.error.HTTPError as error:
        if error.code == 429:
            with lock: blocked=True
        return {"state":"api_error","api_code":error.code}
    except (ValueError,KeyError,IndexError,OSError) as error:
        return {"state":"error","kind":type(error).__name__}

def run(item):
    result=measure(item["url"])
    result.update(name=item["name"],sha256=item["hash"])
    print("CHANNEL_CN "+json.dumps(result,ensure_ascii=False),flush=True)
    return result

if __name__=="__main__":
    inputs=json.loads(Path("checks/cn_candidates.json").read_text())
    good=0
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for start in range(0,len(inputs),5):
            if used>=240 or blocked or good>=108: break
            good+=sum(row["state"]=="live_manifest" and row.get("cc")=="CN" for row in pool.map(run,inputs[start:start+5]))
    print("TOTAL_CN",good,"requests",used,flush=True)
