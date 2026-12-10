---
name: meowkb
description: 喵喵知识库（MeowKB）跨会话记忆与个人知识库技能。触发场景：需要跨会话记忆、个人知识库检索与入库、新会话拉取 Context Bundle 启动上下文、对话线程归档与回溯、懒猫微服 Remote MCP 接入。支持知识库快搜 / SAG2 多跳深搜、记忆读写与演进、网页抓取入库。
---

# 喵喵知识库（MeowKB）

把 MeowKB 作为 Agent 的外部记忆与个人知识库：文档检索与精读溯源、网页入库、
个人长期记忆读写与演进、跨工具对话线程归档检索，全部通过懒猫微服上的
Remote MCP 端点（Streamable HTTP）完成。

## 端点形态

默认对接**懒猫微服 Remote MCP 地址**：

```text
https://meowkb.<your-box>.heiyu.space/mcp
```

- `<your-box>` 是你自己的懒猫微服盒子域名，**绝不使用他人的盒子域名**。
- 若用户已部署 MeowKB 实例，可直接从实例的 `/skill.md`（`/SKILL.md`、
  `/api/v1/skill.md` 同效）自动填充真实地址与 curl 示例。
- 鉴权：`Authorization: Bearer <YOUR_TOKEN>`。Token 在 Web UI「API 与 MCP」
  页面签发：`read` 只读检索，`write` 可写记忆与入库。
- 详细的客户端配置（Alma / Claude Code / Codex / Cursor / Cherry Studio）
  见 [references/lazycat-mcp-setup.md](references/lazycat-mcp-setup.md)。

若当前线程已挂载 MeowKB Remote MCP 工具，优先直接调用 MCP 工具；否则见
下文「Fallback Script」。

## First Move（会话启动注入）

在开始可能依赖以下任一内容的工作**之前**，调用 `mem_context_bundle`：

- 用户身份、进行中的项目范围、既定决策与偏好
- 最近的优先事项、待续任务、此前会话的结论

```json
{ "recent_days": 7, "max_chars": 4000 }
```

**何时跳过**：纯寒暄、与既有工作毫无交集的一次性问题（语法查询、常识问答）、
用户明确要求不带历史上下文时。不要为了走流程而拉取上下文。

拉取后只汇总**与当前任务相关**的条目，不要整段复述简报。

## Retrieval Routing（检索路由：记忆 + 文档 + 线程）

按"最小够用"原则选检索面，不要过度拉取。

### 1. 个人记忆

- `mem_search`：无向量混合检索（BM25 + 重要度 + 时效 + 关系扩散）。
  - `expand_relations`（默认 true）沿关系边扩散召回；`include_docs: true`
    一键联合检索知识库文档；`mode: "deep"` 在结果偏弱或概念型问题时使用；
    `unit_type` / `label` 仅在任务明确指向时添加。
- `mem_get`：读取单条记忆全文、当前 revision 与 1-hop 关系；强结论前先看原文。
- 用户问的是**历史对话**时，走 `mem_thread_search`（见第 3 步）。

### 2. 知识库文档（渐进式有界精读）

严格按「先目录、后分段」推进，**不要一次拉全篇**：

1. `kb_search`（`mode: "quick"` 中文 BM25 快搜起步；需要多跳推理、跨文档
   拼证据时才用 `mode: "sag2"`）→ 得到 docId、面包屑、高亮片段。
2. `kb_get_toc`（docId）→ PageIndex 目录树，定位目标章节。
3. `kb_read_section`（docId + section_id 或 page_start/page_end）→ 只读命中
   章节；`include_images: true` 仅在确实需要看图时使用。

**有界读约束**：每个问题至多 2-3 次 `kb_read_section`；结果为空或报错时，
**直接汇报证据缺口并停止**，不要翻页重试、不要放大 top_k 死循环。除非用户
明确要求新的范围，一次问答不重复扫全库。

### 3. 对话线程

- `mem_thread_search`：FTS5 全文检索跨端归档的对话片段，可按
  `collection_id` / `thread_id` 过滤。用户引用"之前聊过 / 上次会话"时使用。

## Distill & Evolve Memories（沉淀与演进记忆）

### 何时沉淀

会话产生了**耐久知识**才写：决策及理由、用户偏好、排障结论、非显性流程、
后续会话需要的计划、项目事实。用户明确说"记住这个"时必须写。

### 何时跳过

寒暄与客套、临时代码改动与会被推翻的中间状态、文档可查的通用知识、
一次性问答。

### 写入流程（先去重，再选操作）

1. **先 `mem_search` 去重**——用与现有记忆相近的措辞查一次。
2. 命中同概念 →
   - 细节要修正但记忆仍成立：`mem_update`（带 `expected_revision` 乐观锁，
     409 冲突时先 `mem_get` 取最新 revision 再改）。
   - 结论已被推翻、演进为新结论：`mem_add` 新条目 → `mem_supersede`
     （old_memory_id + new_memory_id + reason，自动建立 evolves 演进链）。
   - 与其他记忆有语义关联：`mem_relate`（`relation_type` ∈
     `relates_to` / `supports` / `contradicts` / `depends_on` / `evolves`）。
