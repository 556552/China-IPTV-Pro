"""重建广电机构与频道目录。依赖 xlrd、openpyxl。可用 --input-dir 指定已下载的来源文件。"""
import argparse
import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.request import urlopen

import openpyxl
import xlrd

DATA = Path(__file__).resolve().parents[1] / "data"
FIELDS = "id kind level province city county station name source overseas aliases".split()
LEVELS = {"国家": "central", "省": "province", "省会": "city", "地市": "city", "单列市": "city"}


def source_bytes(source, directory):
    if directory:
        data = (directory / source["filename"]).read_bytes()
    else:
        with urlopen(source["attachment"], timeout=45) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != source["sha256"]:
        raise ValueError(f'{source["title"]} 校验失败，请核对名录版本')
    return data


def sheet(data):
    if data.startswith(b"PK"):
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            return list(book.worksheets[0].values)
        finally:
            book.close()
    table = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
    return [table.row_values(i) for i in range(table.nrows)]


def program_names(settings):
    # 同一节目设置单元格内可能还有广播频率、境外频道和清晰度说明。
    television = re.split(r"广播节目|广播频率", settings, maxsplit=1)[0]
    television = re.sub(r"^电视(?:节目|频道)\s*[：:]", "", television)
    sections = re.split(r"仅限境外落地的?频道\s*[：:]", television)
    for section_index, section in enumerate(sections):
        parts = re.split(r"(?<!\d)\d{1,2}\s*[.、．]", section)
        for part in parts[1:] if len(parts) > 1 else parts:
            name = re.sub(r"[（(][^）)]*(?:同播|高清播出|高清)[）)]", "", part)
            name = re.sub(r"\s+", "", name.strip(" ;；。"))
            if name:
                yield name, int(section_index > 0)


def station_area(station):
    return re.split(r"[（(]|融媒|广播|电视|教育|新闻", station)[0].strip()


def location(province, level, station, geo, overrides):
    name = station_area(station)
    if level in ("central", "province"):
        return "", ""
    if station in overrides:
        return tuple(overrides[station])
    if province == "兵团":
        return "新疆生产建设兵团", name.removeprefix("新疆生产建设兵团")
    prefix = next(c[:2] for c, n in geo.items() if c.endswith("0000") and n.startswith(province))
    if level == "city":
        matches = [n for c, n in geo.items() if c[:2] == prefix and c.endswith("00")
                   and not c.endswith("0000") and name.startswith(n.removesuffix("市"))]
        return max(matches, key=len, default=name), ""
    # 同省重名区县须核对上级地市；优先使用最长的完整区县名。
    matches = []
    for code, area in geo.items():
        if code.startswith(prefix) and not code.endswith("00") and name.endswith(area):
            parent = geo.get(code[:4] + "00", province + "市" if geo[prefix + "0000"].endswith("市") else "省直辖")
            matches.append((parent, area))
    if matches:
        length = max(len(area) for _, area in matches)
        matches = [m for m in matches if len(m[1]) == length]
        qualified = [m for m in matches if m[0] in name]
        if len(qualified or matches) == 1:
            return (qualified or matches)[0]
    return "", name


def make_catalog(sources, rules, directory):
    geo = dict(line.split(maxsplit=1) for line in source_bytes(sources["divisions"], directory).decode().splitlines())
    owners = {}
    rows = []
    aliases = rules["aliases"]

    def add(key, kind, level, province, station, name, source, overseas=0, alias=""):
        city, county = location(province, level, station, geo, rules["locations"])
        label = aliases.get(key, {})
        if label and label["name"] != name:
            raise ValueError(f"{key} 的频道名已变更，请复核别名")
        rows.append(dict(zip(FIELDS, (key, kind, level, "" if level == "central" else province,
                                      city, county, station, name, source, overseas,
                                      label.get("aliases", alias)))))

    for source in ("general", "education"):
        for row in sheet(source_bytes(sources[source], directory))[1:]:
            province, tier, station, licence = row[:4]
            station = station.strip()
            level = LEVELS[tier]
            owners[station.replace("市", "")] = (level, province)
            if source == "general" and not row[6]:
                continue
            programs = list(program_names(row[4] if source == "general" else row[5]))
            if source == "general" and len(programs) != int(row[6]):
                raise ValueError(f"{station} 的解析数量与来源公布的 {row[6]:g} 套不符")
            for i, (name, overseas) in enumerate(programs, 1):
                add(f"nrta-{int(licence)}-{i:03}", "channel", level, province, station, name, source, overseas)

    local = defaultdict(list)
    with (DATA / "domestic-county-programs.tsv").open(encoding="utf-8", newline="") as f:
        for channel in csv.DictReader(f, delimiter="\t"):
            local[channel["licence"]].append(channel)
    for province, station, licence in sheet(source_bytes(sources["county"], directory))[1:]:
        key = str(int(licence))
        add("nrta-" + key, "station", "county", province, station.strip(), station.strip(), "county")
        programmes = local.pop(key, [])
        if len({r["name"] for r in programmes}) != len(programmes):
            raise ValueError(f"{station} 的县级频道名称重复")
        for i, channel in enumerate(programmes, 1):
            if channel["source"] not in sources:
                raise ValueError(f"{station} 的频道缺少来源记录")
            add(f"nrta-{key}-{i:03}", "channel", "county", province, station.strip(), channel["name"], channel["source"])

    if local:
        raise ValueError(f"县级频道表含未知许可证 {', '.join(local)}")
    for source in ("pay", "mobile"):
        for row in sheet(source_bytes(sources[source], directory))[2:]:
            alias = ""
            if source == "pay":
                category = row[0].replace("\n", "") or category
                if "电视" not in category:
                    continue
                station = row[2].replace("\n", "").strip() or station
                name = row[3].strip()
            else:
                _, station, name, alias = row
            # 部分付费频道的开办方是独立单位，归属在数据文件内维护。
            owner = station.replace("市", "")
            level, province = owners.get(owner) or rules["owners"][station]
            uid = hashlib.sha256(f"{station}/{name}".encode()).hexdigest()[:16]
            add(f"nrta-{source}-{uid}", "channel", level, province, station, name, source, alias=alias)
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("目录中存在重复标识，请检查许可证或来源")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, help="使用与来源清单 SHA-256 匹配的本地文件")
    args = parser.parse_args()
    sources = json.loads((DATA / "domestic-sources.json").read_text(encoding="utf-8"))
    rules = json.loads((DATA / "domestic-rules.json").read_text(encoding="utf-8"))
    rows = make_catalog(sources, rules, args.input_dir)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (DATA / "domestic.tsv").write_text(output.getvalue(), encoding="utf-8")
    print(f"已导入 {len(rows)} 条国内频道及播出机构记录。")


if __name__ == "__main__":
    main()