import concurrent.futures as cf, urllib.request, re, subprocess, json, pathlib, datetime, sys, tempfile
import ipaddress
from urllib.parse import urlsplit
from cctv_htv import public_stream
from route_health import CANDIDATE_PLAYLIST
from collections import defaultdict
from world_catalog import audit_candidates
root=pathlib.Path("dist")
root.mkdir(exist_ok=True)
sources=[("cn","https://iptv-org.github.io/iptv/countries/cn.m3u"),("cn","https://raw.githubusercontent.com/iptv-org/iptv/master/streams/cn.m3u")]+[(c,"https://iptv-org.github.io/iptv/countries/"+c+".m3u") for c in ("hk","mo","tw")]
extra_catalogs = [
    "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u",
    "https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u",
    "https://raw.githubusercontent.com/cupid940322/iptv-playlist/main/china-local.m3u",
    "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_china.m3u8",
    "https://raw.githubusercontent.com/cupid940322/iptv-playlist/main/china.m3u8",
]
names=dict(zip(["CCTV"+str(i) for i in range(1,18)],["CCTV-"+str(i)+" "+n for i,n in enumerate("综合 财经 综艺 中文国际 体育 电影 国防军事 电视剧 纪录 科教 戏曲 社会与法 新闻 少儿 音乐 奥林匹克 农业农村".split(),1)]))
for k,n in zip("AnhuiTV BeijingSatelliteTV GuangdongSatelliteTV GuizhouTV HebeiTV HeilongjiangTV HunanTV JiangsuSatelliteTV JiangxiTV LiaoningTV QinghaiTV ShandongTV ShenzhenSatelliteTV SichuanSatelliteTV TianjinTV YunnanSatelliteTV ZhejiangSatelliteTV NeiMonggolTV".split(),"安徽 北京 广东 贵州 河北 黑龙江 湖南 江苏 江西 辽宁 青海 山东 深圳 四川 天津 云南 浙江 内蒙古".split()): names[k]=n+"卫视"
names.update(CCTV5Plus="CCTV-5+ 体育赛事",CGTN="中国国际电视台",CGTNDocumentary="CGTN 纪录频道",CCTV4Asia="CCTV-4 中文国际亚洲",CCTV4Europe="CCTV-4 中文国际欧洲",CCTV4America="CCTV-4 中文国际美洲",CCTV4K="CCTV-4K",CCTV8K="CCTV-8K",CETV1="中国教育电视台一套",CETV2="中国教育电视台二套",CETV3="中国教育电视台三套",BingtuanSatelliteTV="兵团卫视",YanbianSatelliteTV="延边卫视",ShandongSatelliteTV="山东卫视",GansuTV="甘肃卫视",HubeiTV="湖北卫视",HenanTV="河南卫视",JilinTV="吉林卫视",ShanxiTV="山西卫视",ShaanxiTV="陕西卫视",FujianStraitsTV="海峡卫视",ChongqingTV="重庆卫视",JiangsuTV="江苏卫视",ZhejiangInternationalChannel="浙江国际",JiangxiChildrensChannel="江西少儿",JiangxiCityChannel="江西都市",JiangxiMovieChannel="江西影视",JiangxiEconomyLifeChannel="江西经济生活",JiangxiPublicAgricultureChannel="江西公共农业",JilinCityChannel="吉林都市",JilinMovieChannel="吉林影视",JilinLifestyleChannel="吉林生活",JilinRuralChannel="吉林乡村",GuangzhouTV="广州电视台",TonghuaTV="通化电视台",ChinaWeatherChannel="中国气象")
def parse(data,c):
    pending=None
    for l in data.splitlines():
        l=l.strip()
        if l.startswith("#EXTINF:"):
            pending=None
            parts=re.split(r',(?=(?:[^"]*"[^"]*")*[^"]*$)',l,maxsplit=1)
            if len(parts)!=2: continue
            meta,n=parts
            a=dict(re.findall(r'([\w-]+)="([^"]*)"',meta))
            i=a.get("tvg-id",""); base=i.split(".")[0]
            name=names.get(base,re.sub(r'\s*\(\d+[pi]\)|\s*\[(?:Geo-blocked|Not 24/7)\]','',n).strip())
            g={"hk":"08 香港","mo":"09 澳门","tw":"10 台湾"}.get(c)
            if not g:
                g="01 央视" if base.startswith(("CCTV","CGTN","CETV")) else "02 卫视" if "卫视" in name or "SatelliteTV" in base else "03 体育" if re.search("体育|sport",name,re.I) else "04 影视" if re.search("电影|影视|movie",name,re.I) else "05 新闻" if re.search("新闻|news",name,re.I) else "06 地方及其他"
            pending=dict(id=i,name=name,group=g,logo=a.get("tvg-logo",""),flags=n,extra=[],country=c)
        elif pending and l.startswith(("#EXTVLCOPT:","#KODIPROP:","#EXTHTTP:")): pending["extra"].append(l)
        elif pending and l and not l.startswith("#"):
            if l.startswith(("http://","https://","rtmp://","rtmps://")):
                pending["url"]=l; yield pending
            pending=None
