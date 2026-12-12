"""Check scoped aliases and real provincial coverage without fetching live streams."""
import csv
import json

from catalog import DATA, load_catalog


def main():
    catalog = load_catalog()
    assert catalog.location(["四川 Ⅰ 达州综合台"])["city"] == "达州市"
    assert catalog.location(["苏州吴江新闻综合"])["county"] == "吴江区"
    for name, level, place in (("任城新闻综合", "county", "任城区"),
                               ("东营区新闻综合", "county", "东营区"),
                               ("吉林市新闻综合", "city", "吉林市")):
        row = catalog.rows[catalog.resolve("", name, "")]
        assert row["level"] == level and place in (row.get("county"), row.get("city")), (name, row)
    sources = json.loads((DATA / "domestic-sources.json").read_text(encoding="utf-8"))
    with (DATA / "local-programmes.tsv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            assert row["source"] in sources and row["province"] and row["city"], row
            if row["source"] == "programme-guide":
                assert row["station"] and row["evidence_page"].startswith("https://"), row
    print("Provincial channel identities and source records verified")


if __name__ == "__main__":
    main()