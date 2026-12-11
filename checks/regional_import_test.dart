import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import '../lib/common/utils/iptv_parser.dart';

Future<String> load(HttpClient client, String file) async {
  final uri = Uri.parse('https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/$file');
  final response = await (await client.getUrl(uri)).close();
  expect(response.statusCode, 200);
  return response.transform(utf8.decoder).join();
}

void main() {
  test('HTV imports the original URL with the published regional groups', () async {
    final client = HttpClient();
    final source = await load(client, 'China-300s-TV.m3u');
    final evidence = jsonDecode(await load(client, 'htv-regional-audit.json'));
    client.close();
    final groups = await parseIptvSource(source);
    expect(groups.first.name, '央视频道');
    expect(groups.first.list.map((c) => c.name).toSet().length, 19);
    final urls = source.split('\n').where((l) => l.startsWith('http://') || l.startsWith('https://')).toList();
    final parsed = groups.expand((g) => g.list).toList();
    expect(parsed.map((c) => c.url).toList(), urls);
    expect(parsed.every((c) => c.name == c.name.trim() && c.url == c.url.trim()), isTrue);
    final safeUrls = (evidence['lines'] as List).map((r) => r['url']).toSet();
    final groupNames = (evidence['regional_group_names'] as List).toSet();
    final localGroups = groups.where((g) => groupNames.contains(g.name)).toList();
    final local = localGroups.expand((g) => g.list).toList();
    expect(local.map((c) => c.url).toSet().containsAll(safeUrls), isTrue);
    expect(local.length, safeUrls.length + (evidence['legacy_lines'] as List).length);
    expect(local.map((c) => c.name).toSet().length, evidence['summary']['regional_channels']);
    expect(localGroups.length, evidence['summary']['verified_regions']);
    print('HTV_REGIONS areas=${localGroups.length} channels=${local.map((c) => c.name).toSet().length} urls=${local.length}');
  });
}
