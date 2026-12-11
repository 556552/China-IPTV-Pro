"""Add verified provincial and capital stations to the existing HTV playlist."""

import datetime
import hashlib
import json
import re
from urllib.parse import urlsplit

from cctv_htv import public_stream

CAPITALS = {
    "河北": "石家庄",
    "山西": "太原",
    "内蒙古": "呼和浩特",
    "辽宁": "沈阳",
    "吉林": "长春",
    "黑龙江": "哈尔滨",
    "江苏": "南京",
    "浙江": "杭州",
    "安徽": "合肥",
    "福建": "福州",
    "江西": "南昌",
    "山东": "济南",
    "河南": "郑州",
    "湖北": "武汉",
    "湖南": "长沙",
    "广东": "广州",
    "广西": "南宁",
    "海南": "海口",
    "四川": "成都",
    "贵州": "贵阳",
    "云南": "昆明",
    "西藏": "拉萨",
    "陕西": "西安",
    "甘肃": "兰州",
    "青海": "西宁",
    "宁夏": "银川",
    "新疆": "乌鲁木齐",
    "北京": "北京",
    "天津": "天津",
    "上海": "上海",
    "重庆": "重庆",
}

ALIASES = {
    "东方卫视": ("上海", False, "东方卫视"),
    "东南卫视": ("福建", False, "东南卫视"),
    "福建东南卫视": ("福建", False, "东南卫视"),
    "海峡卫视": ("福建", False, "海峡卫视"),
    "南方卫视": ("广东", False, "南方卫视"),
    "广东南方卫视": ("广东", False, "南方卫视"),
    "广东珠江频道": ("广东", False, "广东珠江频道"),
    "金鹰卡通": ("湖南", False, "金鹰卡通"),
    "金鹰纪实": ("湖南", False, "金鹰纪实"),
    "优漫卡通频道": ("江苏", False, "优漫卡通频道"),
    "哈哈炫动": ("上海", True, "哈哈炫动"),
    "第一财经": ("上海", True, "上海第一财经"),
    "上海第一财经": ("上海", True, "上海第一财经"),
    "东方财经": ("上海", True, "东方财经"),
    "上视新闻综合": ("上海", True, "上海新闻综合"),
    "上视新闻": ("上海", True, "上海新闻综合"),
    "上视东方影视": ("上海", True, "上海东方影视"),
    "纪实人文": ("上海", True, "上海纪实人文"),
    "东方影视": ("上海", True, "上海东方影视"),
    "都市剧场": ("上海", True, "上海都市剧场"),
    "黄河电视台": ("山西", False, "山西黄河"),
    "安多卫视": ("青海", False, "青海安多卫视"),
    "农林卫视": ("陕西", False, "陕西农林卫视"),
    "三沙卫视": ("海南", False, "三沙卫视"),
    "兵团卫视": ("新疆", False, "兵团卫视"),
    "康巴卫视": ("四川", False, "康巴卫视"),
    "珠江频道": ("广东", False, "广东珠江频道"),
    "大湾区卫视": ("广东", False, "大湾区卫视"),
    "大湾区卫视海外版": ("广东", False, "大湾区卫视海外版"),
    "海南自贸频道": ("海南", False, "海南自贸频道"),
    "Shijiazhuang Comprehensive News Channel": ("河北", True, "石家庄新闻综合"),
    "Harbin Comprehensive News Channel": ("黑龙江", True, "哈尔滨新闻综合"),
    "Harbin Movie Channel": ("黑龙江", True, "哈尔滨影视"),
    "Lanzhou Comprehensive News Channel": ("甘肃", True, "兰州新闻综合"),
    "Guangzhou TV": ("广东", True, "广州电视台"),
    "Guangzhou Comprehensive Channel": ("广东", True, "广州综合"),
    "南京教科频道": ("江苏", True, "南京教科"),
    "海口新闻": ("海南", True, "海口新闻综合"),
    "沈阳新闻": ("辽宁", True, "沈阳新闻综合"),
    "南昌新闻综合频道": ("江西", True, "南昌新闻综合"),
    "哈尔滨新闻": ("黑龙江", True, "哈尔滨新闻综合"),
    "济南新闻": ("山东", True, "济南新闻综合"),
    "杭州西湖明珠": ("浙江", True, "杭州西湖明珠"),
    "杭州西湖明珠频道": ("浙江", True, "杭州西湖明珠"),
    "杭州明珠": ("浙江", True, "杭州西湖明珠"),
    "宁夏黄河云": ("宁夏", False, "宁夏黄河云"),
    "雪域频道": ("西藏", False, "雪域频道"),
    "燕赵都市": ("河北", False, "河北都市"),
}

