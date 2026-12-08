import concurrent.futures as cf, urllib.request, re, subprocess, json, pathlib
from collections import defaultdict
root=pathlib.Path("dist")
root.mkdir(exist_ok=True)
sources=[("cn","https://iptv-org.github.io/iptv/countries/cn.m3u"),("cn","https://raw.githubusercontent.com/iptv-org/iptv/master/streams/cn.m3u")]+[(c,"https://iptv-org.github.io/iptv/countries/"+c+".m3u") for c in ("hk","mo","tw")]
names=dict(zip(["CCTV"+str(i) for i in range(1,18)],["CCTV-"+str(i)+" "+n for i,n in enumerate("综合 财经 综艺 中文国际 体育 电影 国防军事 电视剧 纪录 科教 戏曲 社会与法 新闻 少儿 音乐 奥林匹克 农业农村".split(),1)]))
for k,n in zip("AnhuiTV BeijingSatelliteTV GuangdongSatelliteTV GuizhouTV HebeiTV HeilongjiangTV HunanTV JiangsuSatelliteTV JiangxiTV LiaoningTV QinghaiTV ShandongTV ShenzhenSatelliteTV SichuanSatelliteTV TianjinTV YunnanSatelliteTV ZhejiangSatelliteTV NeiMonggolTV".split(),"安徽 北京 广东 贵州 河北 黑龙江 湖南 江苏 江西 辽宁 青海 山东 深圳 四川 天津 云南 浙江 内蒙古".split()): names[k]=n+"卫视"
names.update(CCTV5Plus="CCTV-5+ 体育赛事",CGTN="中国国际电视台",CGTNDocumentary="CGTN 纪录频道")
def parse(data,c):
    pending=None
    for l in data.splitlines():
        l=l.strip()
        if l.startswith("#EXTINF:"):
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
    cmd+=["-analyzeduration","3000000","-probesize","2000000","-select_streams","v","-show_entries","stream=height,width","-of","json",e["url"]]
    e["height"]=0
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=15)
        if p.returncode==0:e["height"]=max([int(s.get("height",0)) for s in json.loads(p.stdout).get("streams",[]) if s.get("width",0)>0]+[0])
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return e
def write(name,es,cap=0):
    groups=defaultdict(list)
    for e in es:groups[(e["country"],e["id"].split("@")[0] or e["name"])].append(e)
    lines=["#EXTM3U"]
    for group in sorted(groups.values(),key=lambda g:(g[0]["group"],re.sub(r'\d+',lambda m:m[0].zfill(5),g[0]["name"]))):
        for j,e in enumerate(sorted(group,key=lambda x:(-x["height"],"Geo-blocked" in x["flags"],not x["url"].startswith("https:")))[:cap or None],1):
            a=lambda x:x.replace('"','').replace('\n',' ')
            q=str(e["height"])+"p" if e["height"] else "未验证"
            lines.append('#EXTINF:-1 tvg-id="'+a(e["id"])+'" tvg-name="'+a(e["name"])+'" tvg-logo="'+a(e["logo"])+'" group-title="'+e["group"]+'",'+a(e["name"])+' ['+q+' · 线路'+str(j)+']')
            lines.extend(e["extra"]);lines.append(e["url"])
    (root/name).write_text("\n".join(lines)+"\n",encoding="utf-8")
    return sum(l.startswith("#EXTINF") for l in lines)
def main():
    entries={}; mainland=False
    for c,u in sources:
        try:
            with urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"China-IPTV-Pro"}),timeout=30) as r:data=r.read(12000001).decode("utf-8-sig")
            if not data.startswith("#EXTM3U") or len(data)>12000000:continue
            es=list(parse(data,c));mainland |= bool(es) and c=="cn"
            for e in es:
                key=(c,e["id"].split("@")[0] or e["name"],e["url"])
                if key not in entries:entries[key]=e
        except Exception as ex:print(u,ex)
    if not mainland:raise SystemExit("Mainland upstream unavailable; preserving previous output")
    with cf.ThreadPoolExecutor(max_workers=12) as pool:es=list(pool.map(probe,entries.values()))
    valid=[e for e in es if e["height"]]
    if not valid:raise SystemExit("No verified video; preserving previous output")
    stable=[e for e in valid if "Not 24/7" not in e["flags"]]
    report={"China-All.m3u":write("China-All.m3u",es),"China-Stable.m3u":write("China-Stable.m3u",stable,3),"China-HD.m3u":write("China-HD.m3u",[e for e in valid if e["height"]>=720],3),"China-Global.m3u":write("China-Global.m3u",[e for e in stable if "Geo-blocked" not in e["flags"]],3)}
    (root/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(report)
if __name__=="__main__":main()
