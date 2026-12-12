"""Exercise publication filtering without a remote network or a full media audit."""
import json
import pathlib
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import audit
import route_health


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(self.path)
        self.send_response(429 if self.path == "/limited" else 200)
        self.send_header("Content-Type", "text/html" if self.path == "/login" else "audio/x-mpegurl")
        self.end_headers()
        self.wfile.write(b"<html>Login</html>" if self.path == "/login" else b"#EXTM3U\n")

    def log_message(self, *args):
        pass


class ConnectionTests(unittest.TestCase):
    def test_failed_route_is_removed_and_its_backup_survives(self):
        info = ['#EXTINF:-1 tvg-name="Test",Test']
        passed = {"result": "passed", "long_test": {"result": "passed"}}
        refused = {"result": "passed", "long_test": {"result": "connection_refused"}}
        with HTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            base = f"http://127.0.0.1:{server.server_port}"
            server.requests = []
            worker = Thread(target=server.serve_forever)
            worker.start()
            rows = [(info, base + suffix) for suffix in ("/refused", "/ok", "/login", "/limited", "/deferred")]
            try:
                results = [refused] + [passed] * 4
                excluded = route_health.check_routes(root, rows, results)
            finally:
                server.shutdown()
                worker.join()
            self.assertEqual(server.requests, ["/ok", "/login", "/limited"])
            self.assertEqual(set(excluded.values()), {"connection_refused", "html_instead_of_media", "http_429", "deferred_after_429"})
            report = json.loads((root / "connection-check.json").read_text())
            self.assertEqual(report["checked_http_routes"], 3)
            filtered = audit.publication_results(rows, results, excluded)
            counts = audit.publish_audited_lists(root, rows, filtered)
            self.assertEqual(counts["China-All.m3u"]["lines"], 1)
            self.assertEqual(audit.records(root / "China-All.m3u")[0][1], base + "/ok")
            self.assertEqual(refused["result"], "passed")


if __name__ == "__main__":
    unittest.main()