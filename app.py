from __future__ import annotations

import json
import http.client
import re
import ssl
import traceback
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


DEFAULT_REFERRAL_KEY = "codex_referral_persistent_invite"
DEFAULT_BASE_URL = "https://chatgpt.com"
DEFAULT_LANGUAGE = "zh-CN"
DEFAULT_ORIGINATOR = "Codex Desktop"
DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
DEFAULT_MAX_EMAILS = 10
UPSTREAM_BODY_LIMIT = 2 * 1024 * 1024
CPA_AUTH_FILES_PATH = "/v0/management/auth-files"
CPA_AUTH_FILE_DOWNLOAD_PATH = "/v0/management/auth-files/download"
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"


@dataclass
class InviteConfig:
    access_token: str
    emails: list[str]
    referral_key: str = DEFAULT_REFERRAL_KEY
    account_id: str = ""
    base_url: str = DEFAULT_BASE_URL
    language: str = DEFAULT_LANGUAGE
    originator: str = DEFAULT_ORIGINATOR
    user_agent: str = DEFAULT_USER_AGENT
    cookie: str = ""
    proxy_url: str = ""
    max_emails: int = DEFAULT_MAX_EMAILS


@dataclass
class CodexCredential:
    access_token: str
    account_id: str = ""
    email: str = ""
    proxy_url: str = ""


class HTTPErrorResponse(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def split_email_list(raw: str) -> list[str]:
    return [item for item in re.split(r"[,;\s]+", raw or "") if item]


def collect_emails(payload: dict[str, Any], max_emails: int = DEFAULT_MAX_EMAILS) -> list[str]:
    seen: set[str] = set()
    emails: list[str] = []

    def add(raw: str) -> None:
        for email in split_email_list(raw):
            email = email.strip()
            key = email.lower()
            if not email or key in seen:
                continue
            seen.add(key)
            emails.append(email)

    for item in payload.get("emails") or []:
        add(str(item))
    add(str(payload.get("emails_text") or ""))

    if not emails:
        raise HTTPErrorResponse(400, "at least one email is required")
    if len(emails) > max_emails:
        raise HTTPErrorResponse(400, f"too many emails: got {len(emails)}, max {max_emails}")
    for email in emails:
        if not EMAIL_PATTERN.match(email):
            raise HTTPErrorResponse(400, f'invalid email address "{email}"')
    return emails


def invite_endpoint(base_url: str) -> str:
    base_url = (base_url or DEFAULT_BASE_URL).strip()
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPErrorResponse(400, "base_url must be an http or https URL")
    path = parsed.path.rstrip("/") + "/backend-api/wham/referrals/invite"
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def normalize_origin(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise HTTPErrorResponse(400, "CPA address is required")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPErrorResponse(400, "CPA address must be an http or https URL")
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, "", "", "", "")).rstrip("/")


