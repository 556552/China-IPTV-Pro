"""Publish the station directory and group verified routes by broadcaster jurisdiction."""
import argparse
import csv
from itertools import chain
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

from audit import records, tv_url_compatible
from route_health import url_digest
from regional_htv import ALIASES
from world_catalog import REGIONS, load_channels, read_rows

DATA = Path(__file__).parent / "data"
DIST = Path("dist")
LEVEL = {"central": "央级", "province": "省级", "city": "市级", "county": "县级",
         "region": "港澳台", "foreign": "国外", "unassigned": "归属待核"}
PAGE_SIZE = 500
ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def key(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"频道$|[\s_·-]+", "", text)


def local_name(value):
    return re.sub(r"(?:特别行政区|自治县|自治州|地区|[省市县区])$", "", value)


def prefix_names(row):
    return {x for x in (row.get("province"), row.get("city"), row.get("county"),
                        row["station"].split("广播电视")[0].split("融媒体")[0]) if x}


def unique(index, aliases):
    matches = {item for alias in aliases for item in index.get(key(alias), ())}
    return next(iter(matches)) if len(matches) == 1 else None


def international(row):
    return row.get("overseas") == "1" or row.get("international") or (
        row["level"] == "central" and re.search(r"CGTN|中文国际", row["name"], re.I))


def group_title(row):
    level = row["level"]
    if level in ("foreign", "region"):
        return ("中国国际 · " if international(row) else "") + row["group"]
    parts = [LEVEL.get(level, LEVEL["unassigned"])]
    for place in ("province", "city", "county"):
        value = row.get(place)
        if value and value not in parts and value != "中央":
            parts.append(value)
    if international(row):
        parts.insert(0, "中国国际")
    return " · ".join(parts)


