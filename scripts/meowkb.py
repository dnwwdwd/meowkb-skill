#!/usr/bin/env python3
"""MeowKB CLI helper — 零第三方依赖的喵喵知识库（MeowKB）命令行客户端。

通过懒猫微服上的 MeowKB Remote MCP 端点（Streamable HTTP `/mcp`）完成
知识库检索、文档入库、个人记忆读写与对话线程归档等全部操作。

连接配置解析优先级（先到先得）：
1. 环境变量：`MEOWKB_MCP_URL` / `MEOWKB_URL`、`MEOWKB_TOKEN`、`MEOWKB_COLLECTION_ID`
2. 配置文件：`${MEOWKB_CONFIG:-~/.meowkb/config.json}`
   （字段 `url`、`token`、`defaultCollectionId`）

URL 归一化：接受微服根地址（`https://meowkb.<box>.heiyu.space`）、
`/api/v1` 前缀或完整 `/mcp` 端点，自动推导：
- `mcp_url`    = `<base>/mcp`
- `api_url`    = `<base>/api/v1`
- `health_url` = `<base>/api/health`

安全约定：任何输出（stdout / stderr）都绝不打印明文 Token，只使用 `mask_token()` 脱敏。
"""

from __future__ import annotations

import argparse
import json
import os
import stat as stat_module
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

PROGRAM = "meowkb"

ENV_URL_KEYS = ("MEOWKB_MCP_URL", "MEOWKB_URL")
ENV_TOKEN_KEY = "MEOWKB_TOKEN"
ENV_COLLECTION_KEY = "MEOWKB_COLLECTION_ID"
CONFIG_ENV_KEY = "MEOWKB_CONFIG"

DEFAULT_CONFIG_PATH = Path("~/.meowkb/config.json")

USER_AGENT = f"{PROGRAM}-cli/1.0"

# 与 mcp_server.py MEMORY_UNIT_TYPES 保持一致
MEMORY_UNIT_TYPES = (
    "fact",
    "decision",
    "preference",
    "plan",
    "procedure",
    "event",
    "insight",
)

RELATION_TYPES = ("relates_to", "supports", "contradicts", "depends_on", "evolves")


class MeowKBError(Exception):
    """面向用户的可读错误；exit code 1。"""


class ConfigError(MeowKBError):
    pass


class ToolError(MeowKBError):
    """MCP tools/call 返回 isError=true。"""


# ---------------------------------------------------------------------------
# URL 归一化与连接配置
# ---------------------------------------------------------------------------