FEATURED_GROUP = re.compile(r'^精选\d+台$')
RELATED_CITIES = {
    "深圳": "广东", "珠海": "广东", "佛山": "广东", "东莞": "广东",
    "厦门": "福建", "泉州": "福建", "漳州": "福建",
    "大连": "辽宁", "青岛": "山东", "烟台": "山东", "潍坊": "山东",
    "无锡": "江苏", "苏州": "江苏", "常州": "江苏", "徐州": "江苏",
    "宁波": "浙江", "温州": "浙江", "嘉兴": "浙江", "绍兴": "浙江",
    "洛阳": "河南", "开封": "河南", "宜昌": "湖北", "襄阳": "湖北",
    "岳阳": "湖南", "株洲": "湖南", "芜湖": "安徽", "马鞍山": "安徽",
    "绵阳": "四川", "德阳": "四川", "南充": "四川", "遵义": "贵州",
    "柳州": "广西", "桂林": "广西", "三亚": "海南", "格尔木": "青海",
    "克拉玛依": "新疆", "伊犁": "新疆", "包头": "内蒙古", "鄂尔多斯": "内蒙古",
    "石嘴山": "宁夏", "吴忠": "宁夏", "喀什": "新疆", "日喀则": "西藏",
    "白银": "甘肃", "天水": "甘肃", "咸阳": "陕西", "宝鸡": "陕西",
    "大庆": "黑龙江", "齐齐哈尔": "黑龙江", "吉林市": "吉林", "四平": "吉林",
    "唐山": "河北", "保定": "河北", "大同": "山西", "晋中": "山西",
    "九江": "江西", "赣州": "江西", "曲靖": "云南", "玉溪": "云南",
}
OPAQUE_PATH = re.compile(
    r"(?:^|/)(?:fav|token|auth|signature|session|ticket|livekey)(?:/|$)"
    r"|(?:^|[=/_-])(?:token|auth_key|signature|session_id|livekey)[=/_-]"
    r"|(?:^|/)[A-Za-z0-9_-]{36,}(?:/|$)",
    re.I,
)
CORE_CHANNEL = re.compile(
    r"^(?:(?:广播)?电视台)?(?:第?[一二三四五六七八九\d]+套|[一二三四五六七八九\d]+频道"
    r"|综合|新闻综合|综合新闻|新闻资讯|新闻|都市(?:生活)?|生活(?:服务|娱乐)?|文艺|娱乐|"
    r"影视(?:剧)?|少儿|科教|财经|文化|信息|教育|文旅|经济(?:生活|资讯)?|金融|公共(?:服务)?|"
    r"农民|农业|戏曲|文体(?:娱乐)?|体育(?:休闲)?|政法|法制|法治|电影|电视剧|民生|时尚|移动|商务|资讯"
    r")(?:频道|台)?$"
)


def group_title(province):
    city = CAPITALS[province]
    return province if city == province else f"{province} · {city}"


