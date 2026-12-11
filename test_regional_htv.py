import tempfile
from pathlib import Path

import regional_htv

assert len(regional_htv.CAPITALS) == 31
assert regional_htv.channel_info("河北石家庄新闻综合") == ("河北", "city", "石家庄新闻综合")
assert regional_htv.channel_info("河北卫视") == ("河北", "province", "河北卫视")
assert regional_htv.channel_info("成都简阳新闻综合") == ("四川", "related", "成都简阳新闻综合")
assert regional_htv.channel_info("深圳卫视") == ("广东", "related", "深圳卫视")
assert regional_htv.channel_info("CCTV-1 综合") is None
assert regional_htv.channel_info("东方卫视") == ("上海", "province", "东方卫视")
assert regional_htv.channel_info("上海宝山慢直播") is None

with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "TV.m3u"
    original = (
        '#EXTM3U\n'
        '#EXTINF:-1 group-title="央视频道",CCTV-1 综合\nhttps://cctv.example.org/live.m3u8\n'
        '#EXTINF:-1 group-title="精选2台",河北卫视\nhttps://hebei.example.org/live.m3u8\n'
        '#EXTINF:-1 group-title="精选2台",国际新闻\nhttps://world.example.org/live.m3u8\n'
    )
    path.write_text(original)
    test = {
        "result": "passed", "max_progress_gap_seconds": 2, "first_progress_seconds": 3,
        "long_test": {"result": "passed", "decoded_seconds": 300,
                      "hls_input": True, "tv_media_compatible": True,
                      "audio_output": True, "video_frames": 7500,
                      "max_progress_gap_seconds": 2, "first_progress_seconds": 3},
    }
    good_url = "http://sjz.example.org/live.m3u8"
    broken_url = "https://xining.example.org/noaudio.m3u8"
    records = [
        (["#EXTINF:-1,石家庄新闻综合"], good_url),
        (["#EXTINF:-1,西宁新闻综合"], broken_url),
    ]
    results = [test, dict(test, long_test=dict(test["long_test"], audio_output=False))]
    report = regional_htv.append_regional(path, records, results)
    assert report["regions"]["河北"] == {"provincial": 1, "capital": 1, "related": 0}
    assert report["regions"]["青海"]["capital"] == 0
    assert report["featured_channels"] == 1 and report["regional_channels"] == 2
    playlist = path.read_text()
    assert playlist.splitlines()[1].endswith("CCTV-1 综合")
    assert 'group-title="河北 · 石家庄",石家庄新闻综合' in playlist
    assert good_url in playlist and broken_url not in playlist
    regional_htv.append_regional(path, records, results)
    assert path.read_text() == playlist

print("Verified regional classification, evidence gates and HTV playlist output")
