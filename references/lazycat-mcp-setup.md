# 懒猫微服 MeowKB Remote MCP 接入指南

MeowKB（喵喵知识库）以懒猫微服（Lazycat MicroServer）应用形式部署，
对 Agent 暴露一个 Streamable HTTP 的 Remote MCP 端点。本指南覆盖从
获取地址、签发 Token 到各客户端配置与连通性检查的完整流程。

## 1. 获取 MCP 端点地址

在懒猫微服应用商店安装并启动 MeowKB 后，服务地址形如：

```text
https://meowkb.<your-box>.heiyu.space
```

其中 `<your-box>` 是**你自己盒子**的域名。派生地址：

| 用途 | 地址 |
| --- | --- |
| Remote MCP 端点（Streamable HTTP，POST） | `https://meowkb.<your-box>.heiyu.space/mcp` |
| REST API 基址 | `https://meowkb.<your-box>.heiyu.space/api/v1` |
| 健康检查 | `https://meowkb.<your-box>.heiyu.space/api/health` |
| Skill 文档（自动填充真实地址） | `https://meowkb.<your-box>.heiyu.space/skill.md` |

> 提示：已部署实例的 `/skill.md` 会把 `{base_url}` 动态替换为你的真实地址，
> 并生成可直接复制的 MCP / curl 配置。本仓库所有文档中的
> `meowkb.<your-box>.heiyu.space` 均为占位符，请替换为你自己的地址。

## 2. 签发 API Token（Web UI「API 与 MCP」）

1. 打开 MeowKB Web UI → 「API 与 MCP」页面。
2. 选择权限签发 Token：
   - `read`：只读检索（`kb_search`、`mem_search`、`mem_get`、
     `mem_thread_search` 等）。
   - `write`：读写与入库（`mem_add` / `mem_update` / `kb_add_text` /
     `kb_ingest_url` / `mem_thread_sync` 等全部工具）。
3. Token 只在签发时完整展示一次，请立即妥善保存。后续所有请求携带：

```text
Authorization: Bearer <YOUR_MEOWKB_TOKEN>
```

> 安全约定：不要把真实 Token 提交进任何仓库、日志或截图；
> `scripts/meowkb.py` 的所有输出都只会显示脱敏 Token。

## 3. 客户端配置 Remote MCP

通用 JSON 结构（`.mcp.json.example` 同款）：

```json
{
  "mcpServers": {
    "meowkb-knowledge-base": {
      "type": "streamable-http",
      "url": "https://meowkb.<your-box>.heiyu.space/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_MEOWKB_TOKEN>"
      }
    }
  }
}
```

各客户端落点：

- **Alma**：Settings → MCP → 添加 Remote MCP，粘贴上述 URL 与 Header；
  或把本仓库作为 Skill 安装到 `~/.config/alma/skills/meowkb`。
- **Claude Code**：写入项目或全局 `.mcp.json`（结构同上），
  或安装到 `~/.claude/skills/meowkb`。
- **Codex**：安装到 `~/.codex/skills/meowkb`，或在 MCP 配置中添加
  streamable HTTP server。
- **Cursor**：Settings → MCP → Add MCP Server，Type 选 `streamable-http`。
- **Cherry Studio**：设置 → MCP 服务器 → 添加，类型选「流式 HTTP」，
  填入 URL 并在 Headers 中加 Authorization。

一键安装本 Skill：

```bash
npx skills add dnwwdwd/meowkb-skill
# 或手动
mkdir -p ~/.config/alma/skills/meowkb && cp -r SKILL.md references scripts ~/.config/alma/skills/meowkb/
```

## 4. 本地连接检查

### 方式一：CLI 探活（推荐）

```bash
python3 scripts/meowkb.py connect --url "https://meowkb.<your-box>.heiyu.space" \
  --token <YOUR_MEOWKB_TOKEN>
```

`connect` 会保存配置（`~/.meowkb/config.json`，权限 0600）并自动探活：
请求 `GET /api/health` + MCP `initialize` + `tools/list`，
报告工具数量与文档/记忆统计。之后随时可复查：

```bash
python3 scripts/meowkb.py status
python3 scripts/meowkb.py mcp-config   # 打印各客户端可用的 mcpServers JSON
```

### 方式二：curl 手动检查

```bash
# 健康检查
curl -s "https://meowkb.<your-box>.heiyu.space/api/health" \
  -H "Authorization: Bearer <YOUR_MEOWKB_TOKEN>"

# MCP tools/list（Streamable HTTP JSON-RPC）
curl -s -X POST "https://meowkb.<your-box>.heiyu.space/mcp" \
  -H "Authorization: Bearer <YOUR_MEOWKB_TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

返回 20 个工具（`kb_*` 9 个 + `mem_*` 11 个）即为连通。`read` Token
调用写入类工具会收到权限错误，属预期行为。

## 5. 常见问题

- **401 / 403**：Token 缺失、过期或权限不足；确认 Header 拼写为
  `Bearer <token>`（有 `Bearer ` 前缀）。
- **405**：用了 GET 请求 `/mcp`；该端点仅接受 POST（Streamable HTTP JSON-RPC）。
- **响应是 SSE 流**：服务端可能返回 `text/event-stream`；
  `scripts/meowkb.py` 已兼容 JSON 与 SSE 两种响应格式。
- **盒子域名解析失败**：确认处于懒猫微服网络环境（局域网或已连接
  Heiyu 加速服务），且使用的是自己盒子的域名。