def channel_info(name):
    name = re.sub(r"(?:超高清|高清|标清)$", "", name).strip()
    if not name or re.search(r"购物|慢直播|轮播|户外直播|广播频率|测试|天气预报|节目回看|导视", name):
        return None
    alias = ALIASES.get(name)
    if alias:
        province, city_channel, name = alias
        return province, "city" if city_channel else "province", name
    for city, province in RELATED_CITIES.items():
        if name.startswith(city) and len(name) > len(city):
            return province, "related", name
    for province, city in CAPITALS.items():
        if province != city and name.startswith(province + city):
            name = name[len(province):]
        if name.startswith(city):
            tail = name[len(city):].lstrip(" -·")
            if tail.startswith("卫视"):
                if province == city:
                    return province, "province", name
                return province, "related", name
            if tail in ("电视台", "广播电视台") or CORE_CHANNEL.fullmatch(tail):
                return province, "city", name
            if tail:
                return province, "related", name
        if name.startswith(province):
            tail = name[len(province):].lstrip(" -·")
            if tail.startswith(("广播电视总台", "广播电视台", "电视台", "卫视")) or CORE_CHANNEL.fullmatch(tail):
                return province, "province", name
            if tail:
                return province, "related", name
    return None


def station_key(name):
    short = re.sub(r"频道$", "", name)
    return re.sub(r"[\s_\-·]+", "", short).casefold()


def report_public_url(url):
    """Use a digest in the report when a stream path resembles a share token."""
    return public_stream(url) and not OPAQUE_PATH.search(urlsplit(url).path)


def compatible_test(test):
    long = test["long_test"]
    return (test["result"] == long["result"] == "passed" and long.get("hls_input")
            and long.get("tv_media_compatible") and long.get("audio_output")
            and long.get("video_frames", 0) > 0 and long.get("decoded_seconds", 0) >= 300
            and max(test["max_progress_gap_seconds"], long["max_progress_gap_seconds"]) <= 5
            and max(test["first_progress_seconds"], long["first_progress_seconds"]) < 12)


def append_regional(playlist, records, results, reachable=(), featured_reachable=()):
    """Group existing qualified channels and new five-minute passes by province and capital."""
    source = playlist.read_text(encoding="utf-8").splitlines()
    proved = {}
    for (meta, url), test in zip(records, results, strict=True):
        if len(meta) != 1 or "非全天" in meta[0] or not public_stream(url) or not compatible_test(test):
            continue
        tag = meta[0]
        match = re.search(r'(?:^|\s)tvg-name="([^"]+)"', tag)
        name = match[1] if match else tag.rsplit(",", 1)[-1]
        entry = channel_info(name)
        if entry:
            proved[url] = (entry, test["long_test"]["max_progress_gap_seconds"],
                           test["long_test"]["first_progress_seconds"])

    regional = {}
    others = []
    reserved = set()
    for tag, url in zip(source[1::2], source[2::2], strict=True):
        group = re.search(r'group-title="([^"]+)"', tag)[1]
        name = tag.split(",", 1)[1]
        entry = None if group == "央视频道" else channel_info(name)
        if entry:
            _, gap, startup = proved.get(url, (None, 5, 18))
            add_route(regional, entry, url, reachable, gap, startup)
        else:
            others.append((group, name, url))
        reserved.add(url)

    for url, (entry, gap, startup) in proved.items():
        if url not in reserved and report_public_url(url):
            add_route(regional, entry, url, reachable, gap, startup)

    head = []
    tail = []
    featured = set()
    featured_cn = set()
    for group, name, url in others:
        if group == "央视频道":
            head.append((group, name, url))
        else:
            if FEATURED_GROUP.fullmatch(group) and name not in featured:
                featured.add(name)
                if url in featured_reachable:
                    featured_cn.add(name)
            tail.append((group, name, url))
    tail = [(f"精选{len(featured)}台" if FEATURED_GROUP.fullmatch(g) else g, n, u) for g, n, u in tail]

    stats = {}
    added = []
    for province in CAPITALS:
        channels = regional.get(province, {})
        coverage = {"provincial": 0, "capital": 0, "related": 0}
        for _, (name, role, routes) in sorted(channels.items()):
            coverage[{"province": "provincial", "city": "capital", "related": "related"}[role]] += 1
            for url in sorted(routes, key=routes.get):
                added.append((group_title(province), name, url))
        stats[province] = coverage
    rows = head + added + tail
    lines = ["#EXTM3U"]
    for group, name, url in rows:
        lines.extend((f'#EXTINF:-1 group-title="{group}",{name}', url))
    playlist.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return {
        "lines": len(rows), "channels": len({name for _, name, _ in rows}),
        "featured_channels": len(featured), "featured_cn_manifest_checked": len(featured_cn),
        "regions": stats, "regional_channels": sum(sum(v.values()) for v in stats.values()),
        "regional_lines": len(added),
    }