def cpa_authorization_header(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise HTTPErrorResponse(400, "CPA management key is required")
    if raw.lower().startswith("bearer "):
        return raw
    return "Bearer " + raw


def read_limited(response: Any, limit: int = UPSTREAM_BODY_LIMIT) -> bytes:
    raw = response.read(limit + 1)
    if len(raw) > limit:
        raise HTTPErrorResponse(502, "upstream response is too large")
    return raw


def decode_json_body(raw: bytes, label: str) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPErrorResponse(502, f"failed to decode {label} response") from exc
    if not isinstance(data, dict):
        raise HTTPErrorResponse(502, f"{label} response must be a JSON object")
    return data


def cpa_request_json(origin: str, management_key: str, path: str) -> dict[str, Any]:
    url = normalize_origin(origin) + path
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "Authorization": cpa_authorization_header(management_key)},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return decode_json_body(read_limited(response), "CPA")
    except urllib.error.HTTPError as exc:
        raise HTTPErrorResponse(502, f"CPA request failed: status {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise HTTPErrorResponse(502, f"CPA request failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise HTTPErrorResponse(504, "CPA request timed out") from exc
    except (ConnectionError, OSError, ssl.SSLError) as exc:
        raise HTTPErrorResponse(502, f"CPA request failed: {exc}") from exc


def first_string(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def nested_value(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def first_nested_string(data: dict[str, Any], *paths: tuple[str, ...]) -> str:
    for path in paths:
        value = nested_value(data, path)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def proxy_from_mapping(data: dict[str, Any]) -> str:
    direct = first_nested_string(
        data,
        ("proxy_url",),
        ("proxy",),
        ("proxyUrl",),
        ("http_proxy",),
        ("https_proxy",),
        ("token_data", "proxy_url"),
        ("token_data", "proxy"),
        ("metadata", "proxy_url"),
        ("metadata", "proxy"),
    )
    if direct:
        return direct

    for path in [("proxy",), ("proxy_config",), ("metadata", "proxy"), ("token_data", "proxy")]:
        value = nested_value(data, path)
        if not isinstance(value, dict):
            continue
        server = first_string(value, "server", "url", "host")
        if not server:
            continue
        username = first_string(value, "username", "user")
        password = first_string(value, "password", "pass")
        if "://" not in server:
            scheme = first_string(value, "scheme", "type") or "http"
            server = f"{scheme}://{server}"
        parsed = urllib.parse.urlparse(server)
        if username and password and not parsed.username:
            quoted_user = urllib.parse.quote(username, safe="")
            quoted_password = urllib.parse.quote(password, safe="")
            return urllib.parse.urlunparse(
                (parsed.scheme, f"{quoted_user}:{quoted_password}@{parsed.netloc}", parsed.path, "", "", "")
            )
        return server
    return ""


def account_from_auth_file(file: dict[str, Any]) -> dict[str, Any] | None:
    provider = first_string(file, "provider", "type")
    if provider and provider.lower() != "codex":
        return None
    if bool_value(file.get("disabled")) or bool_value(file.get("unavailable")):
        return None
    name = first_string(file, "name")
    if not name or not name.lower().endswith(".json"):
        return None
    return {
        "auth_index": first_string(file, "auth_index", "auth-index"),
        "name": name,
        "label": first_string(file, "label"),
        "email": first_string(file, "email"),
        "account": first_string(file, "account"),
        "chatgpt_account_id": first_nested_string(file, ("id_token", "chatgpt_account_id")),
        "status": first_string(file, "status"),
        "source": first_string(file, "source"),
        "proxy_url": proxy_from_mapping(file),
    }


def fetch_cpa_accounts(origin: str, management_key: str) -> list[dict[str, Any]]:
    payload = cpa_request_json(origin, management_key, CPA_AUTH_FILES_PATH)
    files = payload.get("files")
    if not isinstance(files, list):
        raise HTTPErrorResponse(502, "CPA auth-files response does not contain files")
    accounts = [account for item in files if isinstance(item, dict) for account in [account_from_auth_file(item)] if account]
    accounts.sort(key=lambda item: ((item.get("email") or "") + (item.get("name") or "")).lower())
    return accounts


def parse_codex_credential(data: dict[str, Any]) -> CodexCredential:
    return CodexCredential(
        access_token=first_nested_string(data, ("access_token",), ("token_data", "access_token")),
        account_id=first_nested_string(
            data,
            ("account_id",),
            ("chatgpt_account_id",),
            ("token_data", "account_id"),
            ("token_data", "chatgpt_account_id"),
        ),
        email=first_nested_string(data, ("email",), ("token_data", "email")),
        proxy_url=proxy_from_mapping(data),
    )


def selected_account_name(payload: dict[str, Any], accounts: list[dict[str, Any]]) -> str:
    auth_name = str(payload.get("auth_name") or "").strip()
    auth_index = str(payload.get("auth_index") or "").strip()
    if auth_name:
        return auth_name
    if auth_index:
        for account in accounts:
            if str(account.get("auth_index") or "").lower() == auth_index.lower():
                return str(account.get("name") or "")
    raise HTTPErrorResponse(400, "Codex account is required")


def fetch_cpa_credential(origin: str, management_key: str, account_name: str) -> CodexCredential:
    if not account_name:
        raise HTTPErrorResponse(400, "Codex account is required")
    path = CPA_AUTH_FILE_DOWNLOAD_PATH + "?name=" + urllib.parse.quote(account_name)
    payload = cpa_request_json(origin, management_key, path)
    credential = parse_codex_credential(payload)
    if not credential.access_token:
        raise HTTPErrorResponse(400, "selected Codex credential does not contain access_token")
    return credential


def cpa_connection_from_payload(payload: dict[str, Any]) -> tuple[str, str]:
    return (
        str(payload.get("cpa_origin") or payload.get("management_origin") or "").strip(),
        str(payload.get("management_key") or payload.get("cpa_management_key") or "").strip(),
    )


def credential_from_cpa_payload(payload: dict[str, Any]) -> tuple[CodexCredential, dict[str, Any]]:
    origin, management_key = cpa_connection_from_payload(payload)
    accounts = fetch_cpa_accounts(origin, management_key)
    name = selected_account_name(payload, accounts)
    account = next((item for item in accounts if item.get("name") == name), {})
    credential = fetch_cpa_credential(origin, management_key, name)
    if not credential.account_id:
        credential.account_id = str(account.get("chatgpt_account_id") or "")
    if not credential.proxy_url:
        credential.proxy_url = str(account.get("proxy_url") or "")
    return credential, account


def parse_max_emails(value: Any) -> int:
    try:
        max_emails = int(value)
    except (TypeError, ValueError):
        max_emails = DEFAULT_MAX_EMAILS
    if max_emails <= 0:
        return DEFAULT_MAX_EMAILS
    return min(max_emails, 100)


def parse_invite_config(payload: dict[str, Any]) -> InviteConfig:
    max_emails = parse_max_emails(payload.get("max_emails") or payload.get("max_emails_per_request"))
    access_token = str(payload.get("access_token") or "").strip()
    account_id = str(payload.get("account_id") or payload.get("chatgpt_account_id") or "").strip()
    proxy_url = str(payload.get("proxy_url") or "").strip()
    if not access_token:
        origin, management_key = cpa_connection_from_payload(payload)
        if not origin and not management_key:
            raise HTTPErrorResponse(400, "access_token or CPA connection is required")
        credential, _account = credential_from_cpa_payload(payload)
        access_token = credential.access_token
        if not account_id:
            account_id = credential.account_id
        if not proxy_url:
            proxy_url = credential.proxy_url

    return InviteConfig(
        access_token=access_token,
        account_id=account_id,
        emails=collect_emails(payload, max_emails),
        referral_key=str(payload.get("referral_key") or DEFAULT_REFERRAL_KEY).strip() or DEFAULT_REFERRAL_KEY,
        base_url=str(payload.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        language=str(payload.get("language") or DEFAULT_LANGUAGE).strip() or DEFAULT_LANGUAGE,
        originator=str(payload.get("originator") or DEFAULT_ORIGINATOR).strip() or DEFAULT_ORIGINATOR,
        user_agent=str(payload.get("user_agent") or DEFAULT_USER_AGENT).strip() or DEFAULT_USER_AGENT,
        cookie=str(payload.get("cookie") or "").strip(),
        proxy_url=proxy_url,
        max_emails=max_emails,
    )


def build_opener(proxy_url: str) -> urllib.request.OpenerDirector:
    proxy_url = (proxy_url or "").strip()
    handlers: list[urllib.request.BaseHandler] = [
        urllib.request.HTTPSHandler(context=ssl.create_default_context())
    ]
    if proxy_url:
        parsed = urllib.parse.urlparse(proxy_url)
        if parsed.scheme not in {"http", "https", "socks5"} or not parsed.netloc:
            raise HTTPErrorResponse(400, "proxy_url must be http, https, or socks5")
        if parsed.scheme == "socks5":
            raise HTTPErrorResponse(400, "socks5 proxy requires installing a socks-capable HTTP client")
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    return urllib.request.build_opener(*handlers)


def extract_invite_links(raw: bytes) -> list[dict[str, Any]]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return []
    invites = data.get("invites")
    if not isinstance(invites, list):
        return []
    return [invite for invite in invites if isinstance(invite, dict)]


def send_invite(config: InviteConfig) -> dict[str, Any]:
    body = json.dumps(
        {"referral_key": config.referral_key, "emails": config.emails},
        separators=(",", ":"),
    ).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {config.access_token}",
        "Content-Type": "application/json",
        "Oai-Language": config.language,
        "Originator": config.originator,
    }
    headers["User-Agent"] = config.user_agent
    if config.account_id:
        headers["Chatgpt-Account-Id"] = config.account_id
    if config.cookie:
        headers["Cookie"] = config.cookie

    request = urllib.request.Request(invite_endpoint(config.base_url), data=body, headers=headers, method="POST")
    opener = build_opener(config.proxy_url)

    try:
        with opener.open(request, timeout=45) as response:
            raw = response.read(UPSTREAM_BODY_LIMIT + 1)
            status = response.status
            request_id = response.headers.get("x-oai-request-id", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read(UPSTREAM_BODY_LIMIT + 1)
        status = exc.code
        request_id = exc.headers.get("x-oai-request-id", "")
    except urllib.error.URLError as exc:
        raise HTTPErrorResponse(502, f"invite request failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise HTTPErrorResponse(504, "invite request timed out") from exc
    except http.client.RemoteDisconnected as exc:
        raise HTTPErrorResponse(
            502,
            "invite request failed: remote server closed the connection without response",
        ) from exc
    except (ConnectionError, OSError, ssl.SSLError) as exc:
        raise HTTPErrorResponse(502, f"invite request failed: {exc}") from exc

    if len(raw) > UPSTREAM_BODY_LIMIT:
        raise HTTPErrorResponse(502, "upstream response is too large")

    upstream: Any
    upstream_raw = raw.decode("utf-8", errors="replace")
    try:
        upstream = json.loads(upstream_raw) if upstream_raw else None
    except json.JSONDecodeError:
        upstream = None

    return {
        "ok": 200 <= status < 300,
        "status_code": status,
        "request_id": request_id,
        "emails": config.emails,
        "referral_key": config.referral_key,
        "invites": extract_invite_links(raw),
        "upstream": upstream,
        "upstream_raw": upstream_raw if upstream is None else "",
    }


class InviteHandler(BaseHTTPRequestHandler):
    server_version = "CodexInvitePython/1.0"

    def do_GET(self) -> None:
        if self.path in {"/", "/index.html"}:
            self.send_static_file("index.html", "text/html; charset=utf-8")
            return
        if self.path == "/styles.css":
            self.send_static_file("styles.css", "text/css; charset=utf-8")
            return
        if self.path == "/app.js":
            self.send_static_file("app.js", "text/javascript; charset=utf-8")
            return
        self.write_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path not in {"/api/invite", "/api/cpa/accounts", "/api/cpa/credential"}:
            self.write_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length > 256 * 1024:
                raise HTTPErrorResponse(413, "request body is too large")
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise HTTPErrorResponse(400, "request body must be a JSON object")
            if self.path == "/api/cpa/accounts":
                origin, management_key = cpa_connection_from_payload(payload)
                result = {"accounts": fetch_cpa_accounts(origin, management_key)}
            elif self.path == "/api/cpa/credential":
                origin, management_key = cpa_connection_from_payload(payload)
                accounts = fetch_cpa_accounts(origin, management_key)
                name = selected_account_name(payload, accounts)
                account = next((item for item in accounts if item.get("name") == name), {})
                credential = fetch_cpa_credential(origin, management_key, name)
                result = {
                    "account": account,
                    "email": credential.email or account.get("email") or "",
                    "account_id": credential.account_id or account.get("chatgpt_account_id") or "",
                    "proxy_url": credential.proxy_url or account.get("proxy_url") or "",
                }
            else:
                result = send_invite(parse_invite_config(payload))
            self.write_json(200, result)
        except json.JSONDecodeError:
            self.write_json(400, {"error": "invalid JSON request body"})
        except HTTPErrorResponse as exc:
            self.write_json(exc.status, {"error": exc.message})
        except Exception as exc:
            traceback.print_exc()
            self.write_json(500, {"error": f"unexpected server error: {exc}", "traceback": traceback.format_exc()})

    def log_message(self, fmt: str, *args: Any) -> None:
        print("%s - %s" % (self.address_string(), fmt % args))

    def send_static_file(self, filename: str, content_type: str) -> None:
        path = STATIC_DIR / filename
        if not path.is_file():
            self.write_json(404, {"error": "not found"})
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run(host: str = "127.0.0.1", port: int = 8765) -> None:
    server = ThreadingHTTPServer((host, port), InviteHandler)
    print(f"Codex Invite is running at http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    run()
