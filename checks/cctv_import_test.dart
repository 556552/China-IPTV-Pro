import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import '../lib/common/utils/iptv_parser.dart';

Future<String> fetch(HttpClient client, String file) async {
  final url = Uri.parse('https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/$file');
  final response = await (await client.getUrl(url)).close();
  expect(response.statusCode, 200);
  return response.transform(utf8.decoder).join();
}

void main() {
  test('HTV imports the latest published CCTV group and preserves media addresses', () async {
    final client = HttpClient();
    final source = await fetch(client, 'China-300s-TV.m3u');
    final audit = jsonDecode(await fetch(client, 'htv-cctv-audit.json'));
    client.close();
    final groups = await parseIptvSource(source);
    expect(groups.first.name, '央视频道');
    final cctv = groups.first.list;
    final expectedNames = (audit['lines'] as List).map((row) => row['name']).toSet();
    expect(cctv.map((row) => row.name).toSet(), expectedNames);
    expect(expectedNames.length, audit['status']['cctv_channels']);
    expect(cctv.map((row) => row.url).toList(),
      (audit['lines'] as List).map((row) => row['url']).toList());
    final channels = groups.expand((g) => g.list);
    final urls = source.split('\n').where((s) => s.startsWith('https://') || s.startsWith('http://'));
    expect(channels.map((c) => c.url).toList(), urls.toList());
    expect(channels.every((c) => c.url == c.url.trim() && c.name == c.name.trim()), isTrue);
    print('CCTV_IMPORT stations=${expectedNames.length} urls=${cctv.length} groups=${groups.map((g) => g.name).join(",")}');
  });
}