class Catalog:
    def __init__(self, domestic, world):
        self.rows = {}
        self.by_alias = defaultdict(lambda: defaultdict(set))
        self.by_id = {}
        self.places = defaultdict(set)
        self.known_regions = {}
        self.county_stations = defaultdict(set)
        self.global_aliases = defaultdict(set)
        for row in domestic:
            ident = row["id"]
            self.rows[ident] = row
            if row["level"] not in LEVEL or not row["name"]:
                raise ValueError(f"Invalid domestic record {ident}")
            if row["kind"] == "station":
                self.county_stations[(row["province"], row["city"], row["county"])].add(row["station"])
            aliases = set(filter(None, row.get("aliases", "").split("|")))
            if row["kind"] == "channel":
                # Generic names such as 综合频道 recur across unrelated broadcasters.
                prefixes = prefix_names(row)
                aliases.update(local_name(p) + row["name"] for p in prefixes
                               if p == (row.get("county") or row.get("city")) or row["level"] == "province")
                if row["source"] in ("pay", "mobile") or row["name"].startswith("CGTN") or any(
                        local_name(p) and local_name(p) in row["name"] for p in prefixes):
                    aliases.add(row["name"])
                for alias in aliases:
                    self.by_alias["cn"][key(alias)].add(ident)
            # Use only unambiguous administrative names to group unmatched local feeds.
            if row["level"] in ("province", "city", "county"):
                geo = (row["level"], row["province"], row.get("city", ""), row.get("county", ""))
                place = next((x for x in reversed(geo[1:]) if x), "")
                if place:
                    for alias in {place, local_name(place)}:
                        if len(alias) >= 2:
                            self.places[alias].add(geo)
        self.local_prefixes = defaultdict(set)
        for prefix, areas in self.places.items():
            for area in areas:
                self.local_prefixes[(area[1], prefix)].add(area)
        self.prefixes = sorted(self.places, key=len, reverse=True)
        # Keep official channel aliases as a separate lookup while importing world IDs.
        domestic_alias = {name: ids.copy() for name, ids in self.by_alias["cn"].items()}
        for item in world:
            ident, country = item["id"], item["country"]
            aliases = [item["name"], *item.get("aliases", [])]
            official = unique(domestic_alias, aliases) if country == "cn" else None
            if official:
                ident = official
                if item["level"] == "international":
                    self.rows[ident]["international"] = True
            else:
                row = dict(item, kind="channel", station="", source="iptv-org")
                if country.upper() in REGIONS:
                    row.update(level="region", group="港澳台 · " + REGIONS[country.upper()],
                               international=item["level"] == "international")
                elif item["level"] in ("unassigned", "international"):
                    row.update(self.location(aliases))
                    row["international"] = item["level"] == "international"
                self.rows[ident] = row
            self.by_id[item["id"].casefold()] = ident
            if item["level"] == "foreign":
                for alias in aliases:
                    self.global_aliases[key(alias)].add(ident)
            if country in ("cn", "hk", "mo", "tw"):
                for alias in aliases:
                    self.by_alias[country][key(alias)].add(ident)
            if country.upper() in REGIONS:
                self.known_regions[country] = "港澳台 · " + REGIONS[country.upper()]

    def location(self, aliases):
        for name in aliases:
            if re.match(r"^(CCTV|CGTN|CETV|中央电视台|中国教育电视台|中国国际电视台)", name, re.I):
                return {"level": "central"}
            for prefix in self.prefixes:
                if not name.startswith(prefix) or len(self.places[prefix]) != 1:
                    continue
                area = next(iter(self.places[prefix]))
                tail = name[len(prefix):].lstrip("省市 ·|Ⅰ丨-")
                # Some playlists prefix municipal and county callsigns with a province or city.
                for child in self.prefixes:
                    if tail.startswith(child):
                        choices = {a for a in self.local_prefixes.get((area[1], child), ())
                                   if (area[0] == "province" and a[0] in ("county", "city")) or
                                      (area[0] == "city" and a[0] == "county" and a[2] == area[2])}
                        if len(choices) == 1:
                            area = next(iter(choices))
                            break
                return dict(zip(("level", "province", "city", "county"), area))
            if name in ALIASES:
                province, _, canonical = ALIASES[name]
                if name != canonical and any(canonical.startswith(p) for p in self.prefixes):
                    return self.location([canonical])
                return {"level": "unassigned", "province": province}
        return {"level": "unassigned"}

    def resolve(self, tvg_id, name, group):
        base = tvg_id.partition("@")[0].casefold()
        if base in self.by_id:
            return self.by_id[base]
        country = base.rsplit(".", 1)[-1]
        if country not in self.by_alias:
            country = next((c for c, n in (("hk", "香港"), ("mo", "澳门"), ("tw", "台湾"))
                            if n in group), "cn")
        aliases = [name]
        if country == "cn":
            # Recognize region banners such as “四川 Ⅰ 达州综合台” before consulting aliases.
            split = re.split(r"\s*[Ⅰ丨|·]\s*", name, maxsplit=1)
            if len(split) == 2 and any(a[0] == "province" for a in self.places.get(split[0].strip(), ())):
                located = self.location([split[1]])
                if located.get("province") == split[0].strip():
                    aliases.append(split[1])
        ident = unique(self.by_alias[country], aliases)
        if ident:
            return ident
        # A shared alias from different territories is insufficient to join their records.
        if country == "cn" and not self.by_alias["cn"].get(key(name)):
            alternatives = {i for c in ("hk", "mo", "tw") for i in self.by_alias[c].get(key(name), ())}
            if len(alternatives) == 1:
                return alternatives.pop()
        if country == "cn" and not base and len(key(name)) >= 4:
            foreign = unique(self.global_aliases, [name])
            if foreign and not self.by_alias["cn"].get(key(name)):
                return foreign
        ident = "stream/" + country + "/" + (base or key(name))
        if ident not in self.rows:
            row = dict(name=name, kind="channel", station="", country=country, source="订阅源")
            if country in self.known_regions:
                row.update(level="region", group=self.known_regions[country])
            else:
                row.update(self.location([name]))
                row["international"] = bool(re.match(r"CGTN|中国国际电视台|CCTV[- ]?4(?![K\d])", name, re.I))
                if row.get("level") == "county":
                    county_stations = self.county_stations.get((row.get("province"), row.get("city"), row.get("county")), ())
                    if len(county_stations) == 1:
                        row["station"] = next(iter(county_stations))
            self.rows[ident] = row
        return ident

