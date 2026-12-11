import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import '../lib/common/utils/iptv_parser.dart';

Future<String> readReleaseFile(HttpClient client, String path) async {
  final request = await client.getUrl(Uri.parse(
    'https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/$path',
  ));
  final response = await request.close();
  expect(response.statusCode, 200);
  return response.transform(utf8.decoder).join();
}

void main() {
  test('HTV imports every published provincial TV route', () async {
    final client = HttpClient();
    addTearDown(client.close);
    final files = await Future.wait([
      readReleaseFile(client, 'China-Capital-Direct.m3u'),
      readReleaseFile(client, 'htv-provincial-audit.json'),
    ]);
    final playlist = files[0];
    expect(playlist, startsWith('#EXTM3U\n'));
    final report = jsonDecode(files[1]) as Map<String, dynamic>;
    expect(report['checked_at_utc'], '2026-12-11T08:21:50.063Z');
    final published = (report['published'] as List).cast<Map<String, dynamic>>();
    final summary = report['summary'] as Map<String, dynamic>;
    final groups = await parseIptvSource(playlist);
    final routes = <String, Map<String, String>>{};
    for (final group in groups) {
      for (final track in group.list) {
        expect(routes.containsKey(track.url), isFalse);
        routes[track.url] = {'group': group.name, 'name': track.name};
      }
    }

    final expectedUrls = playlist.split('\n').where(
      (line) => line.startsWith('https://') || line.startsWith('http://'),
    );
    expect(routes.keys, orderedEquals(expectedUrls));
    expect(published.length, summary['verified_routes']);
    expect(summary['mainland_with_provincial_tv'], 30);
    expect(routes.length, 111);
    expect(routes.length,
      (summary['verified_routes'] as int) + (summary['unverified_existing_routes'] as int));
    for (final row in published) {
      expect(routes[row['url']], {'group': row['province'], 'name': row['name']});
    }
    final shandong = groups.singleWhere((group) => group.name == '山东');
    final shandongNames = shandong.list.map((item) => item.name).toSet();
    expect(shandongNames, contains('山东教育卫视'));
    expect(routes.values.where((route) => route['name'] == '长春综合').length, 2);
    print('HTV_PROVINCES groups=${groups.length} routes=${routes.length} '
        'verified=${published.length} Shandong=${shandongNames.join(",")}');
  });
}
