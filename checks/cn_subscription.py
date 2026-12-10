import concurrent.futures
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import ipaddress
from pathlib import Path

BASE = "https://api.globalping.io/v1/measurements"
def request(url, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
         headers={"Content-Type":"application/json","User-Agent":"China-IPTV-Pro manifest verification"})
    with urllib.request.urlopen(req,timeout=20) as resp: return json.load(resp)
lock=threading.Lock()
used=0
stopped=False
limit=int(Path("checks/cn_budget.txt").read_text())
def follow(item):
    global used,stopped
    report={"name":item["name"],"sha256":item["hash"],"previous":item["previous"]}
    ident=item["previous"]
    try:
        for hop in range(3):
            data=request(BASE+"/"+ident)
            row=data["results"][0]
            if row["probe"]["country"]!="CN": return dict(report,state="no_cn_probe")
            r=row["result"]; code=r.get("statusCode")
            body=(r.get("rawBody") or "").lstrip("\ufeff \t\r\n")
            live=code==200 and body.startswith("#EXTM3U") and ("#EXTINF:" in body or "#EXT-X-STREAM-INF" in body) and "#EXT-X-ENDLIST" not in body
            report.update(id=ident,cc="CN",code=code,city=row["probe"]["city"],ms=(r.get("timings") or {}).get("total"))
            if live: return dict(report,state="live_manifest")
            if code not in {301,302,303,307,308}: return dict(report,state="no_live_manifest")
            if hop==2: return dict(report,state="pending_redirect")
            dest=(r.get("headers") or {}).get("location")
            if not isinstance(dest,str): return dict(report,state="unverified_redirect")
            opts=data.get("measurementOptions",{}); req=opts.get("request",{})
            if not urllib.parse.urlsplit(dest).netloc:
                origin=opts.get("protocol","HTTPS").lower()+"://"+data["target"]+req.get("path","/")
                dest=urllib.parse.urljoin(origin,dest)
            p=urllib.parse.urlsplit(dest)
            if p.scheme not in {"http","https"} or not p.hostname or p.username or p.password or any(c.isspace() for c in dest):
                return dict(report,state="unverified_redirect")
            try:
                if not ipaddress.ip_address(p.hostname).is_global: return dict(report,state="unverified_redirect")
            except ValueError:
                if "." not in p.hostname or p.hostname.endswith((".local",".internal",".localhost")): return dict(report,state="unverified_redirect")
            with lock:
                if used>=limit or stopped: return dict(report,state="budget")
                used+=1
            get={"method":"GET","path":p.path or "/"}
            if p.query: get["query"]=p.query
            ticket=request(BASE,{"type":"http","target":p.hostname,"locations":[{"magic":ident}],"limit":1,
                 "measurementOptions":{"protocol":p.scheme.upper(),"port":p.port or (443 if p.scheme=="https" else 80),
                 "request":get}})
            ident=ticket["id"]
            for _ in range(12):
                time.sleep(2)
                if request(BASE+"/"+ident)["status"]=="finished": break
            else: return dict(report,state="probe_timeout",id=ident)
    except urllib.error.HTTPError as e:
        if e.code==429:
            with lock: stopped=True
        return dict(report,state="api_error",api_code=e.code)
    except (ValueError,KeyError,IndexError,OSError) as e:
        return dict(report,state="error",kind=type(e).__name__)

if __name__=="__main__":
    inputs=json.loads(Path("checks/redirect_checks.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for start in range(0,len(inputs),5):
            if used>=limit or stopped: break
            for row in pool.map(follow,inputs[start:start+5]):
                print("CHANNEL_CN "+json.dumps(row,ensure_ascii=False),flush=True)
    print("TOTAL_PROBES",used,flush=True)
