# 联合检索、线程同步与记忆演进最佳实践

本文给出三类高频工作流的具体打法：记忆 + 文档联合检索、跨工具线程同步、
记忆去重 / 修订 / 演进。所有操作默认已配置好 Remote MCP 或 CLI 连接
（见 [lazycat-mcp-setup.md](lazycat-mcp-setup.md)）。

## 一、联合检索（记忆 + 文档 + 线程）

### 决策类问题："我们当时为什么选 X？"

1. `mem_context_bundle`（会话开局已拉取则跳过）确认既定决策。
2. `mem_search` `query="选择 X 的原因"` —— 命中决策类记忆直接引用。
3. 若记忆只有结论缺细节：`include_docs: true` 联合检索文档，或对命中的
   docId 走 `kb_get_toc` → `kb_read_section` 精读当时依据的章节。
4. 用户问"上次怎么聊的"：补一次 `mem_thread_search`。
5. 回答附来源行，如 `Source: mem_search + mem_get + kb_read_section`。

### 事实核查类问题："这份文档里 X 是怎么说的？"

1. `kb_search` `mode: "quick"` 起步；片段已能回答就到此为止。
2. 需要跨章节拼证据或多跳推理（"A 和 B 的关系"）→ `mode: "sag2"`。
3. 只精读命中章节：`kb_get_toc` 定位 → `kb_read_section`。**不要一次拉全篇**。
4. 检索为空 / 报错 → 汇报证据缺口（查了什么词、什么范围），停止，不死循环。

### 排障类问题："这个问题以前见过吗？"

1. `mem_search` `query="<报错关键词 / 症状>"`（keywords 建过的记忆召回率高）。
2. 命中 `procedure` / `insight` 类记忆 → `mem_get` 看全文与 1-hop 关系。
3. 相关文档入库过 → `mem_search` 的文档联动结果或 `kb_search` 补充。
4. 解决后**回写**：见下文「记忆演进」。

### 检索面选择速查

| 信号 | 首选检索面 |
| --- | --- |
| 用户引用既有决策 / 偏好 / "以前的做法" | `mem_search`（→ `mem_get`） |
| 引用具体文档 / 报错原文 / "文档里写的" | `kb_search` → `kb_get_toc` → `kb_read_section` |
| 引用历史对话 / "上次聊过" | `mem_thread_search` |
| 宽泛问题、两边都可能 | `mem_search` + `include_docs: true` 一把梭 |

## 二、线程同步与归档（mem_thread_sync）

### 幂等归档模式

- `external_thread_id` 用稳定的会话 ID（Alma/Claude Code 的 session id），
  **不要**用时间戳等每次变化的值——它是幂等键。
- 消息 `id` 用消息在会话里的稳定编号（如 `m1`、`m2`），重复同步时按
  `external_msg_id` 去重，不会写重。
- 增量同步：会话进行中只追加新消息再调一次 `mem_thread_sync` 即可，
  旧消息自动去重跳过。

```json
{
  "collection_id": "col_mem",
  "source": "alma",
  "external_thread_id": "session-2026-12-10-abc",
  "title": "记忆层方案评审",
  "summary": "确定 SQLite WAL + FTS5，不引入向量库",
  "messages": [
    { "id": "m1", "role": "user", "content": "……" },
    { "id": "m2", "role": "assistant", "content": "……" }
  ]
}
```

### 何时归档

- 完成一次实质性任务（排障、方案评审、长调研）后收尾归档一次。
- 纯寒暄、被推翻的中间讨论不归档。
- 归档前把值得长期保留的结论**同时**沉淀为独立记忆（线程是档案，
  记忆是索引——`mem_thread_search` 召回弱于 `mem_search`）。

## 三、记忆去重 / 修订 / 演进

### 写入前去重（强制）

任何 `mem_add` 前先 `mem_search`（用与现有记忆相近的措辞）：

| 情形 | 操作 |
| --- | --- |
| 无相似记忆 | `mem_add`（填好 `unit_type`、`importance`、6-12 个 `keywords`） |
| 同一事实，细节需修正 | `mem_update` + `expected_revision` |
| 结论被推翻 / 升级 | `mem_add` 新条目 → `mem_supersede`（旧→新，附 reason） |
| 需要表达关联 | `mem_relate` |

### 乐观锁修订流程

1. `mem_get <memory_id>` → 记下当前 `revision`。
2. `mem_update` 带 `expected_revision=<revision>`。
3. 若返回 409：说明并发修改，重新 `mem_get` 取最新 revision 与内容，
   合并后再提交。**不要**盲目覆盖重试。

### 演进链示例

```text
mem_search "内存泄漏排查"           → 命中 mem-01（旧结论：缓存导致）
mem_add   新结论（新证据）           → 返回 mem-42
mem_supersede old=mem-01 new=mem-42 reason="定位到真实原因是监听器未注销"
mem_relate   source=mem-42 target=mem-07 relation_type=supports
mem_history  mem-42                 → 完整演进链
```

演进后旧记忆不再出现在默认检索（除非 `include_history: true`），
但保留可追溯链路。

### 删除纪律

- `mem_delete` / `kb_delete_doc` 是不可逆操作，**必须先向用户确认目标 ID
  与内容**，得到明确同意后执行。
- 优先用 `mem_supersede` / `mem_update`（`status: "archived"`）代替删除。

## 四、关键词（keywords）写入规范

MeowKB 无向量索引，中文召回完全依赖 BM25 + keywords：

- 每条记忆填 6-12 个触发词：口语同义词、别名、英文缩写、提问时的措辞。
- 示例：记录「588710 半导体ETF」→ `["芯片", "持仓", "基金", "行情", "半导体"]`。
- `mem_update` 可随时补充 keywords；召回不佳时第一时间补词而不是重写记忆。
