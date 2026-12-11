import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import '../lib/common/utils/iptv_parser.dart';

void main() {
  test('HTV parses direct provincial and city TV group data including Changchun', () async {
    final client = HttpClient();
    final request = await client.getUrl(Uri.parse('https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-Capital-Direct.m3u'));
    final response = await request.close();
    expect(response.statusCode, 200);
    final playlist = await response.transform(utf8.decoder).join();
    client.close();
    final expected = playlist.split('\n').where((s) => s.startsWith('http://') || s.startsWith('https://')).toList();
    final groups = await parseIptvSource(playlist);
    final tracks = groups.expand((g) => g.list).toList();
    expect(groups.length, 22);
    expect(tracks.map((item) => item.url).toList(), expected);
    expect(tracks.length, 39);
    expect(tracks.map((item) => item.name).toSet().length, 32);
    expect(groups.singleWhere((group) => group.name == '吉林 · 长春').list
        .where((item) => item.name == '长春综合').length, 2);
    print('HTV_DIRECT groups=${groups.length} channels=${tracks.map((item) => item.name).toSet().length} lines=${tracks.length}');
  });
}