def normalize_base_url(value: str) -> str:
    """校验并归一化用户输入的 MeowKB 服务地址，返回不含路径后缀的根地址。

    接受根地址、`/api/v1` 前缀或完整 `/mcp` 端点；拒绝非 http(s) 协议、
    内嵌凭据、查询串与 fragment。
    """
    raw = (value or "").strip()
    if not raw:
        raise ConfigError("MeowKB 服务地址为空")
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parts = urlsplit(raw)
    except ValueError as error:
        raise ConfigError(f"非法的 MeowKB 服务地址：{error}") from error
    if parts.scheme not in ("http", "https"):
        raise ConfigError("MeowKB 服务地址必须使用 http 或 https")
    if parts.username or parts.password:
        raise ConfigError("MeowKB 服务地址不得内嵌用户名或密码")
    if parts.query or parts.fragment:
        raise ConfigError("MeowKB 服务地址不得包含查询串或 fragment")
    host = parts.hostname or ""
    if not host:
        raise ConfigError("MeowKB 服务地址必须包含主机名")
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    path = parts.path.rstrip("/")
    for suffix in ("/mcp", "/api/v1"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
    return urlunsplit((parts.scheme, netloc, path, "", ""))


@dataclass(frozen=True)
class ConnectionConfig:
    base_url: str
    token: str = ""
    collection_id: str = ""
    source: str = "none"
    source_detail: str = ""

    @property
    def mcp_url(self) -> str:
        return f"{self.base_url}/mcp"

    @property
    def api_url(self) -> str:
        return f"{self.base_url}/api/v1"

    @property
    def health_url(self) -> str:
        return f"{self.base_url}/api/health"

    @property
    def is_explicit(self) -> bool:
        return self.source in ("env", "config-file")


def mask_token(value: str) -> str:
    """Token 脱敏显示：永不输出明文。"""
    if not value:
        return ""
    if len(value) <= 10:
        return "***"
    return f"{value[:6]}...{value[-4:]}"


def config_path(env: dict[str, str] | None = None) -> Path:
    source = env if env is not None else os.environ
    configured = (source.get(CONFIG_ENV_KEY) or "").strip()
    if configured:
        return Path(configured).expanduser()
    return DEFAULT_CONFIG_PATH.expanduser()


def _clean(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def resolve_config(env: dict[str, str] | None = None) -> ConnectionConfig:
    """按优先级解析有效连接：环境变量 → 配置文件 → 未配置。

    `env` 为显式覆盖层（如命令行 --url/--token/--collection），叠加在
    真实进程环境之上；为 None 时直接使用进程环境。
    """
    if env is None:
        source = dict(os.environ)
    else:
        source = dict(os.environ)
        source.update({key: value for key, value in env.items() if value})

    env_url = next((_clean(source.get(key)) for key in ENV_URL_KEYS if _clean(source.get(key))), "")
    env_token = _clean(source.get(ENV_TOKEN_KEY))
    env_collection = _clean(source.get(ENV_COLLECTION_KEY))
    if env_url:
        return ConnectionConfig(
            base_url=normalize_base_url(env_url),
            token=env_token,
            collection_id=env_collection,
            source="env",
            source_detail=next(
                key for key in ENV_URL_KEYS if _clean(source.get(key))
            ),
        )

    path = config_path(source)
    payload = _read_json_file(path)
    if payload and _clean(payload.get("url")):
        return ConnectionConfig(
            base_url=normalize_base_url(payload["url"]),
            token=env_token or _clean(payload.get("token")),
            collection_id=env_collection
            or _clean(payload.get("defaultCollectionId"))
            or _clean(payload.get("collectionId")),
            source="config-file",
            source_detail=str(path),
        )

    return ConnectionConfig(
        base_url="",
        token=env_token,
        collection_id=env_collection,
        source="none",
        source_detail=str(path),
    )


def save_config(
    base_url: str,
    token: str,
    collection_id: str,
    *,
    path: Path | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """写入连接配置文件，权限 0600（Token 属敏感信息）。"""
    target = path or config_path(env)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"url": base_url, "token": token, "defaultCollectionId": collection_id}
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.chmod(target, stat_module.S_IRUSR | stat_module.S_IWUSR)  # 0600
    return target


# ---------------------------------------------------------------------------
# Streamable HTTP MCP 客户端（JSON 与 SSE 双兼容）
# ---------------------------------------------------------------------------


def parse_rpc_response(body: str, request_id: Any) -> dict[str, Any] | None:
    """从 HTTP 响应体解析 JSON-RPC 响应。

    同时兼容 `application/json` 整体 JSON 与 `text/event-stream` SSE
    （按 `data:` 行逐段解析 JSON-RPC 结果），返回匹配 request_id 的那条。
    """
    body = (body or "").strip()
    if not body:
        return None
    candidates: list[Any] = []
    try:
        candidates.append(json.loads(body))
    except json.JSONDecodeError:
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[len("data:"):].strip()
            if not chunk or chunk == "[DONE]":
                continue
            try:
                candidates.append(json.loads(chunk))
            except json.JSONDecodeError:
                continue
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("id") == request_id:
            return candidate
    return None


class MCPClient:
    """最小 Streamable HTTP MCP 客户端：initialize → tools/call / tools/list。"""

    def __init__(self, config: ConnectionConfig, timeout: float = 30.0):
        if not config.base_url:
            raise ConfigError(
                "尚未配置 MeowKB 连接：请运行 `meowkb.py connect --url <URL>`，"
                "或设置 MEOWKB_MCP_URL / MEOWKB_URL 环境变量"
            )
        self.config = config
        self.timeout = timeout
        self.session_id = ""
        self.server_info: dict[str, Any] = {}

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.config.token:
            headers["Authorization"] = f"Bearer {self.config.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if extra:
            headers.update(extra)
        return headers

    def _post(self, payload: dict[str, Any]) -> tuple[int, Any, str]:
        request = urllib.request.Request(
            self.config.mcp_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return (
                    response.status,
                    response.headers,
                    response.read().decode("utf-8", errors="replace"),
                )
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace") if error.fp else ""
            raise MeowKBError(f"MCP 端点返回 HTTP {error.code}: {body[:300]}") from error
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            raise MeowKBError(f"连接 MCP 端点失败：{error}") from error

    def rpc(self, method: str, params: dict[str, Any] | None = None, request_id: int = 1) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        _, _, body = self._post(payload)
        response = parse_rpc_response(body, request_id)
        if response is None:
            raise MeowKBError("MCP 响应中找不到匹配的 JSON-RPC 结果")
        if "error" in response:
            error = response["error"]
            raise MeowKBError(
                f"MCP 错误 {error.get('code')}: {error.get('message')}"
            )
        return response.get("result") or {}

    def initialize(self) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": PROGRAM, "version": "1.0.0"},
            },
        }
        _, headers, body = self._post(payload)
        response = parse_rpc_response(body, 0)
        if response is None:
            raise MeowKBError("MCP initialize 响应无法解析")
        if "error" in response:
            error = response["error"]
            raise MeowKBError(f"MCP 错误 {error.get('code')}: {error.get('message')}")
        self.session_id = headers.get("Mcp-Session-Id") or ""
        self.server_info = (response.get("result") or {}).get("serverInfo") or {}
        return response["result"]

    def list_tools(self) -> list[dict[str, Any]]:
        result = self.rpc("tools/list", request_id=2)
        return list(result.get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        result = self.rpc(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            request_id=3,
        )
        if result.get("isError"):
            text = ""
            for item in result.get("content") or []:
                if isinstance(item, dict) and item.get("type") == "text":
                    text += item.get("text") or ""
            raise ToolError(text or "MCP 工具执行失败")
        structured = result.get("structuredContent")
        if structured is not None:
            return structured
        text = ""
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                text += item.get("text") or ""
        try:
            return json.loads(text) if text.strip() else text
        except json.JSONDecodeError:
            return text


def http_get_json(url: str, token: str = "", timeout: float = 10.0) -> tuple[int, Any]:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            status = response.status
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace") if error.fp else ""
        status = error.code
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise MeowKBError(f"请求失败：{error}") from error
    try:
        return status, json.loads(body) if body.strip() else None
    except json.JSONDecodeError:
        return status, None


# ---------------------------------------------------------------------------
# 输出辅助
# ---------------------------------------------------------------------------


def emit(data: Any, as_json: bool) -> None:
    """统一输出：--json 打原始 JSON，普通模式打印缩进 JSON 或纯文本。"""
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if isinstance(data, dict) and set(data.keys()) == {"text"}:
        print(data["text"])
        return
    if isinstance(data, str):
        print(data)
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


def require_collection(args: argparse.Namespace, config: ConnectionConfig) -> str:
    collection = (getattr(args, "collection", None) or config.collection_id or "").strip()
    if not collection:
        raise MeowKBError(
            "缺少 collection_id：请传 --collection <ID>、运行 connect 时带 "
            "--collection <ID>，或设置 MEOWKB_COLLECTION_ID"
        )
    return collection


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------


def cmd_connect(args: argparse.Namespace) -> int:
    if not (getattr(args, "url", None) or "").strip():
        raise MeowKBError("connect 需要 --url <微服根地址 / /api/v1 / /mcp>")
    base_url = normalize_base_url(args.url)
    token = args.token or ""
    collection = args.collection or ""
    path = save_config(base_url, token, collection)
    print(f"已保存配置到 {path}（权限 0600）")
    print(f"服务地址：{base_url}")
    print(f"Token：{mask_token(token) if token else '（未设置）'}")
    if collection:
        print(f"默认空间：{collection}")
    if args.no_check:
        return 0
    return cmd_status(args, override_url=base_url, override_token=token)


def cmd_status(
    args: argparse.Namespace,
    override_url: str | None = None,
    override_token: str | None = None,
) -> int:
    env: dict[str, str] = {}
    if override_url:
        env["MEOWKB_URL"] = override_url
        env["MEOWKB_TOKEN"] = override_token or ""
    config = resolve_config(env)
    as_json = getattr(args, "json", False)
    report: dict[str, Any] = {
        "ok": False,
        "source": config.source,
        "sourceDetail": config.source_detail,
        "baseUrl": config.base_url,
        "mcpUrl": config.mcp_url,
        "apiUrl": config.api_url,
        "healthUrl": config.health_url,
        "token": mask_token(config.token),
    }
    if not config.base_url:
        report["error"] = "未找到连接配置（环境变量与配置文件均为空）"
        emit(report, as_json)
        return 1

    ok = True
    try:
        status, health = http_get_json(config.health_url, config.token)
        report["health"] = {"status": status, "ok": status == 200, "body": health}
        ok = ok and status == 200
    except MeowKBError as error:
        report["health"] = {"ok": False, "error": str(error)}
        ok = False

    try:
        client = MCPClient(config)
        client.initialize()
        info = client.server_info
        tools = client.list_tools()
        report["mcp"] = {
            "ok": True,
            "server": f"{info.get('name', '')} {info.get('version', '')}".strip(),
            "sessionId": bool(client.session_id),
            "toolCount": len(tools),
        }
        report["kbToolCount"] = sum(1 for tool in tools if tool.get("name", "").startswith("kb_"))
        report["memToolCount"] = sum(1 for tool in tools if tool.get("name", "").startswith("mem_"))
    except MeowKBError as error:
        report["mcp"] = {"ok": False, "error": str(error)}
        ok = False

    # 文档 / 记忆 / 线程统计（只读探测，失败不阻断整体结论）
    try:
        client = MCPClient(config)
        client.initialize()
        collections = client.call_tool("kb_list_collections", {})
        docs_total = sum(
            int(item.get("docCount") or 0) for item in collections.get("collections", [])
        )
        report["documents"] = {
            "collections": len(collections.get("collections", [])),
            "docsTotal": docs_total,
        }
        bundle = client.call_tool("mem_context_bundle", {})
        report["memories"] = {
            "pinned": int(bundle.get("pinnedCount") or 0),
            "recent": int(bundle.get("recentCount") or 0),
        }
    except MeowKBError:
        pass

    report["ok"] = ok
    emit(report, as_json)
    return 0 if ok else 1


def cmd_mcp_config(args: argparse.Namespace) -> int:
    env: dict[str, str] = {}
    if getattr(args, "url", None):
        env["MEOWKB_URL"] = args.url
    if getattr(args, "token", None):
        env["MEOWKB_TOKEN"] = args.token
    config = resolve_config(env)
    if not config.base_url:
        raise MeowKBError("尚未配置 MeowKB 连接，请先运行 `meowkb.py connect --url <URL>`")
    print(
        json.dumps(
            {
                "mcpServers": {
                    "meowkb-knowledge-base": {
                        "type": "streamable-http",
                        "url": config.mcp_url,
                        "headers": {
                            "Authorization": "Bearer <YOUR_MEOWKB_TOKEN>"
                        },
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(
        "# 请把 <YOUR_MEOWKB_TOKEN> 替换为在 MeowKB Web UI「API 与 MCP」"
        "签发的 Token（read 或 write）。",
        file=sys.stderr,
    )
    return 0


def make_client(args: argparse.Namespace) -> MCPClient:
    env: dict[str, str] = {}
    if getattr(args, "url", None):
        env["MEOWKB_URL"] = args.url
    if getattr(args, "token", None):
        env["MEOWKB_TOKEN"] = args.token
    if getattr(args, "collection", None):
        env["MEOWKB_COLLECTION_ID"] = args.collection
    config = resolve_config(env)
    return MCPClient(config)


def tool_call(args: argparse.Namespace, name: str, arguments: dict[str, Any]) -> Any:
    client = make_client(args)
    return client.call_tool(name, arguments)


def _collection_for(args: argparse.Namespace) -> str:
    config = resolve_config(
        {k: v for k, v in {
            "MEOWKB_URL": getattr(args, "url", "") or "",
            "MEOWKB_TOKEN": getattr(args, "token", "") or "",
            "MEOWKB_COLLECTION_ID": getattr(args, "collection", "") or "",
        }.items() if v}
    )
    return require_collection(args, config)


def cmd_context(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {}
    if getattr(args, "collection", None):
        arguments["collection_id"] = args.collection
    if args.recent_days is not None:
        arguments["recent_days"] = args.recent_days
    if args.max_chars is not None:
        arguments["max_chars"] = args.max_chars
    emit(tool_call(args, "mem_context_bundle", arguments), args.json)
    return 0


def cmd_m_search(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"query": args.query}
    if getattr(args, "collection", None):
        arguments["collection_id"] = args.collection
    if args.mode:
        arguments["mode"] = args.mode
    if args.unit_type:
        arguments["unit_type"] = args.unit_type
    if args.label:
        arguments["label"] = args.label
    if args.limit is not None:
        arguments["limit"] = args.limit
    if args.include_docs:
        arguments["include_docs"] = True
    if args.include_history:
        arguments["include_history"] = True
    if args.no_expand:
        arguments["expand_relations"] = False
    emit(tool_call(args, "mem_search", arguments), args.json)
    return 0


def cmd_m_get(args: argparse.Namespace) -> int:
    emit(tool_call(args, "mem_get", {"memory_id": args.memory_id}), args.json)
    return 0


def cmd_m_add(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {
        "collection_id": _collection_for(args),
        "title": args.title,
        "content": args.content,
    }
    if args.unit_type:
        if args.unit_type not in MEMORY_UNIT_TYPES:
            raise MeowKBError(
                f"unit_type 不合法：{args.unit_type}（可选：{'/'.join(MEMORY_UNIT_TYPES)}）"
            )
        arguments["unit_type"] = args.unit_type
    if args.importance is not None:
        arguments["importance"] = args.importance
    if args.labels:
        arguments["labels"] = [item.strip() for item in args.labels.split(",") if item.strip()]
    if args.keywords:
        arguments["keywords"] = [item.strip() for item in args.keywords.split(",") if item.strip()]
    if args.source_app:
        arguments["source_app"] = args.source_app
    if args.event_start:
        arguments["event_start"] = args.event_start
    if args.event_end:
        arguments["event_end"] = args.event_end
    if args.force:
        arguments["force"] = True
    emit(tool_call(args, "mem_add", arguments), args.json)
    return 0


def cmd_m_update(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"memory_id": args.memory_id}
    if args.title is not None:
        arguments["title"] = args.title
    if args.content is not None:
        arguments["content"] = args.content
    if args.unit_type is not None:
        if args.unit_type not in MEMORY_UNIT_TYPES:
            raise MeowKBError(
                f"unit_type 不合法：{args.unit_type}（可选：{'/'.join(MEMORY_UNIT_TYPES)}）"
            )
        arguments["unit_type"] = args.unit_type
    if args.importance is not None:
        arguments["importance"] = args.importance
    if args.status is not None:
        arguments["status"] = args.status
    if args.expected_revision is not None:
        arguments["expected_revision"] = args.expected_revision
    emit(tool_call(args, "mem_update", arguments), args.json)
    return 0


def cmd_m_relate(args: argparse.Namespace) -> int:
    if args.relation_type not in RELATION_TYPES:
        raise MeowKBError(
            f"relation_type 不合法：{args.relation_type}（可选：{'/'.join(RELATION_TYPES)}）"
        )
    arguments: dict[str, Any] = {
        "source_memory_id": args.source_id,
        "target_memory_id": args.target_id,
        "relation_type": args.relation_type,
    }
    if args.strength is not None:
        arguments["strength"] = args.strength
    if args.reason:
        arguments["reason"] = args.reason
    emit(tool_call(args, "mem_relate", arguments), args.json)
    return 0


def cmd_m_supersede(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {
        "old_memory_id": args.old_id,
        "new_memory_id": args.new_id,
    }
    if args.reason:
        arguments["reason"] = args.reason
    emit(tool_call(args, "mem_supersede", arguments), args.json)
    return 0


def cmd_m_history(args: argparse.Namespace) -> int:
    emit(tool_call(args, "mem_history", {"memory_id": args.memory_id}), args.json)
    return 0


def cmd_kb_collections(args: argparse.Namespace) -> int:
    emit(tool_call(args, "kb_list_collections", {}), args.json)
    return 0


def cmd_kb_docs(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"limit": args.limit}
    if getattr(args, "collection", None):
        arguments["collection_id"] = args.collection
    if args.query:
        arguments["query"] = args.query
    if args.tag:
        arguments["tag"] = args.tag
    emit(tool_call(args, "kb_list_docs", arguments), args.json)
    return 0


def cmd_kb_search(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"query": args.query}
    if getattr(args, "collection", None):
        arguments["collection_id"] = args.collection
    if args.mode:
        arguments["mode"] = args.mode
    if args.top_k is not None:
        arguments["top_k"] = args.top_k
    emit(tool_call(args, "kb_search", arguments), args.json)
    return 0


def cmd_kb_toc(args: argparse.Namespace) -> int:
    emit(tool_call(args, "kb_get_toc", {"doc_id": args.doc_id}), args.json)
    return 0


def cmd_kb_read(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"doc_id": args.doc_id}
    if args.section_id:
        arguments["section_id"] = args.section_id
    if args.page_start is not None:
        arguments["page_start"] = args.page_start
    if args.page_end is not None:
        arguments["page_end"] = args.page_end
    if args.images:
        arguments["include_images"] = True
    emit(tool_call(args, "kb_read_section", arguments), args.json)
    return 0


def _read_content_source(args: argparse.Namespace) -> str:
    if args.file:
        return Path(args.file).expanduser().read_text(encoding="utf-8")
    if args.content:
        return args.content
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise MeowKBError("缺少正文内容：请传位置参数、--file <路径>，或通过 stdin 提供文本")


def cmd_kb_add_text(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {
        "collection_id": _collection_for(args),
        "content": _read_content_source(args),
    }
    if args.title:
        arguments["title"] = args.title
    if args.format:
        arguments["format"] = args.format
    if args.tags:
        arguments["tags"] = [item.strip() for item in args.tags.split(",") if item.strip()]
    if args.source_uri:
        arguments["source_uri"] = args.source_uri
    emit(tool_call(args, "kb_add_text", arguments), args.json)
    return 0


def cmd_kb_ingest_url(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {
        "url": args.url,
        "collection_id": _collection_for(args),
    }
    if args.auth_profile:
        arguments["auth_profile"] = args.auth_profile
    emit(tool_call(args, "kb_ingest_url", arguments), args.json)
    return 0


def cmd_kb_job(args: argparse.Namespace) -> int:
    emit(tool_call(args, "kb_get_job_status", {"job_id": args.job_id}), args.json)
    return 0


def cmd_t_sync(args: argparse.Namespace) -> int:
    messages_raw = _read_content_source(args)
    try:
        messages = json.loads(messages_raw)
    except json.JSONDecodeError as error:
        raise MeowKBError(f"--messages-file / stdin 必须是 JSON 数组：{error}") from error
    if not isinstance(messages, list) or not messages:
        raise MeowKBError("messages 必须是非空 JSON 数组（元素含 role 与 content）")
    arguments: dict[str, Any] = {
        "collection_id": _collection_for(args),
        "source": args.source,
        "external_thread_id": args.thread_id,
        "messages": messages,
    }
    if args.title:
        arguments["title"] = args.title
    if args.summary:
        arguments["summary"] = args.summary
    emit(tool_call(args, "mem_thread_sync", arguments), args.json)
    return 0


def cmd_t_search(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"query": args.query}
    if getattr(args, "collection", None):
        arguments["collection_id"] = args.collection
    if args.thread_id:
        arguments["thread_id"] = args.thread_id
    if args.limit is not None:
        arguments["limit"] = args.limit
    emit(tool_call(args, "mem_thread_search", arguments), args.json)
    return 0


# ---------------------------------------------------------------------------
# 命令行解析
# ---------------------------------------------------------------------------


def _common_options() -> argparse.ArgumentParser:
    """子命令共享的全局选项（放主解析器和每个子解析器上，前后皆可用）。"""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="以原始 JSON 输出结果")
    common.add_argument("--url", help="覆盖 MeowKB 服务地址（根地址 / /api/v1 / /mcp）")
    common.add_argument("--token", help="覆盖 API Token（不会写入输出）")
    common.add_argument("--collection", help="覆盖默认知识空间 ID")
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_options()
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        parents=[common],
        description="喵喵知识库（MeowKB）CLI / MCP 辅助脚本（零第三方依赖）",
    )

    subparsers = parser.add_subparsers(dest="command")

    p_connect = subparsers.add_parser(
        "connect", parents=[common], help="保存连接配置并探活"
    )
    p_connect.add_argument("--no-check", action="store_true", help="保存后跳过探活")
    p_connect.set_defaults(func=cmd_connect)

    p_status = subparsers.add_parser("status", parents=[common], help="检查配置来源与连接健康状态")
    p_status.set_defaults(func=cmd_status)

    subparsers.add_parser("mcp-config", parents=[common], help="打印客户端 mcpServers 配置 JSON").set_defaults(
        func=cmd_mcp_config
    )

    p_context = subparsers.add_parser("context", parents=[common], help="新会话启动上下文简报（mem_context_bundle）")
    p_context.add_argument("--recent-days", type=int, default=None)
    p_context.add_argument("--max-chars", type=int, default=None)
    p_context.set_defaults(func=cmd_context)

    p_m_search = subparsers.add_parser("m-search", parents=[common], help="检索个人记忆（mem_search）")
    p_m_search.add_argument("query")
    p_m_search.add_argument("--mode", choices=["quick", "deep"], default=None)
    p_m_search.add_argument("--unit-type", choices=MEMORY_UNIT_TYPES, default=None)
    p_m_search.add_argument("--label", default=None)
    p_m_search.add_argument("--limit", type=int, default=None)
    p_m_search.add_argument("--include-docs", action="store_true")
    p_m_search.add_argument("--include-history", action="store_true")
    p_m_search.add_argument("--no-expand", action="store_true", help="关闭关系扩散")
    p_m_search.set_defaults(func=cmd_m_search)

    p_m_get = subparsers.add_parser("m-get", parents=[common], help="读取单条记忆（mem_get）")
    p_m_get.add_argument("memory_id")
    p_m_get.set_defaults(func=cmd_m_get)

    p_m_add = subparsers.add_parser("m-add", parents=[common], help="新增个人记忆（mem_add）")
    p_m_add.add_argument("content")
    p_m_add.add_argument("-t", "--title", required=True)
    p_m_add.add_argument("--unit-type", choices=MEMORY_UNIT_TYPES, default=None)
    p_m_add.add_argument("--importance", type=float, default=None)
    p_m_add.add_argument("--labels", default=None, help="逗号分隔")
    p_m_add.add_argument("--keywords", default=None, help="逗号分隔，6-12 个召回触发词")
    p_m_add.add_argument("--source-app", default=None)
    p_m_add.add_argument("--event-start", default=None)
    p_m_add.add_argument("--event-end", default=None)
    p_m_add.add_argument("--force", action="store_true", help="跳过相似记忆提醒强制写入")
    p_m_add.set_defaults(func=cmd_m_add)

    p_m_update = subparsers.add_parser("m-update", parents=[common], help="原位更新记忆（mem_update）")
    p_m_update.add_argument("memory_id")
    p_m_update.add_argument("--title", default=None)
    p_m_update.add_argument("--content", default=None)
    p_m_update.add_argument("--unit-type", choices=MEMORY_UNIT_TYPES, default=None)
    p_m_update.add_argument("--importance", type=float, default=None)
    p_m_update.add_argument("--status", default=None)
    p_m_update.add_argument(
        "--expected-revision", type=int, default=None, help="乐观锁版本号（冲突返回 409）"
    )
    p_m_update.set_defaults(func=cmd_m_update)

    p_m_relate = subparsers.add_parser("m-relate", parents=[common], help="建立记忆关系（mem_relate）")
    p_m_relate.add_argument("source_id")
    p_m_relate.add_argument("target_id")
    p_m_relate.add_argument("--relation-type", required=True, choices=RELATION_TYPES)
    p_m_relate.add_argument("--strength", type=float, default=None)
    p_m_relate.add_argument("--reason", default=None)
    p_m_relate.set_defaults(func=cmd_m_relate)

    p_m_supersede = subparsers.add_parser("m-supersede", parents=[common], help="新结论取代旧结论（mem_supersede）")
    p_m_supersede.add_argument("old_id")
    p_m_supersede.add_argument("new_id")
    p_m_supersede.add_argument("--reason", default=None)
    p_m_supersede.set_defaults(func=cmd_m_supersede)

    p_m_history = subparsers.add_parser("m-history", parents=[common], help="记忆演进链（mem_history）")
    p_m_history.add_argument("memory_id")
    p_m_history.set_defaults(func=cmd_m_history)

    subparsers.add_parser("kb-collections", parents=[common], help="列出知识空间（kb_list_collections）").set_defaults(
        func=cmd_kb_collections
    )

    p_kb_docs = subparsers.add_parser("kb-docs", parents=[common], help="列出文档摘要（kb_list_docs）")
    p_kb_docs.add_argument("--query", default=None)
    p_kb_docs.add_argument("--tag", default=None)
    p_kb_docs.add_argument("--limit", type=int, default=20)
    p_kb_docs.set_defaults(func=cmd_kb_docs)

    p_kb_search = subparsers.add_parser("kb-search", parents=[common], help="知识库检索（kb_search）")
    p_kb_search.add_argument("query")
    p_kb_search.add_argument("--mode", choices=["quick", "sag2"], default=None)
    p_kb_search.add_argument("--top-k", type=int, default=None)
    p_kb_search.set_defaults(func=cmd_kb_search)

    p_kb_toc = subparsers.add_parser("kb-toc", parents=[common], help="文档目录树（kb_get_toc）")
    p_kb_toc.add_argument("doc_id")
    p_kb_toc.set_defaults(func=cmd_kb_toc)

    p_kb_read = subparsers.add_parser("kb-read", parents=[common], help="按章节/页码精读（kb_read_section）")
    p_kb_read.add_argument("doc_id")
    p_kb_read.add_argument("--section-id", default=None)
    p_kb_read.add_argument("--page-start", type=int, default=None)
    p_kb_read.add_argument("--page-end", type=int, default=None)
    p_kb_read.add_argument("--images", action="store_true", help="附带 Lazy Vision 原图")
    p_kb_read.set_defaults(func=cmd_kb_read)

    p_kb_add = subparsers.add_parser("kb-add-text", parents=[common], help="长文本入库（kb_add_text）")
    p_kb_add.add_argument("content", nargs="?", default=None)
    p_kb_add.add_argument("-f", "--file", default=None, help="从文件读取正文")
    p_kb_add.add_argument("--title", default=None)
    p_kb_add.add_argument("--format", choices=["markdown", "plain"], default=None)
    p_kb_add.add_argument("--tags", default=None, help="逗号分隔")
    p_kb_add.add_argument("--source-uri", default=None)
    p_kb_add.set_defaults(func=cmd_kb_add_text)

    p_kb_ingest = subparsers.add_parser(
        "kb-ingest-url", parents=[common],
        help="抓取网页/公众号/GitHub/知乎入库（kb_ingest_url）",
    )
    p_kb_ingest.add_argument("url")
    p_kb_ingest.add_argument("--auth-profile", default=None)
    p_kb_ingest.set_defaults(func=cmd_kb_ingest_url)

    p_kb_job = subparsers.add_parser("kb-job", parents=[common], help="查询入库任务状态（kb_get_job_status）")
    p_kb_job.add_argument("job_id")
    p_kb_job.set_defaults(func=cmd_kb_job)

    p_t_sync = subparsers.add_parser("t-sync", parents=[common], help="幂等归档对话线程（mem_thread_sync）")
    p_t_sync.add_argument("--source", required=True, help="来源工具标识，如 alma / claude-code")
    p_t_sync.add_argument("--thread-id", required=True, help="外部会话 ID（幂等键）")
    p_t_sync.add_argument("--title", default=None)
    p_t_sync.add_argument("--summary", default=None)
    p_t_sync.add_argument(
        "-f",
        "--file",
        default=None,
        help="消息 JSON 数组文件（元素含 role 与 content，可选 id / sent_at）；缺省读 stdin",
    )
    p_t_sync.set_defaults(func=cmd_t_sync)

    p_t_search = subparsers.add_parser("t-search", parents=[common], help="检索归档对话片段（mem_thread_search）")
    p_t_search.add_argument("query")
    p_t_search.add_argument("--thread-id", default=None)
    p_t_search.add_argument("--limit", type=int, default=None)
    p_t_search.set_defaults(func=cmd_t_search)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        parser.print_help()
        return 2
    try:
        return int(args.func(args) or 0)
    except MeowKBError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
