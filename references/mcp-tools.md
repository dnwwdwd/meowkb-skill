# MeowKB MCP 工具完整清单（20 个）

与后端 `mcp_server.py` 的 `TOOLS` 一一对应：`kb_*` 9 个 + `mem_*` 11 个。
可通过 MCP `tools/list` 实时获取。权限列中：

- **read**：只读工具，`read` Token 可调用。
- **write**：写入工具，仅 `write` Token 可调用（越权返回权限错误）。

通用调用格式（Streamable HTTP JSON-RPC，`POST /mcp`）：

```json
{ "jsonrpc": "2.0", "id": 1, "method": "tools/call",
  "params": { "name": "<tool>", "arguments": { } } }
```

成功返回 `result.content[0].text`（JSON 字符串）与 `result.structuredContent`
（结构化对象）；失败返回 `result.isError: true` 及错误文本。

---

## 知识库工具（kb_*，9 个）

### kb_list_docs — read
列出知识库文档摘要与元数据，可按空间、关键词、标签过滤。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| collection_id | string | 否 | — | 限定知识空间 |
| query | string | 否 | — | 标题/摘要模糊过滤 |
| tag | string | 否 | — | 标签过滤 |
| limit | integer | 否 | 20 | 上限 100 |

典型返回：`{ "documents": [{ "id", "title", "summary", "collectionId", "updatedAt", ... }], "total" }`

### kb_search — read
中文 BM25 快搜或 SAG2 多跳深搜，返回面包屑、页码、高亮片段与关联图片。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| query | string | **是** | — | 检索词 |
| collection_id | string | 否 | — | 限定知识空间 |
| mode | string（`quick`/`sag2`） | 否 | `quick` | `sag2` 为多跳深搜 |
| top_k | integer | 否 | 10 | 上限 30 |

典型返回（quick）：`{ "hits": [{ "docId", "title", "breadcrumb", "page", "snippet", "images" }], "mode": "quick" }`

### kb_get_toc — read
获取文档的 PageIndex 风格目录树。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| doc_id | string | **是** | — | 文档 ID |

典型返回：`{ "docId", "title", "toc": [...] }`

### kb_read_section — read
按章节或页码范围读取原文；`include_images=true` 时返回 Lazy Vision 原图数据。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| doc_id | string | **是** | — | 文档 ID |
| section_id | string | 否 | — | 章节定位 |
| page_start | integer | 否 | — | 页码范围起点 |
| page_end | integer | 否 | — | 页码范围终点 |
| include_images | boolean | 否 | false | 附带原图（dataUrl） |

典型返回：`{ "docId", "sectionId", "text", "images": [{ "path", "page", "dataUrl"? }] }`

### kb_ingest_url — write
通过喵喵搜索抓取网页 / 公众号 / GitHub / 知乎并入库。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| url | string | **是** | — | 仅支持 http/https |
| collection_id | string | **是** | — | 目标知识空间 |
| auth_profile | string | 否 | — | 需登录抓取时使用的认证档案 |

典型返回：`{ "documentId", "status": "queued", "duplicate": bool, "jobId" }`
（同 URL 重复入库返回 `duplicate: true`）

### kb_list_collections — read
列出当前权限可见的知识空间及其文档数量。无参数。

典型返回：`{ "collections": [{ "id", "name", "description", "docCount", "createdAt" }], "total" }`

### kb_add_text — write
直接向指定空间添加长文本 / Markdown 并完成解析入库（默认同步等待解析完成）。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| collection_id | string | **是** | — | 目标知识空间 |
| content | string | **是** | — | 正文 |
| title | string | 否 | — | 文档标题 |
| format | string（`markdown`/`plain`） | 否 | `markdown` | 正文格式 |
| tags | string[] | 否 | — | 标签数组 |
| source_uri | string | 否 | — | 来源 URI |

典型返回：入库文档与解析结果（`documentId`、`chunkCount` 等）。

### kb_get_job_status — read
按 job_id 查询入库 / 抓取任务状态与解析进度。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| job_id | string | **是** | — | 任务 ID |

典型返回：`{ "jobId", "docId", "jobType", "status", "progressCurrent", "progressTotal", "documentStatus", "chunkCount", "lastError", "updatedAt" }`

### kb_delete_doc — write
删除指定文档及其原文、解析结果与检索索引。**调用前必须获得用户明确确认。**

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| doc_id | string | **是** | — | 文档 ID |

典型返回：`{ "deleted": true, "docId" }`

---

## 记忆与线程工具（mem_*，11 个）

### mem_context_bundle — read
新会话开局调用：拉取 Owner Profile + 高重要度长期记忆 + 近期工作记忆的
启动上下文简报（零 LLM）。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| collection_id | string | 否 | — | 限定记忆空间 |
| recent_days | integer | 否 | 7 | 近期工作记忆回看天数 |
| max_chars | integer | 否 | 4000 | 简报最大字符数（下限 200） |

典型返回：`{ "generatedAt", "charCount", "profile", "pinnedCount", "recentCount", "items": [...], "markdown", "collectionId" }`

### mem_search — read
无向量混合检索个人记忆（BM25 + 重要度 + 时效 + 关系扩散），可一键联合检索知识库文档。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| query | string | **是** | — | 检索词 |
| collection_id | string | 否 | — | 限定记忆空间 |
| mode | string（`quick`/`deep`） | 否 | `quick` | deep 检索更重 |
| unit_type | string | 否 | — | 按 unit_type 过滤（可传数组） |
| label | string | 否 | — | 按标签过滤（可传数组） |
| include_history | boolean | 否 | false | 含历史版本 |
| include_docs | boolean | 否 | false | 联合检索知识库文档 |
| expand_relations | boolean | 否 | true | 关系边扩散召回 |
| limit | integer | 否 | 10 | 返回条数 |