3. 全新事实 → `mem_add`。

### unit_type 与 importance

`unit_type` 枚举（与后端一致）：`fact` / `decision` / `preference` /
`plan` / `procedure` / `event` / `insight`（默认 `fact`）。

importance 刻度：

- `0.8-0.9`：重大决策、关键流程、突破性结论
- `0.5-0.7`：有用模式、约定、次级决策（默认 0.6）
- `0.3-0.4`：次要备注、偏好观察
- `1.0`：罕见，仅用于关键纠错或枢轴选择

写 `mem_add` 时填 6-12 个 `keywords`（口语同义词、别名、英文缩写、提问
触发词）——MeowKB 无向量索引，keywords 直接决定中文 BM25 召回率。

删除（`mem_delete` / `kb_delete_doc`）**必须先向用户确认**，只在用户明确
表达删除意图时执行。

## Ingest & Archive（入库与线程归档）

- `kb_add_text`：长文本 / Markdown 入库（`collection_id` + `content` 必填，
  默认同步等解析完成；可用 `tags`、`source_uri` 标注来源）。
- `kb_ingest_url`：经喵喵搜索抓取网页 / 公众号 / GitHub / 知乎入库（异步，
  返回 jobId）；用 `kb_get_job_status` 轮询进度，完成后 `kb_get_toc` 验证。
- `mem_thread_sync`：**幂等**归档对话线程（按 `external_thread_id` +
  `external_msg_id` 去重，重复调用不产生重复消息）。重要任务收尾时归档当前
  会话，消息元素含 `role`（user/assistant/system/tool）与 `content`。

## Fallback Script（无 MCP 暴露时的命令行回退）

当前 Agent 线程**没有挂载** MeowKB Remote MCP 工具时，用随 Skill 附带的
零依赖 CLI 直接连接懒猫微服 `/mcp` 端点完成所有操作：

```bash
# 首次：保存连接（写入 ~/.meowkb/config.json，权限 0600，自动探活）
python3 <skill-dir>/scripts/meowkb.py connect --url "https://meowkb.<your-box>.heiyu.space" --token <YOUR_TOKEN> --collection <COL_ID>

# 会话启动上下文
python3 <skill-dir>/scripts/meowkb.py context --json

# 记忆检索 / 读取 / 写入 / 更新 / 关联 / 演进 / 历史
python3 <skill-dir>/scripts/meowkb.py m-search "<query>" --json
python3 <skill-dir>/scripts/meowkb.py m-get <memory_id> --json
python3 <skill-dir>/scripts/meowkb.py m-add "<content>" -t "<title>" --unit-type decision --importance 0.8 --json
python3 <skill-dir>/scripts/meowkb.py m-update <memory_id> --content "<新内容>" --expected-revision <N> --json
python3 <skill-dir>/scripts/meowkb.py m-relate <src_id> <tgt_id> --relation-type supports --json
python3 <skill-dir>/scripts/meowkb.py m-supersede <old_id> <new_id> --reason "<原因>" --json
python3 <skill-dir>/scripts/meowkb.py m-history <memory_id> --json

# 知识库检索与渐进精读
python3 <skill-dir>/scripts/meowkb.py kb-search "<query>" --mode quick --json
python3 <skill-dir>/scripts/meowkb.py kb-toc <doc_id> --json
python3 <skill-dir>/scripts/meowkb.py kb-read <doc_id> --section-id <sid> --json

# 入库 / 任务 / 空间 / 线程
python3 <skill-dir>/scripts/meowkb.py kb-add-text -f note.md --title "<标题>" --json
python3 <skill-dir>/scripts/meowkb.py kb-ingest-url "https://..." --json
python3 <skill-dir>/scripts/meowkb.py kb-job <job_id> --json
python3 <skill-dir>/scripts/meowkb.py kb-collections --json
python3 <skill-dir>/scripts/meowkb.py t-sync --source alma --thread-id <id> -f messages.json --json
python3 <skill-dir>/scripts/meowkb.py t-search "<query>" --json
```

CLI 行为规范与 MCP 相同：`--json` 输出结构化结果；永不打印明文 Token；
连接失败或工具报错时如实汇报，不要无谓重试。若 MCP 工具与 CLI 均不可用，
说明阻塞点并请用户执行一步具体的启用操作（如 `connect` 或配置 Remote MCP）。

## Response Contract（来源标注）

回答引用了记忆或文档时，在结论附近简短附一行来源：

- `Source: mem_context_bundle`（启动上下文支撑）
- `Source: mem_search + mem_get`
- `Source: kb_search + kb_read_section`
- `Source: mem_thread_search`
- `Source: meowkb CLI`

检索无结果时明确说"未找到相关记忆/文档"，并指出查过的关键词与范围。

## 参考资料

- [懒猫微服 MCP 接入指南](references/lazycat-mcp-setup.md)
- [20 个 MCP 工具完整清单](references/mcp-tools.md)
- [联合检索与记忆演进最佳实践](references/workflows.md)
- 开源仓库：<https://github.com/dnwwdwd/meowkb-skill>
