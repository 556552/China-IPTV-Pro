import 'dart:io';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import '../lib/common/utils/iptv_parser.dart';

void main() {
  test('HTV parses the original URL and preserves its published media addresses', () async {
    final address = Uri.parse('https://raw.githubusercontent.com/556552/China-IPTV-Pro/main/dist/China-300s-TV.m3u');
    final client = HttpClient();
    final response = await (await client.getUrl(address)).close();
    expect(response.statusCode, 200);
    final bytes = await response.fold<List<int>>([], (acc, data) => acc..addAll(data));
    client.close();
    final source = utf8.decode(bytes);
    final groups = await parseIptvSource(source);
    final parsed = [for (final g in groups) ...g.list];
    final expected = source.split('\n').where((l)=>l.startsWith('https://')).toList();
    expect(parsed.map((c)=>c.url).toList(), expected);
    expect(parsed.every((c)=>c.name == c.name.trim() && c.url == c.url.trim()), isTrue);
    expect(groups.map((g)=>g.name).toList(), ['精选100台', '其他已验证']);
    final featured = groups.first.list.map((c) => c.name).toSet();
    expect(featured.length, 100);
    expect(groups.last.list.any((c) => featured.contains(c.name)), isFalse);
    final old = await parseIptvSource(source.replaceAll('\n','\r\n'));
    expect(old.first.list.first.url.endsWith('\r'), isTrue);
    print('HTV_RESULT featured=${featured.length} lines=${parsed.length} channel_names=${parsed.map((x)=>x.name).toSet().length} groups=${groups.map((x)=>x.name).join(",")} old_carriage_return_reproduced=true');
  });
}
