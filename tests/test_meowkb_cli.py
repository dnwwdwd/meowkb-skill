#!/usr/bin/env python3
"""MeowKB CLI 单元测试（仅标准库 unittest，零第三方依赖）。

覆盖：
- URL 归一化（根地址 / /mcp / /api/v1 / 非法 URL 拒绝）
- 环境变量与 ~/.meowkb/config.json 的优先级
- Token 脱敏
- connect 写入配置文件及 0600 权限
- MCP JSON 与 SSE 响应解析
- 本地 mock HTTPServer 全链路：status / m-search / kb-search
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import meowkb  # noqa: E402

BASE = "https://meowkb.demo-box.heiyu.space"

ENV_KEYS = (
    "MEOWKB_MCP_URL",
    "MEOWKB_URL",
    "MEOWKB_TOKEN",
    "MEOWKB_COLLECTION_ID",
    "MEOWKB_CONFIG",
)


class _MockHandler(BaseHTTPRequestHandler):
    """最小 MeowKB mock：/api/health + Streamable HTTP /mcp。"""

    server_version = "MockMeowKB/1.0"

    def log_message(self, *args, **kwargs) -> None:  # 静默
        pass

    @property
    def sse_mode(self) -> bool:
        return bool(getattr(self.server, "sse_mode", False))

    def _write(self, status: int, body: bytes, content_type: str, session: str = "") -> None:
        self.send_response(status)
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _rpc(self, request_id, result=None, error=None, session: str = "") -> None:
        payload: dict = {"jsonrpc": "2.0", "id": request_id}
        if error is not None:
            payload["error"] = error
        else:
            payload["result"] = result
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.sse_mode:
            body = b"event: message\ndata: " + raw + b"\n\n"
            self._write(200, body, "text/event-stream", session=session)
        else:
            self._write(200, raw, "application/json", session=session)

    def do_GET(self) -> None:
        if self.path == "/api/health":
            self._write(200, json.dumps({"status": "ok"}).encode("utf-8"), "application/json")
        else:
            self._write(404, b'{"detail":"Not Found"}', "application/json")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        request_id = payload.get("id")
        method = payload.get("method")
        if method == "initialize":
            self._rpc(
                request_id,
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "meowkb-knowledge-base", "version": "1.0.0"},
                },
                session="mcp-session-0001",
            )
            return
        if method == "tools/list":
            self._rpc(
                request_id,
                {"tools": [{"name": "kb_search"}, {"name": "mem_search"}]},
            )
            return
        if method == "tools/call":
            params = payload.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if name == "boom":
                self._rpc(
                    request_id,
                    {"content": [{"type": "text", "text": "爆炸了"}], "isError": True},
                )
                return
            if name == "mem_search":
                self._rpc(
                    request_id,
                    {
                        "content": [{"type": "text", "text": "{}"}],
                        "structuredContent": {
                            "hits": [
                                {
                                    "memoryId": "mem-1",
                                    "title": arguments.get("query", ""),
                                    "score": 3.14,
                                }
                            ]
                        },
                    },
                )
                return
            if name == "kb_search":
                self._rpc(
                    request_id,
                    {
                        "content": [{"type": "text", "text": "{}"}],
                        "structuredContent": {
                            "hits": [{"docId": "doc-1", "snippet": "SAG2 命中"}],
                            "mode": arguments.get("mode", "quick"),
                        },
                    },
                )
                return
            self._rpc(request_id, error={"code": -32602, "message": "未知工具"})
            return
        self._rpc(request_id, error={"code": -32601, "message": "Method not found"})


class _TestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "meowkb" / "config.json"
        # 清空 MEOWKB_* 环境变量，避免宿主机配置串扰
        self._old_env = {
            key: os.environ.pop(key) for key in ENV_KEYS if key in os.environ
        }
        os.environ["MEOWKB_CONFIG"] = str(self.config_path)
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        for key, value in self._old_env.items():
            os.environ[key] = value
        for key in ENV_KEYS:
            os.environ.pop(key, None)

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = meowkb.main(argv)
        return code, out.getvalue(), err.getvalue()


class NormalizeUrlTests(unittest.TestCase):
    def test_root_url(self) -> None:
        base = meowkb.normalize_base_url(BASE)
        self.assertEqual(base, BASE)
        config = meowkb.ConnectionConfig(base_url=base)
        self.assertEqual(config.mcp_url, f"{BASE}/mcp")
        self.assertEqual(config.api_url, f"{BASE}/api/v1")
        self.assertEqual(config.health_url, f"{BASE}/api/health")

    def test_mcp_suffix_stripped(self) -> None:
        self.assertEqual(meowkb.normalize_base_url(f"{BASE}/mcp"), BASE)

    def test_api_prefix_stripped(self) -> None:
        self.assertEqual(meowkb.normalize_base_url(f"{BASE}/api/v1"), BASE)

    def test_trailing_slash(self) -> None:
        self.assertEqual(meowkb.normalize_base_url(f"{BASE}/"), BASE)

    def test_scheme_defaults_to_https(self) -> None:
        self.assertEqual(
            meowkb.normalize_base_url("meowkb.box.heiyu.space"),
            "https://meowkb.box.heiyu.space",
        )

    def test_reject_empty(self) -> None:
        with self.assertRaises(meowkb.ConfigError):
            meowkb.normalize_base_url("   ")

    def test_reject_non_http(self) -> None:
        for value in ("ftp://example.com", "file:///tmp/x"):
            with self.assertRaises(meowkb.ConfigError):
                meowkb.normalize_base_url(value)

    def test_reject_embedded_credentials(self) -> None:
        with self.assertRaises(meowkb.ConfigError):
            meowkb.normalize_base_url("https://user:" + "pw" + "-123456" + "@example.com")

    def test_reject_query_and_fragment(self) -> None:
        with self.assertRaises(meowkb.ConfigError):
            meowkb.normalize_base_url(f"{BASE}/mcp?x=1")
        with self.assertRaises(meowkb.ConfigError):
            meowkb.normalize_base_url(f"{BASE}#frag")


class MaskTokenTests(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual(meowkb.mask_token(""), "")

    def test_short(self) -> None:
        self.assertEqual(meowkb.mask_token("lkb_123"), "***")

    def test_long_masked(self) -> None:
        masked = meowkb.mask_token("lkb_abcdefghijklmn")
        self.assertTrue(masked.startswith("lkb_ab"))
        self.assertTrue(masked.endswith("lmn"))
        self.assertNotIn("cdefghijk", masked)


class ConfigResolutionTests(_TestBase):
    def test_env_wins_over_file(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps({"url": "https://from-file.example.com", "token": "file-token"}),
            encoding="utf-8",
        )
        config = meowkb.resolve_config(
            {"MEOWKB_URL": "https://from-env.example.com", "MEOWKB_TOKEN": "env-token"}
        )
        self.assertEqual(config.source, "env")
        self.assertEqual(config.base_url, "https://from-env.example.com")
        self.assertEqual(config.token, "env-token")

    def test_mcp_url_env_key_supported(self) -> None:
        config = meowkb.resolve_config({"MEOWKB_MCP_URL": "https://mcp.example.com/mcp"})
        self.assertEqual(config.source, "env")
        self.assertEqual(config.base_url, "https://mcp.example.com")

    def test_falls_back_to_config_file(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(
                {
                    "url": "https://from-file.example.com/api/v1",
                    "token": "file-token",
                    "defaultCollectionId": "col-42",
                }
            ),
            encoding="utf-8",
        )
        config = meowkb.resolve_config({})
        self.assertEqual(config.source, "config-file")
        self.assertEqual(config.base_url, "https://from-file.example.com")
        self.assertEqual(config.token, "file-token")
        self.assertEqual(config.collection_id, "col-42")

    def test_no_config(self) -> None:
        config = meowkb.resolve_config({})
        self.assertEqual(config.source, "none")
        self.assertEqual(config.base_url, "")

    def test_env_token_layers_over_file_url(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps({"url": "https://from-file.example.com"}), encoding="utf-8"
        )
        config = meowkb.resolve_config({"MEOWKB_TOKEN": "env-token"})
        self.assertEqual(config.base_url, "https://from-file.example.com")
        self.assertEqual(config.token, "env-token")


class ParseRpcResponseTests(unittest.TestCase):
    def test_plain_json(self) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": 7, "result": {"ok": True}})
        response = meowkb.parse_rpc_response(body, 7)
        self.assertIsNotNone(response)
        self.assertEqual(response["result"], {"ok": True})

    def test_sse_stream(self) -> None:
        raw = json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"tools": [1, 2]}})
        body = f"event: message\ndata: {raw}\n\n"
        response = meowkb.parse_rpc_response(body, 3)
        self.assertIsNotNone(response)
        self.assertEqual(response["result"]["tools"], [1, 2])

    def test_sse_multiple_events_picks_matching_id(self) -> None:
        first = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"n": 1}})
        second = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"n": 2}})
        body = f"data: {first}\n\ndata: {second}\n\n"
        self.assertEqual(meowkb.parse_rpc_response(body, 2)["result"]["n"], 2)
        self.assertEqual(meowkb.parse_rpc_response(body, 1)["result"]["n"], 1)

    def test_invalid_body(self) -> None:
        self.assertIsNone(meowkb.parse_rpc_response("not json at all", 1))
        self.assertIsNone(meowkb.parse_rpc_response("", 1))


class ConnectTests(_TestBase):
    def test_connect_writes_config_with_0600(self) -> None:
        code, out, err = self.run_cli(
            [
                "connect",
                "--url",
                BASE,
                "--token",
                "lkb_secrettokenvalue99",
                "--collection",
                "col-1",
                "--no-check",
            ]
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(self.config_path.exists())
        mode = stat.S_IMODE(os.stat(self.config_path).st_mode)
        self.assertEqual(mode, 0o600)
        payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["url"], BASE)
        self.assertEqual(payload["token"], "lkb_secrettokenvalue99")
        self.assertEqual(payload["defaultCollectionId"], "col-1")
        # Token 绝不能出现在标准输出 / 错误输出
        self.assertNotIn("lkb_secrettokenvalue99", out)
        self.assertNotIn("lkb_secrettokenvalue99", err)
        self.assertIn(meowkb.mask_token("lkb_secrettokenvalue99"), out)

    def test_connect_rejects_bad_url(self) -> None:
        code, _, err = self.run_cli(["connect", "--url", "ftp://bad"])
        self.assertEqual(code, 1)
        self.assertIn("错误", err)

    def test_connect_requires_url(self) -> None:
        code, _, err = self.run_cli(["connect"])
        self.assertEqual(code, 1)
        self.assertIn("错误", err)


class MockServerTests(_TestBase):
    """本地 mock HTTPServer 全链路验证：status / m-search / kb-search。"""

    def setUp(self) -> None:
        super().setUp()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        self._httpd.sse_mode = False
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self.addCleanup(self._httpd.shutdown)
        self.addCleanup(self._httpd.server_close)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_port}"
        os.environ["MEOWKB_URL"] = self.base_url
        os.environ["MEOWKB_TOKEN"] = "lkb_mocktoken12345678"

    def _enable_sse(self) -> None:
        self._httpd.sse_mode = True

    def test_status_json_mode(self) -> None:
        code, out, err = self.run_cli(["--json", "status"])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual(report["source"], "env")
        self.assertEqual(report["health"]["status"], 200)
        self.assertEqual(report["mcp"]["server"], "meowkb-knowledge-base 1.0.0")
        self.assertEqual(report["mcp"]["toolCount"], 2)
        # Token 脱敏且不泄露明文
        self.assertNotIn("lkb_mocktoken12345678", out)
        self.assertIn(meowkb.mask_token("lkb_mocktoken12345678"), out)

    def test_status_sse_mode(self) -> None:
        self._enable_sse()
        code, out, err = self.run_cli(["--json", "status"])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual(report["mcp"]["toolCount"], 2)

    def test_m_search_json(self) -> None:
        code, out, err = self.run_cli(
            ["m-search", "--json", "部署偏好", "--mode", "quick", "--limit", "5"]
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["hits"][0]["memoryId"], "mem-1")
        self.assertEqual(payload["hits"][0]["title"], "部署偏好")

    def test_m_search_tool_error_raises_tool_error(self) -> None:
        config = meowkb.ConnectionConfig(base_url=self.base_url, token="t", source="env")
        client = meowkb.MCPClient(config)
        client.initialize()
        self.assertEqual(client.session_id, "mcp-session-0001")
        with self.assertRaises(meowkb.ToolError):
            client.call_tool("boom", {})

    def test_kb_search_quick(self) -> None:
        code, out, err = self.run_cli(["kb-search", "--json", "SAG2"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["mode"], "quick")
        self.assertEqual(payload["hits"][0]["docId"], "doc-1")

    def test_kb_search_sag2(self) -> None:
        code, out, err = self.run_cli(["kb-search", "--json", "多跳", "--mode", "sag2"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["mode"], "sag2")

    def test_connect_then_status_full_chain(self) -> None:
        code, out, err = self.run_cli(
            [
                "connect",
                "--url",
                self.base_url,
                "--token",
                "lkb_chain999999",
                "--collection",
                "col-9",
            ]
        )
        self.assertEqual(code, 0, err)
        # connect 内部已探活；配置文件落盘
        payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["defaultCollectionId"], "col-9")
        # 环境变量清空后，从配置文件解析也能走通
        os.environ.pop("MEOWKB_URL")
        os.environ.pop("MEOWKB_TOKEN")
        code, out, err = self.run_cli(["--json", "status"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["source"], "config-file")


class McpConfigTests(_TestBase):
    def test_mcp_config_masks_token(self) -> None:
        code, out, err = self.run_cli(
            ["mcp-config", "--url", "https://meowkb.other-box.heiyu.space"]
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        server = payload["mcpServers"]["meowkb-knowledge-base"]
        self.assertEqual(server["type"], "streamable-http")
        self.assertEqual(server["url"], "https://meowkb.other-box.heiyu.space/mcp")
        self.assertEqual(server["headers"]["Authorization"], "Bearer <YOUR_MEOWKB_TOKEN>")

    def test_mcp_config_without_connection(self) -> None:
        code, _, err = self.run_cli(["mcp-config"])
        self.assertEqual(code, 1)
        self.assertIn("错误", err)


class CollectionFallbackTests(unittest.TestCase):
    def test_require_collection_raises_without_any_source(self) -> None:
        args = type("Args", (), {"collection": None})()
        with self.assertRaises(meowkb.MeowKBError):
            meowkb.require_collection(args, meowkb.ConnectionConfig(base_url=BASE))

    def test_require_collection_from_config(self) -> None:
        args = type("Args", (), {"collection": None})()
        value = meowkb.require_collection(
            args, meowkb.ConnectionConfig(base_url=BASE, collection_id="col-default")
        )
        self.assertEqual(value, "col-default")


if __name__ == "__main__":
    unittest.main()