def probe(e):
    cmd=["ffprobe","-v","error","-rw_timeout","10000000"]
    for opt in e["extra"]:
        if opt.startswith("#EXTVLCOPT:http-user-agent="):cmd+=["-user_agent",opt.split("=",1)[1].removeprefix("#EXTVLCOPT:http-user-agent=")]
        elif opt.startswith("#EXTVLCOPT:http-referrer="):cmd+=["-referer",opt.split("=",1)[1]]
    cmd+=["-analyzeduration","3000000","-probesize","2000000","-select_streams","v","-show_entries","stream=height,width:packet=size","-show_packets","-read_intervals","%+#12","-of","json",e["url"]]
    e["height"]=0
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
        if p.returncode==0:
            data=json.loads(p.stdout)
            if any(int(p.get("size",0))>0 for p in data.get("packets",[])):
                e["height"]=max([int(s.get("height",0)) for s in data.get("streams",[]) if int(s.get("width",0))>0]+[0])
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return e

def extra_candidates(existing):
    known = {e["url"] for e in existing}
    rows, counts = [], {}
    for catalog in extra_catalogs:
        try:
            req = urllib.request.Request(catalog, headers={"User-Agent":"China-IPTV-Pro"})
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read(4000001)
            if len(data)>4000000 or not data.decode("utf-8-sig").startswith("#EXTM3U"):
                raise ValueError("invalid catalog")
            items = parse(data.decode("utf-8-sig"), "cn")
            before = len(rows)
            for e in items:
                url, name = e["url"], e["name"]
                if url in known or not url.startswith(("http://","https://")) or e["extra"]:
                    continue
                if not name or re.search(r"更新|测试|轮播|解说|春晚|演唱会|电影合集|[<>]|\d{4}-\d{2}-\d{2}", name):
                    continue
                host = urlsplit(url).hostname or ""
                if not host or urlsplit(url).username or urlsplit(url).password:
                    continue
                try:
                    if not ipaddress.ip_address(host).is_global:
                        continue
                except ValueError:
                    if "." not in host or host.endswith((".local",".lan",".internal",".localhost")):
                        continue
                # Source-specific IDs often contain free text rather than XMLTV IDs.
                # Resolve CCTV numbers to the same names as the existing catalog.
                cctv = re.fullmatch(r"CCTV[-\s]?(1[0-7]|[1-9])(\+)?(?:\s*[\u4e00-\u9fff]+)?", name, re.I)
                if cctv:
                    key = "CCTV"+cctv[1]+("Plus" if cctv[2] else "")
                    e["name"] = names.get(key, name)
                e["id"] = ""
                e["height"] = 0
                e["awaiting_decode"] = True
                known.add(url)
                rows.append(e)
                # Only admit the TLS variant to the TV export after a full decode.
                parts = urlsplit(url)
                if parts.scheme == "http" and not parts.port and not re.fullmatch(r"[\d.:]+", host):
                    secured = parts._replace(scheme="https").geturl()
                    if secured not in known:
                        known.add(secured)
                        rows.append(dict(e, url=secured))
            counts[catalog] = len(rows)-before
        except (OSError,ValueError) as error:
            counts[catalog] = {"error":str(error)}
    # Retest published local and CCTV streams along with newer catalog entries.
    for filename, group in (("htv-cctv-audit.json", "01 央视"),
                            ("htv-regional-audit.json", "06 地方及其他")):
        path = root / filename
        if not path.exists():
            continue
        evidence = json.loads(path.read_text(encoding="utf-8"))
        for entry in evidence["lines"] + evidence.get("pending_candidates", []):
            url = entry["url"]
            if url in known or not public_stream(url):
                continue
            rows.append(dict(url=url, name=entry["name"], id="", country="cn",
                             logo="", flags="", extra=[], height=0,
                             awaiting_decode=True, group=group))
            known.add(url)
    # Retest locally discovered public routes in the same shards as upstream candidates.
    supplement = pathlib.Path("data/local-candidates.m3u")
    for source_path in (supplement, root / "Local-Recheck.m3u"):
        if not source_path.exists():
            continue
        for e in parse(source_path.read_text(encoding="utf-8"), "cn"):
            if e["url"] not in known and public_stream(e["url"]):
                rows.append(dict(e, height=0, awaiting_decode=True))
                known.add(e["url"])
    return rows, counts