def categorized_routes(catalog, sources):
    routes, coverage = [], defaultdict(set)
    seen = set()
    for path, status in sources:
        for meta, url in records(path, allow_empty=True):
            attrs = dict(ATTR.findall(meta[0]))
            name = attrs.get("tvg-name") or meta[0].split(",", 1)[-1]
            ident = catalog.resolve(attrs.get("tvg-id", ""), name, attrs.get("group-title", ""))
            if (ident, url) in seen:
                continue
            row = catalog.rows[ident]
            coverage[ident].add(status)
            group = group_title(row)
            routes.append((group, name, attrs.get("tvg-id", ""), url, meta, status))
            seen.add((ident, url))
    # Preserve the audit order of equivalent alternatives for each channel.
    return sorted(routes, key=lambda r: (r[0], key(r[1]))), coverage


def safe_attr(value):
    return value.replace('"', "'").replace("\r", "").replace("\n", " ")


def write_playlists(root, routes):
    m3u, txt = ["#EXTM3U"], []
    last = None
    for group, name, ident, url, meta, status in routes:
        attrs = dict(ATTR.findall(meta[0]))
        attrs.update({"tvg-id": ident, "tvg-name": name, "group-title": group})
        attrs = " ".join(f'{k}="{safe_attr(v)}"' for k, v in attrs.items())
        m3u.extend([f"#EXTINF:-1 {attrs},{name} [{status}]", *meta[1:], url])
        if len(meta) == 1 and "," not in url and url.startswith(("http://", "https://")):
            if last != group:
                txt.append(group.replace(",", "，") + ",#genre#")
                last = group
            txt.append(name.replace(",", "，") + "," + url)
    for ext, lines in (("m3u", m3u), ("txt", txt)):
        (root / f"China-Classified.{ext}").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def regroup_tv(root, by_url, local_checks):
    # Retain the codec, HTTP-header and TXT restrictions of the original TV exports.
    path = root / "China-TV.m3u"
    entries = records(path, allow_empty=True)
    txt_path = root / "China-TV.txt"
    text_urls = {line.partition(",")[2] for line in txt_path.read_text(encoding="utf-8").splitlines()}
    seen = {url for _, url in entries}
    if local_checks:
        for meta, url in records(root / "Local-Recheck.m3u", allow_empty=True):
            test = local_checks.get(url_digest(url), {}).get("decode", {})
            if (url in seen or test.get("result") != "passed" or not test.get("tv_media_compatible")
                    or not tv_url_compatible((meta, url), test.get("hls_input", False))):
                continue
            name = dict(ATTR.findall(meta[0])).get("tvg-name") or meta[0].split(",", 1)[1].split(" [")[0]
            entries.append(([f"#EXTINF:-1,{name.replace(',', '，')}"], url))
            seen.add(url)
            if "," not in url:
                text_urls.add(url)
    sections = defaultdict(list)
    for (info,), url in entries:
        group = by_url.get(url, "归属待核")
        sections[group].append((info.split(",", 1)[1], url))
    lines, txt = ["#EXTM3U"], []
    for group in sorted(sections):
        members = sections[group]
        for name, url in members:
            lines.extend([f'#EXTINF:-1 group-title="{safe_attr(group)}",{name}', url])
        valid = [name + "," + url for name, url in members if url in text_urls]
        if valid:
            txt.extend([group.replace(",", "，") + ",#genre#", *valid])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    txt_path.write_text("\n".join(txt or ["全部频道,#genre#"]) + "\n", encoding="utf-8")


