# MeowKB Skill（喵喵知识库 Agent Skill）

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

**MeowKB Skill** 让任意 AI Agent（Alma / Claude Code / Codex / Cursor /
Cherry Studio …）通过**懒猫微服（Lazycat MicroServer）Remote MCP** 使用
「喵喵知识库（MeowKB）」：个人知识库检索与精读溯源、网页 / 公众号 / GitHub /
知乎抓取入库、**跨会话长期记忆**读写与演进、以及跨工具**对话线程归档与回溯**。

核心行为规范涵盖：会话开局 Context Bundle 注入、最小够用的检索路由、
写入前先去重的记忆沉淀、有界精读不死循环、以及「引用必附来源」的应答契约。

## 为什么是 Remote MCP 架构

MeowKB 以懒猫微服应用形式部署在你自己的盒子上，对 Agent 暴露一个
Streamable HTTP 的 MCP 端点：

```text
https://meowkb.<your-box>.heiyu.space/mcp
```

- **数据不出盒子**：知识库文档、记忆、归档线程全部存在你自己的微服里。
- **一个端点，多端共享**：Alma、Claude Code、Codex、Cursor、Cherry Studio
  只要有 Streamable HTTP MCP 客户端能力，都能接到同一份记忆与知识库。
- **Token 分级**：Web UI「API 与 MCP」签发 `read` / `write` Token，
  只读检索与读写入库权限分离。
- 若你已部署实例，可直接从 `https://meowkb.<your-box>.heiyu.space/skill.md`
  拉取自动填充了真实地址的 Skill 文档。

## 特性亮点

- **First Move**：新会话开局调用 `mem_context_bundle`，零 LLM 拉取
  Owner Profile + 高重要度长期记忆 + 近期工作记忆简报；明确了何时该跳过。
- **检索路由（记忆 + 文档 + 线程）**：
  - 记忆：`mem_search`（关系扩散 `expand_relations`、联合检索 `include_docs`）→ `mem_get`；
  - 文档：`kb_search`（`quick` 快搜 / `sag2` 多跳深搜）→ `kb_get_toc` →
    `kb_read_section` **渐进式有界精读**——先目录后分段，不一次拉全篇，
    报错或空结果直接汇报证据缺口，不死循环；
  - 线程：`mem_thread_search` 跨端对话全文检索。
- **沉淀与演进记忆**：写入前先 `mem_search` 去重；`mem_update`
  （`expected_revision` 乐观锁，409 冲突安全重试）、`mem_supersede`
  （结论演进链）、`mem_relate`（`relates_to` / `supports` / `contradicts` /
  `depends_on` / `evolves`）；`unit_type` 七类枚举与 importance 刻度规范；
  删除必须先经用户确认。
- **入库与归档**：`kb_add_text` 同步入库、`kb_ingest_url` 异步抓取 +
  `kb_get_job_status` 轮询、`mem_thread_sync` 幂等线程归档（按
  `external_msg_id` 去重，重复调用不写重）。
- **Fallback Script**：Agent 线程未挂载 MCP 工具时，用随附的零依赖 CLI
  直接连接 `/mcp` 端点完成所有操作。
- **Response Contract**：引用记忆或文档时简短附来源行
  （如 `Source: kb_search + kb_read_section`）。

## 20 个 MCP 工具

`kb_*` 9 个（知识库）+ `mem_*` 11 个（记忆与线程），完整参数表见
[references/mcp-tools.md](references/mcp-tools.md)：

| 知识库（kb_*） | 权限 | 记忆与线程（mem_*） | 权限 |
| --- | --- | --- | --- |
| `kb_search` | read | `mem_context_bundle` | read |
| `kb_get_toc` | read | `mem_search` | read |
| `kb_read_section` | read | `mem_get` | read |
| `kb_list_docs` | read | `mem_history` | read |
| `kb_list_collections` | read | `mem_thread_search` | read |
| `kb_get_job_status` | read | `mem_add` | write |
| `kb_add_text` | write | `mem_update` | write |
| `kb_ingest_url` | write | `mem_supersede` | write |
| `kb_delete_doc` | write | `mem_relate` / `mem_delete` | write |
| | | `mem_thread_sync` | write |

## 安装

### 方式一：npx skills（通用）

```bash
npx skills add dnwwdwd/meowkb-skill
```

### 方式二：Alma

```bash
git clone https://github.com/dnwwdwd/meowkb-skill.git
mkdir -p ~/.config/alma/skills/meowkb
cp -r meowkb-skill/SKILL.md meowkb-skill/references meowkb-skill/scripts ~/.config/alma/skills/meowkb/
```

### 方式三：Claude Code

```bash
mkdir -p ~/.claude/skills/meowkb
cp -r meowkb-skill/{SKILL.md,references,scripts} ~/.claude/skills/meowkb/
```

