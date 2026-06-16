import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from app import (
    HTTPErrorResponse,
    InviteHandler,
    collect_emails,
    fetch_cpa_accounts,
    invite_endpoint,
    parse_invite_config,
    send_invite,
)


class AppTests(unittest.TestCase):
    def test_collect_emails_splits_dedupes_and_validates(self):
        emails = collect_emails(
            {
                "emails": ["User@example.com,second@example.com"],
                "emails_text": "user@example.com\nthird@example.com",
            },
            10,
        )
        self.assertEqual(emails, ["User@example.com", "second@example.com", "third@example.com"])

    def test_collect_emails_rejects_invalid_and_too_many(self):
        with self.assertRaises(HTTPErrorResponse):
            collect_emails({"emails_text": "not-an-email"}, 10)
        with self.assertRaises(HTTPErrorResponse):
            collect_emails({"emails_text": "a@example.com b@example.com"}, 1)

    def test_invite_endpoint(self):
        self.assertEqual(
            invite_endpoint("https://chatgpt.com/"),
            "https://chatgpt.com/backend-api/wham/referrals/invite",
        )

    def test_parse_invite_config_requires_access_token(self):
        with self.assertRaises(HTTPErrorResponse):
            parse_invite_config({"emails_text": "user@example.com"})

    def test_fetch_cpa_accounts_and_parse_proxy(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen["authorization"] = self.headers.get("Authorization")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "files": [
                                {
                                    "provider": "codex",
                                    "name": "codex-a.json",
                                    "auth_index": "0",
                                    "email": "a@example.com",
                                    "id_token": {"chatgpt_account_id": "account-a"},
                                    "proxy": "http://user:pass@127.0.0.1:7890",
                                },
                                {"provider": "openai", "name": "ignored.json"},
                            ]
                        }
                    ).encode("utf-8")
                )

            def log_message(self, *_):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            accounts = fetch_cpa_accounts(f"http://127.0.0.1:{server.server_port}", "management-1")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(len(accounts), 1)
        self.assertEqual(seen["authorization"], "Bearer management-1")
        self.assertEqual(accounts[0]["name"], "codex-a.json")
        self.assertEqual(accounts[0]["proxy_url"], "http://user:pass@127.0.0.1:7890")

    def test_parse_invite_config_can_load_credential_from_cpa(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if self.path == "/v0/management/auth-files":
                    self.wfile.write(
                        json.dumps(
                            {
                                "files": [
                                    {
                                        "provider": "codex",
                                        "name": "codex-a.json",
                                        "auth_index": "0",
                                        "email": "a@example.com",
                                    }
                                ]
                            }
                        ).encode("utf-8")
                    )
                    return
                if self.path == "/v0/management/auth-files/download?name=codex-a.json":
                    self.wfile.write(
                        json.dumps(
                            {
                                "token_data": {
                                    "access_token": "access-from-cpa",
                                    "account_id": "account-from-cpa",
                                    "proxy_url": "http://proxy.example:8080",
                                }
                            }
                        ).encode("utf-8")
                    )
                    return
                self.wfile.write(b"{}")

            def log_message(self, *_):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = parse_invite_config(
                {
                    "cpa_origin": f"http://127.0.0.1:{server.server_port}",
                    "management_key": "management-1",
                    "auth_name": "codex-a.json",
                    "emails_text": "user@example.com",
                }
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(config.access_token, "access-from-cpa")
        self.assertEqual(config.account_id, "account-from-cpa")
        self.assertEqual(config.proxy_url, "http://proxy.example:8080")

    def test_send_invite_posts_expected_request(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                seen["path"] = self.path
                seen["authorization"] = self.headers.get("Authorization")
                seen["account_id"] = self.headers.get("Chatgpt-Account-Id")
                seen["user_agent"] = self.headers.get("User-Agent")
                seen["body"] = raw.decode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("x-oai-request-id", "req-test-1")
                self.end_headers()
                self.wfile.write(
                    b'{"invites":[{"email":"user@example.com","invite_url":"https://chatgpt.com/invite/abc"}]}'
                )

            def log_message(self, *_):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = parse_invite_config(
                {
                    "access_token": "access-1",
                    "account_id": "account-1",
                    "emails_text": "user@example.com",
                    "referral_key": "ref-key",
                    "base_url": f"http://127.0.0.1:{server.server_port}",
                }
            )
            result = send_invite(config)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertTrue(result["ok"])
        self.assertEqual(result["request_id"], "req-test-1")
        self.assertEqual(seen["path"], "/backend-api/wham/referrals/invite")
        self.assertEqual(seen["authorization"], "Bearer access-1")
        self.assertEqual(seen["account_id"], "account-1")
        self.assertEqual(
            seen["user_agent"],
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
        )
        self.assertEqual(json.loads(seen["body"]), {"referral_key": "ref-key", "emails": ["user@example.com"]})

    def test_remote_disconnect_returns_http_error_response(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.close_connection = True

            def log_message(self, *_):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = parse_invite_config(
                {
                    "access_token": "access-1",
                    "emails_text": "user@example.com",
                    "base_url": f"http://127.0.0.1:{server.server_port}",
                }
            )
            with self.assertRaises(HTTPErrorResponse) as raised:
                send_invite(config)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(raised.exception.status, 502)
        self.assertIn("closed the connection", raised.exception.message)

    def test_web_ui_serves_assets_and_validates_invite_payload(self):
        server = HTTPServer(("127.0.0.1", 0), InviteHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        try:
            import urllib.error
            import urllib.request

            for path in ["/", "/styles.css", "/app.js"]:
                with urllib.request.urlopen(base_url + path, timeout=5) as response:
                    self.assertEqual(response.status, 200)

            request = urllib.request.Request(
                base_url + "/api/invite",
                data=b'{"emails_text":"user@example.com"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(raised.exception.code, 400)
            self.assertIn("access_token or CPA connection is required", raised.exception.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