def cell(value):
    return re.sub(r"([\\|`*_\[\]])", r"\\\1", str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")).replace("\n", " ")


def sections(row):
    if row["level"] == "foreign":
        return [("国外频道", row["country"].upper(), row["group"].split(" · ")[-1])]
    if row["level"] == "region":
        pages = [("港澳台", row["country"].upper(), row["group"].split(" · ")[-1])]
        if international(row):
            pages.append(("中国国际", "中国国际", "中国国际频道"))
        return pages
    area = row.get("province") or ("中央" if row["level"] == "central" else "归属待核")
    pages = [("中国内地", area, area)]
    if international(row):
        pages.append(("中国国际", "中国国际", "中国国际频道"))
    return pages


def write_directory(root, catalog, coverage, checked_at):
    dest = root / "catalog"
    dest.mkdir(exist_ok=True)
    pages, tally = defaultdict(list), Counter()
    for ident, row in catalog.rows.items():
        for page in sections(row):
            pages[page].append((ident, row))
        tally[row["kind"]] += 1
    index = ["# 电视台与频道目录", "", f"国内线路最近一次完整解码审核时间为 {checked_at}。各页列出收录的频道及持证机构，可在省份页内搜索市、县或台名。",
             "", "「线路待核」表示本期没有通过检测的线路。「持证机构」用于仅有机构名称的记录。国外收录范围随上游数据库更新。", "",
             "[分组播放列表 M3U](../China-Classified.m3u) · [TXT](../China-Classified.txt) · [线路检测报告](../playback-audit.json) · [名录来源](../../data/domestic-sources.json)"]
    registry = json.loads((DATA / "domestic-sources.json").read_text(encoding="utf-8"))
    written, previous = set(), None
    for (section, slug, label), items in sorted(pages.items(), key=lambda p: (
            ("中国内地", "中国国际", "港澳台", "国外频道").index(p[0][0]), p[0][1] != "中央", p[0][2])):
        if section != previous:
            index.extend(["", "## " + section, ""])
            previous = section
            if section == "中国内地":
                index.extend(["| 地区 | 市级频道记录 | 县级持证机构 | 已有名录或平台频道的机构 | 仅有第三方节目表的机构 | 尚无具体频道的机构 |",
                              "| --- | ---: | ---: | ---: | ---: | ---: |"])
        items.sort(key=lambda i: (list(LEVEL).index(i[1]["level"]), i[1].get("city", ""),
                                  i[1].get("county", ""), i[1]["station"], i[1]["name"], i[0]))
        stations = {r["station"] for _, r in items if r["kind"] == "station" and r["level"] == "county"}
        named = {r["station"] for _, r in items if r["level"] == "county" and r["kind"] == "channel"
                 and r["source"] in registry and r["source"] != "programme-guide"}
        guide_only = ({r["station"] for _, r in items if r["source"] == "programme-guide"} & stations) - named
        chunk_links = []
        for offset in range(0, len(items), PAGE_SIZE):
            page_no = offset // PAGE_SIZE + 1
            filename = f"{slug}{'-'+str(page_no) if page_no > 1 else ''}.md"
            written.add(filename)
            chunk_links.append(f"[{cell(label) if page_no == 1 else str(page_no)}]({quote(filename)})")
            lines = [f"# {cell(label)}", "", "[返回目录](README.md)", ""]
            if stations:
                lines.extend([f"持证县级机构 {len(stations)} 家，已收录具体频道 {len(named & stations)} 家，"
                              f"其余 {len(stations - named)} 家中，{len(guide_only)} 家有待核实的第三方节目表记录。", ""])
            if len(items) > PAGE_SIZE:
                total = (len(items) + PAGE_SIZE - 1) // PAGE_SIZE
                navigation = (f"[{n}]({quote(slug + ('-' + str(n) if n > 1 else '') + '.md')})" for n in range(1, total+1))
                lines.extend(["分页 " + " · ".join(navigation), ""])
            lines.extend(["| 层级与地区 | 播出机构 | 频道或机构（常用名） | 登记来源 | 线路状态 |", "| --- | --- | --- | --- | --- |"])
            for ident, row in items[offset:offset + PAGE_SIZE]:
                status = "、".join(sorted(coverage[ident])) if ident in coverage else (
                    "持证机构" if row["kind"] == "station" else "播出及线路待核" if row["source"] == "programme-guide" else "线路待核")
                alias = row.get("aliases", "")
                alias = alias.split("|")[0] if isinstance(alias, str) else ""
                name = row["name"] + ("（" + alias + "）" if alias and alias != row["name"] else "")
                source = {"iptv-org": "iptv-org", "订阅源": "订阅源名称待核"}.get(row["source"], "广电名录")
                evidence = registry.get(row["source"], {})
                if row.get("evidence_page"):
                    source = f'[{cell(evidence["label"])}]({row["evidence_page"]})'
                elif evidence.get("label"):
                    source = f'[{cell(evidence["label"])}]({evidence["page"]})'
                lines.append("| " + " | ".join([cell(group_title(row)), cell(row["station"] or "—"),
                                                cell(name), source, cell(status)]) + " |")
            (dest / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
        if section == "中国内地":
            city = sum(r["level"] == "city" and r["source"] in registry for _, r in items)
            index.append(f"| {' · '.join(chunk_links)} | {city} | {len(stations)} | {len(stations & named)} | "
                         f"{len(guide_only)} | {len(stations - named - guide_only)} |")
        else:
            index.append("- " + " · ".join(chunk_links) + f"（{len(items):,} 项）")
    # Only this directory contains our generated navigation pages.
    for old in dest.glob("*.md"):
        if old.name != "README.md" and old.name not in written:
            old.unlink()
    (dest / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    return dict(tally)


def candidate_names(root, path):
    snapshot = root / "candidate-channels.jsonl"
    if path:
        names = set()
        for meta, _ in records(path):
            attrs = dict(ATTR.findall(meta[0]))
            names.add((attrs.get("tvg-id", ""), attrs.get("tvg-name", ""), attrs.get("group-title", "")))
        with snapshot.open("w", encoding="utf-8") as f:
            for identity in sorted(names):
                f.write(json.dumps(identity, ensure_ascii=False) + "\n")
    return read_rows(snapshot)


def load_catalog(root=DIST):
    with (DATA / "domestic.tsv").open(encoding="utf-8", newline="") as official, (
        DATA / "local-programmes.tsv"
    ).open(encoding="utf-8", newline="") as programmes:
        return Catalog(chain(csv.DictReader(official, delimiter="\t"),
                                csv.DictReader(programmes, delimiter="\t")), load_channels(root))


def main(root=DIST, candidates=None):
    catalog = load_catalog(root)
    for channel_id, name, group in candidate_names(root, candidates):
        if name:
            catalog.resolve(channel_id, name, group)
    sources = [(root / "China-300s.m3u", "300 秒解码"), (root / "China-All.m3u", "60 秒解码"),
               (root / "World-Sample.m3u", "短时快检")]
    checked = json.loads((root / "playback-audit.json").read_text(encoding="utf-8"))["checked_at_utc"]
    # A complete later audit supersedes this targeted supplement.
    local_report = root / "local-recheck.json"
    local = json.loads(local_report.read_text(encoding="utf-8")) if local_report.exists() else {}
    local_checked = local.get("checked_at_utc", "")
    if local_checked > checked:
        sources.append((root / "Local-Recheck.m3u", "60 秒专项复检"))
    routes, coverage = categorized_routes(catalog, sources)
    write_playlists(root, routes)
    regroup_tv(root, {r[3]: r[0] for r in reversed(routes)}, local.get("lines") if local_checked > checked else None)
    stats = write_directory(root, catalog, coverage, checked)
    stats.update(with_routes=len(coverage), routes=len(routes), checked_at_utc=checked)
    if local_checked > checked:
        stats["local_recheck_at_utc"] = local_checked
    (root / "catalog" / "coverage.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", type=Path, help="refresh candidate channel names for the directory")
    main(candidates=parser.parse_args().candidates)