def add_route(groups, entry, url, reachable, gap, startup):
    province, role, name = entry
    group = groups.setdefault(province, {})
    key = station_key(name)
    _, _, routes = group.setdefault(key, (name, role, {}))
    routes[url] = (url not in reachable, urlsplit(url).scheme != "https", gap, startup)


def save_audit(root, summary, records, results, now, run_id):
    """Store the exact regional URLs chosen by the scheduled full audit."""
    path = root / "htv-regional-audit.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"lines": []}
    old_lines = {line["url"]: line for line in old["lines"]}
    playlist = (root / "China-300s-TV.m3u").read_text(encoding="utf-8").splitlines()
    by_url = {url: test["long_test"] for (_, url), test in zip(records, results, strict=True)
              if test["long_test"]["result"] == "passed"}
    local_groups = {group_title(p): p for p in CAPITALS}
    current = []
    legacy = []
    now_text = now.isoformat()
    for tag, url in zip(playlist[1::2], playlist[2::2], strict=True):
        group = re.search(r'group-title="([^"]+)"', tag)[1]
        if group not in local_groups:
            continue
        test = by_url[url]
        line = {"province": local_groups[group], "name": tag.split(",", 1)[1], "url": url,
                "decoded_seconds": test["decoded_seconds"], "max_progress_gap_seconds": test["max_progress_gap_seconds"],
                "tested_at_utc": now_text, "run_id": run_id}
        prior = old_lines.get(url, {})
        for field in ("mainland_city", "mainland_measurement_id"):
            if prior.get(field):
                line[field] = prior[field]
        if report_public_url(url):
            current.append(line)
        else:
            line.pop("url")
            line["url_sha256"] = hashlib.sha256(url.encode()).hexdigest()
            legacy.append(line)
    published = {line["url"] for line in current}
    pending = {}
    for candidate in old.get("pending_candidates", []) + old["lines"]:
        url = candidate["url"]
        last = datetime.datetime.fromisoformat(candidate.get("tested_at_utc", now_text))
        if url not in published and report_public_url(url) and now - last <= datetime.timedelta(days=7):
            pending[url] = {"name": candidate["name"], "url": url, "tested_at_utc": last.isoformat()}
    coverage = summary["regions"]
    summary = dict(summary, verified_regions=sum(any(group.values()) for group in coverage.values()),
                   capitals_with_city_channels=sum(group["capital"] > 0 for group in coverage.values()),
                   regions_with_provincial_channels=sum(group["provincial"] > 0 for group in coverage.values()),
                   missing_capitals=[CAPITALS[p] for p, group in coverage.items() if not group["capital"]],
                   missing_provincial=[p for p, group in coverage.items() if not group["provincial"]])
    evidence = {"checked_at_utc": now_text, "check_runs": [run_id], "summary": summary,
                "regional_group_names": [group_title(p) for p, g in coverage.items() if any(g.values())],
                "lines": current, "legacy_lines": legacy, "pending_candidates": list(pending.values())}
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