### 方式四：Codex

```bash
mkdir -p ~/.codex/skills/meowkb
cp -r meowkb-skill/{SKILL.md,references,scripts} ~/.codex/skills/meowkb/
```

### 方式五：从已部署的懒猫微服实例拉取

实例的 `/skill.md` 会自动填充你的真实地址与 curl 示例：

```bash
mkdir -p ~/.config/alma/skills/meowkb
curl -fsSL https://meowkb.<your-box>.heiyu.space/skill.md \
  -o ~/.config/alma/skills/meowkb/SKILL.md
```

## 配置连接

### A. Remote MCP（推荐）

参照 [.mcp.json.example](.mcp.json.example)，在各客户端的 MCP 配置中加入：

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

Token 在 MeowKB Web UI「API 与 MCP」页面签发。分客户端落点详见
[references/lazycat-mcp-setup.md](references/lazycat-mcp-setup.md)。

### B. CLI 回退（零依赖）

当 Agent 线程没有挂载 MCP 工具时，用 `scripts/meowkb.py`
（纯 Python 3 标准库，无任何第三方依赖）直接操作：

```bash
# 首次连接：解析 URL、保存配置（~/.meowkb/config.json，0600）、自动探活
python3 scripts/meowkb.py connect \
  --url "https://meowkb.<your-box>.heiyu.space" \
  --token <YOUR_MEOWKB_TOKEN> \
  --collection <COL_ID>

# 之后随时检查状态 / 导出客户端配置
python3 scripts/meowkb.py status
python3 scripts/meowkb.py mcp-config
```

连接配置解析优先级（先到先得）：

1. 环境变量：`MEOWKB_MCP_URL` / `MEOWKB_URL`、`MEOWKB_TOKEN`、
   `MEOWKB_COLLECTION_ID`
2. 配置文件：`${MEOWKB_CONFIG:-~/.meowkb/config.json}`
   （字段 `url`、`token`、`defaultCollectionId`）

URL 归一化：接受根地址、`/api/v1` 或完整 `/mcp`，自动推导
`mcp_url` / `api_url` / `health_url`；拒绝内嵌凭据、查询串与非 http(s) 协议；
输出永远脱敏 Token。

### CLI 子命令一览

| 分组 | 子命令 | 对应 MCP 工具 |
| --- | --- | --- |
| 连接 | `connect` / `status` / `mcp-config` | initialize + tools/list 探活 |
| 记忆 | `context` | `mem_context_bundle` |
| | `m-search` / `m-get` / `m-add` / `m-update` / `m-relate` / `m-supersede` / `m-history` | `mem_search` / `mem_get` / `mem_add` / `mem_update` / `mem_relate` / `mem_supersede` / `mem_history` |
| 知识库 | `kb-collections` / `kb-docs` / `kb-search` / `kb-toc` / `kb-read` / `kb-add-text` / `kb-ingest-url` / `kb-job` | 同名 `kb_*` 工具 |
| 线程 | `t-sync` / `t-search` | `mem_thread_sync` / `mem_thread_search` |

所有子命令支持 `--json` 结构化输出与全局 `--url` / `--token` / `--collection`
覆盖。MCP 客户端封装同时兼容 `application/json` 与 `text/event-stream`
（SSE）响应。

## 目录结构

```text
meowkb-skill/
├── SKILL.md                     # Skill 入口：行为规范与工作流
├── references/
│   ├── lazycat-mcp-setup.md     # 懒猫微服接入：地址、Token、各客户端配置
│   ├── mcp-tools.md             # 20 个 MCP 工具完整参数表
│   └── workflows.md             # 联合检索 / 线程同步 / 记忆演进最佳实践
├── scripts/
│   └── meowkb.py                # 零依赖 CLI / MCP 辅助脚本
├── tests/
│   └── test_meowkb_cli.py       # 标准库 unittest 测试套件
├── .mcp.json.example            # Remote MCP 客户端配置示例
├── .gitignore
├── LICENSE                      # Apache License 2.0
└── README.md
```

## 测试

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

覆盖：URL 标准化与非法 URL 拒绝、环境变量 / 配置文件优先级、Token 脱敏、
`connect` 配置落盘与 0600 权限、MCP JSON 与 SSE 响应解析，以及本地 mock
HTTPServer 验证的 `status` / `m-search` / `kb-search` 全链路。

## 相关项目

- [dnwwdwd/miaomiao-search](https://github.com/dnwwdwd/miaomiao-search) —
  喵喵搜索（MeowKB 的网页抓取连接器）
- [dnwwdwd/project-vibe-spec](https://github.com/dnwwdwd/project-vibe-spec)

## 开源协议

[Apache License 2.0](LICENSE)