def write(name,es,cap=0):
    if not es:raise ValueError("Refusing to publish empty playlist "+name)
    groups=defaultdict(list)
    for e in es:groups[(e["country"],e["id"].split("@")[0] or e["name"])].append(e)
    lines=["#EXTM3U"]
    for group in sorted(groups.values(),key=lambda g:(g[0]["group"],re.sub(r'\d+',lambda m:m[0].zfill(5),g[0]["name"]))):
        for j,e in enumerate(sorted(group,key=lambda x:(-x["height"],"Geo-blocked" in x["flags"],not x["url"].startswith("https:")))[:cap or None],1):
            a=lambda x:x.replace('"','').replace('\n',' ')
            q=str(e["height"])+"线·探测通过" if e["height"] else "本轮未通过"
            if e.get("awaiting_decode"): q="待解码"
            if "Geo-blocked" in e["flags"]:q+=" · 区域限制"
            if "Not 24/7" in e["flags"]:q+=" · 非全天"
            lines.append('#EXTINF:-1 tvg-id="'+a(e["id"])+'" tvg-name="'+a(e["name"])+'" tvg-logo="'+a(e["logo"])+'" group-title="'+e["group"]+'",'+a(e["name"])+' ['+q+' · 线路'+str(j)+']')
            lines.extend(e["extra"]);lines.append(e["url"])
    (root/name).write_text("\n".join(lines)+"\n",encoding="utf-8")
    return sum(l.startswith("#EXTINF") for l in lines)
def main():
    entries={}; source_counts={}
    for c,u in sources:
        with urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"China-IPTV-Pro"}),timeout=40) as r:data=r.read(12000001).decode("utf-8-sig")
        if not data.startswith("#EXTM3U") or len(data)>12000000:raise ValueError("Invalid source: "+u)
        es=list(parse(data,c))
        if not es:raise ValueError("Empty source: "+u)
        source_counts[u]=len(es)
        for e in es:
            key=(c,e["id"].split("@")[0] or e["name"],e["url"])
            if key not in entries:entries[key]=e
            else:
                old=entries[key]
                if not old["logo"]:old["logo"]=e["logo"]
                if not old["extra"]:old["extra"]=e["extra"]
                for flag in ("Geo-blocked","Not 24/7"):
                    if flag in e["flags"] and flag not in old["flags"]:old["flags"]+=" ["+flag+"]"
    with cf.ThreadPoolExecutor(max_workers=12) as pool:es=list(pool.map(probe,entries.values()))
    valid=[e for e in es if e["height"]]
    if not valid:raise SystemExit("No verified video; preserving previous output")
    stable=[e for e in valid if "Not 24/7" not in e["flags"]]
    extra, catalogs = extra_candidates(es)
    world = audit_candidates({row["url"] for row in es + extra}, root=root)
    extra.extend(world)
    plans={CANDIDATE_PLAYLIST:(es+extra,0),"China-Stable.m3u":(stable,3),"China-HD.m3u":([e for e in valid if e["height"]>=720],3),"China-Global.m3u":([e for e in stable if "Geo-blocked" not in e["flags"]],3)}
    report={"checked_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"sources":source_counts,"candidate_lines":len(es),"probe_passed":len(valid),"probe_not_passed":len(es)-len(valid),"note":"One-time video packet probe on GitHub runner; not proof of sustained playback or overseas accessibility.","outputs":{}}
    report.update(extra_catalogs=catalogs, world_rotation_lines=len(world), candidate_lines=len(es)+len(extra), awaiting_decode=len(extra))
    for name,(items,cap) in plans.items():
        path=root/name
        if not items:
            path.write_text("#EXTM3U\n", encoding="utf-8")
            report["outputs"][name]={"status":"empty","lines":0}
        else:
            report["outputs"][name]={"status":"updated","lines":write(name,items,cap)}
    (root/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(report)
def self_test():
    global root
    fixture='#EXTM3U\n#EXTINF:-1 tvg-id="CCTV1.cn@HD" tvg-logo="https://example.org/logo.png",CCTV-1 (1080p) [Geo-blocked]\n#EXTVLCOPT:http-user-agent=Test\nhttps://example.org/live.m3u8\n#EXTINF:malformed\nhttps://example.org/skip\n'
    es=list(parse(fixture,"cn"))
    assert len(es)==1 and es[0]["name"]=="CCTV-1 综合" and es[0]["extra"]==["#EXTVLCOPT:http-user-agent=Test"]
    es[0]["height"]=1080
    with tempfile.TemporaryDirectory() as d:
        root=pathlib.Path(d)
        assert write("test.m3u",es)==1
        out=(root/"test.m3u").read_text()
        assert out.startswith("#EXTM3U\n") and "1080线·探测通过" in out and "区域限制" in out and "logo.png" in out
        try:write("test.m3u",[])
        except ValueError:pass
        else:raise AssertionError("Empty playlist accepted")
        assert (root/"test.m3u").read_text()==out
    print("Playlist self-test passed")
if __name__=="__main__":
    if "--self-test" in sys.argv:self_test()
    else:main()