典型返回：`{ "hits": [{ "memoryId", "title", "content", "unitType", "importance", "score", "revision", "relations"? }], ... }`

### mem_get — read
读取单条记忆全文、当前 revision 与 1-hop 关系列表。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| memory_id | string | **是** | — | 记忆 ID |

典型返回：`{ "memoryId", "title", "content", "unitType", "importance", "revision", "labels", "keywords", "relations": [...] }`

### mem_add — write
新增一条个人记忆（同步写库 + FTS + 明文 .md）。写入前会返回相似记忆提醒。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| collection_id | string | **是** | — | 目标记忆空间 |
| title | string | **是**（建议必填） | — | 标题 |
| content | string | **是** | — | 正文 |
| unit_type | string（`fact`/`decision`/`preference`/`plan`/`procedure`/`event`/`insight`） | 否 | `fact` | 记忆类型 |
| importance | number | 否 | 0.6 | 重要度 0-1 |
| labels | string[] | 否 | — | 标签 |
| keywords | string[] | 否 | — | 6-12 个中文 BM25 召回触发词（强烈建议填写） |
| source_app | string | 否 | — | 来源应用标识 |
| source_thread_id | string | 否 | — | 来源线程 ID |
| source_doc_id | string | 否 | — | 关联文档 ID |
| event_start | string | 否 | — | 事件开始时间 |
| event_end | string | 否 | — | 事件结束时间 |
| dedupe_mode | string | 否 | `warn` | 相似记忆处理模式 |
| force | boolean | 否 | false | 强制写入（跳过提醒） |

典型返回：`{ "memoryId", "revision", "similarMemories"? }`

### mem_update — write
原位精炼更新记忆，保留 ID；支持 `expected_revision` 乐观锁（冲突返回 409）。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| memory_id | string | **是** | — | 记忆 ID |
| title | string | 否 | — | 新标题 |
| content | string | 否 | — | 新正文 |
| unit_type | string | 否 | — | 新类型 |
| importance | number | 否 | — | 新重要度 |
| labels | string[] | 否 | — | 新标签 |
| keywords | string[] | 否 | — | 新触发词 |
| status | string | 否 | — | 状态（如 pinned / archived） |
| event_start / event_end | string | 否 | — | 事件时间 |
| expected_revision | integer | 否 | — | 乐观锁：当前预期 revision |

典型返回：更新后的记忆对象（含新 `revision`）。

### mem_supersede — write
标记旧结论被新结论取代，自动建立 `evolves` 演进链。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| old_memory_id | string | **是** | — | 被取代的旧记忆 |
| new_memory_id | string | **是** | — | 新记忆（需已创建） |
| reason | string | 否 | — | 取代原因 |

### mem_history — read
获取记忆完整演进链（祖先 → 当前 → 后继版本）。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| memory_id | string | **是** | — | 记忆 ID |

### mem_relate — write
建立或更新两条记忆间的语义关系。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| source_memory_id | string | **是** | — | 源记忆 |
| target_memory_id | string | **是** | — | 目标记忆 |
| relation_type | string（`relates_to`/`supports`/`contradicts`/`depends_on`/`evolves`） | **是** | — | 关系类型 |
| strength | number | 否 | 0.8 | 关系强度 0-1 |
| reason | string | 否 | — | 建立原因 |

### mem_delete — write
永久删除记忆、FTS 索引、关系边与磁盘 .md 明文镜像。**调用前必须获得用户明确确认。**

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| memory_id | string | **是** | — | 记忆 ID |

典型返回：`{ "deleted": true, ... }`

### mem_thread_sync — write
幂等归档 / 增量同步外部工具对话线程，消息按 `external_msg_id` 去重。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| collection_id | string | **是** | — | 目标知识空间 |
| source | string | **是** | — | 来源工具标识（如 `alma` / `claude-code`） |
| external_thread_id | string | **是** | — | 外部会话 ID（幂等键） |
| messages | object[] | **是** | — | 消息数组；元素含 `role`（`user`/`assistant`/`system`/`tool`）、`content`，可选 `id`、`sent_at` |
| title | string | 否 | — | 线程标题 |
| summary | string | 否 | — | 线程摘要 |

典型返回：`{ "threadId", "syncedMessages", "duplicates", ... }`

### mem_thread_search — read
全文检索跨端归档对话片段（FTS5 BM25 高亮），可按空间或线程过滤。

| 参数 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| query | string | **是** | — | 检索词 |
| collection_id | string | 否 | — | 限定空间 |
| thread_id | string | 否 | — | 限定线程 |
| limit | integer | 否 | 10 | 返回条数 |

典型返回：`{ "hits": [{ "threadId", "messageId", "role", "content", "snippet", "score" }], ... }`

---

## MCP 端点协议细节

- `initialize` 返回 `Mcp-Session-Id` 响应头（`protocolVersion: 2025-03-26`，
  `serverInfo: { name: "meowkb-knowledge-base", version: "1.0.0" }`），
  后续请求建议回传该会话头。
- `GET /mcp` 返回 405（仅接受 POST）。
- `notifications/initialized` 返回 202；`ping` 返回空 result。
- 响应可能是 `application/json` 或 `text/event-stream`（SSE，`data:` 行承载
  JSON-RPC 响应）——`scripts/meowkb.py` 两种都兼容。
