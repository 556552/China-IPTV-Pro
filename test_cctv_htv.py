import tempfile
from pathlib import Path

import cctv_htv

assert cctv_htv.channel_id("CCTV-5 体育") == "5"
assert cctv_htv.channel_id("CCTV-5+ 体育赛事") == "5+"
assert cctv_htv.channel_id("CCTV-4 America") == "4us"
assert cctv_htv.channel_id("CCTV-4K 超高清") is None
assert not cctv_htv.public_stream("https://example.net/live.m3u8?auth=example")
assert not cctv_htv.public_stream("http://192.168.0.1/live.m3u8")

with tempfile.TemporaryDirectory() as directory:
    playlist = Path(directory) / "channels.m3u"
    playlist.write_text('#EXTM3U\n#EXTINF:-1 group-title="精选2台",CCTV-5 体育\n'
                        'https://old.example.net/cctv5.m3u8\n'
                        '#EXTINF:-1 group-title="精选2台",地方台\nhttps://local.example.net/tv.m3u8\n')
    hls = {"result": "passed", "decoded_seconds": 300, "hls_input": True, "tv_media_compatible": True,
           "audio_output": True, "video_frames": 7500, "max_progress_gap_seconds": 2,
           "first_progress_seconds": 3}
    short = dict(hls, decoded_seconds=60, long_test=hls)
    https = "https://overseas.example.net/cctv5.m3u8"
    mainland = "http://mainland.example.net/cctv5.m3u8"
    feed = [
        (["#EXTINF:-1,CCTV-5 体育"], https),
        (["#EXTINF:-1,CCTV-5 体育"], mainland),
        (["#EXTINF:-1,CCTV-5 体育"], "https://incorrect.example.net/cctv5p.m3u8"),
        (["#EXTINF:-1,CCTV-5+ 体育赛事"], "https://plus.example.net/live.m3u8"),
        (["#EXTINF:-1,CCTV-16 奥林匹克"], "https://failed.example.net/live.m3u8"),
    ]
    results = [short] * 4 + [dict(short, long_test=dict(hls, audio_output=False))]
    counts = cctv_htv.publish(playlist, feed, results, {mainland})
    published = playlist.read_text()
    assert published.splitlines()[2] == mainland
    assert "地方台" in published and "精选1台" in published
    assert "incorrect.example.net" not in published and "failed.example.net" not in published
    assert counts["cctv_channels"] == 2 and counts["featured_channels"] == 1
    assert "CCTV-16 奥林匹克" in counts["cctv_missing"]
    assert counts == cctv_htv.publish(playlist, feed, results, {mainland})
    assert published == playlist.read_text()

print("CCTV group, route order, failures and idempotence verified")
