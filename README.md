# China IPTV Pro 电视订阅

按央级、省级、市级、县级、港澳台、中国国际及国外国家或地区浏览：[电视台与频道目录](dist/catalog/README.md)。按相同分类导入播放器：[分组 M3U](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-Classified.m3u) · [分组 TXT](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-Classified.txt)。每条线路标注本次采用的 60 秒、300 秒解码或国外 8 秒快检结果。

省份索引列出各地已收录的市级频道、县级持证机构，以及仍待补充频道名的机构数。省份页面提供省局批复、播出安排、地方台直播平台和节目指南的出处。第三方节目指南中的名称标为待核，可播线路单独按解码结果统计。[按省查看覆盖情况](dist/catalog/README.md)

市县专项复查逐条记录连接结果和 60 秒音视频解码结果。同源返回 HTTP 429 时，其余线路记录为暂缓。通过复检的市县线路已并入分组订阅，后续由定时审核复测。[市县复检 M3U](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/Local-Recheck.m3u) · [逐条复检记录](dist/local-recheck.json)

国内目录以广电总局 2026 年 11 月名录为底本，并用省级公开资料补充具体节目。县级总表公布 2,097 家持证机构，缺少频道名称的机构保留在相应市县。国外名录使用 iptv-org 的现行频道记录。目录保留待核条目，分组订阅收录通过检测的线路。[国内名录来源](data/domestic-sources.json) · [国际频道数据来源](https://github.com/iptv-org/database) · [本轮连接复核记录](dist/connection-check.json)

电视设备可用 **电视兼容版**：[M3U](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-TV.m3u) · [TXT](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-TV.txt)。复制原始文件地址到播放器，不要复制 GitHub 预览页。如果播放器不支持网络订阅，可以下载匹配格式的文件后本地导入。

- **电视兼容版**：本轮通过至少 60 秒音视频解码的 HTTPS HLS，优先排列通过 300 秒检测的线路。筛除需要额外请求头的线路，只保留最高 1080p 的 H.264/AAC。TXT 不包含地址有逗号的线路，避免两列导入格式被误拆。
- **电视 300 秒版**：[M3U](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-300s-TV.m3u) · [TXT](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-300s-TV.txt)。仅保留符合电视兼容条件且通过 300 秒检测的线路；不会把 60 秒线路标成 300 秒。 此 M3U 的精选分组收录最多 100 个连续三轮通过五分钟检测、最近一轮起播低于 12 秒的不同频道，优先排列最近两天内经大陆节点成功取得直播清单的主线路。央视频道集中在「央视频道」分组，优先采用大陆节点成功打开清单的线路。此分组要求至少本轮五分钟音视频复检通过。部分电视适用线路通过 HTTP 提供。 [央视频道检测记录](dist/htv-cctv-audit.json) 记录已发布线路及仍待合格源的频道。其余频道可在「其他已验证」中找到。
- **省会及地方频道**。电视 300 秒版按「省份 · 省会」或直辖市名称分组，收录五分钟音视频检测通过的省级台、市台和相关地方台。[地区检测记录](dist/htv-regional-audit.json) 分别列出各地区已上线和待补的覆盖情况。
- **Premium**：[M3U](https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-Premium.m3u)。仍要求连续三轮通过 300 秒。没有合格线路时返回空的 M3U，而不是 404；日常看台请先用电视兼容版。

检测允许直播流最多 18 秒起播，起播后仍要求进度不能停超过 5 秒。云端通过不等于每台电视或每个网络都能播放。若一个频道都没导入，先确认选的是 M3U 或 TXT 对应的导入类型；若列表已出现但不能播放，请记录播放器名称、订阅文件和频道名称。[自动检测报告](dist/playback-audit.json) 会随完整检测更新。
