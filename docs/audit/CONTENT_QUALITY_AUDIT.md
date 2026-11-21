# InfoAutoCollector — 第一轮内容质量与信息源专项审计报告

- **审计对象**：`InfoAutoCollector`（`main` 分支，最新提交 `07ec5e3`）
- **审计范围**：真实邮件产出（`output/*/sent/`）、原始采集快照（`storage/*/raw_snapshots/`）、运行日志（`logs/briefing.log`）、Profile 与 Prompt（`profiles/*.json`、`prompts/*.txt`）、采集与筛选核心代码（`channels/*.py`、`core/*.py`、`run.py`）
- **审计性质**：纯只读审计（未修改任何代码、配置、Prompt、服务器状态或生产数据）

---

## 1. 审计结论

### 1.1 整体评价
`InfoAutoCollector` 的底层工程架构（频道隔离、四态 `SendJournal` 崩溃恢复、SSRF 防护、解压上限、Web UI 鉴权）**稳健可靠**，但在**内容供给、候选池排序截断、Stage 2 LLM 输出完整性、信息源有效性**四个环节存在明显瓶颈，直接导致“**采集几十条，最终只发 3~4 条**”，且出现**概览提及但正文丢失**的严重编辑一致性缺陷。

### 1.2 最重要的 5 个发现
1. **Stage 2 静默丢弃已入选条目（最严重内容损失）**：在 `ai` 频道 `2026-11-21` 实发邮件中，`daily_overview` 明确提及 *Langfuse* 与 *OpenAI 模型蒸馏防御*，但正文仅输出 3 条（`Spring AI`、`Arize AI`、`ROGUE-AI`），*Langfuse* 与 *OpenAI* 凭空消失。根因是 `core/llm.py` 中 `analyze_items()` 对 Stage 2 模型漏返回或 `id` 未对齐的条目执行 `if not row: continue` 静默跳过，且无任何警告日志。
2. **三个“零结果”信息源并非解析故障，而是上游接口/查询参数失效**：
   - `sina_finance`（`lid=2510`）与 `sina_world`（`lid=2511`）HTTP 200 正常，但返回的是 **2024–2025 年历史旧文**，被 `window_hours=36` 100% 过滤为 0；
   - `hacker_news` Algolia 查询串中的长 `OR` 语法只匹配到 **2026-06-26** 的旧帖，被 `window_hours=48` 100% 过滤为 0。
3. **固定 `candidate_pool_size=30` + `(tier, -len(content))` 排序造成严重“长文本偏科”**：
   - `global` 频道采集 70 条（华尔街见闻 60 + 联合国新闻 10），截断前 30 条后**联合国新闻仅剩 2 条**，8 条被直接丢弃；
   - `ai` 频道去重后 35 条，截断前 30 条时仅凭摘要长度就把 5 条 GitHub Release / 短博客挤出 Stage 1。
4. **全球频道信源单一化严重，且 `wscn_global` 存在大量国内消费/个股噪音**：受新浪两源失效 + 共同社代理 SSL 失败 + 30 条截断影响，最终入选 5 条（QA 因 `max_per_source=4` 拒绝第 5 条）**全部来自华尔街见闻**；而 `wscn_global` 60 条中混杂大量非全球宏观内容（如《GTA6》带动 PS5 涨价、享界 V8 交付等）。
5. **代理配置错配与 SSRF 校验冲突**：`kyodo_news` 配置 `use_proxy: true` 导致代理链路 `SSL: UNEXPECTED_EOF_WHILE_READING`，而服务器**直连即可正常返回**；`huggingface_blog` 走代理时本地 DNS 解析出保留 IPv6 `2001::6ca0:a63d`，触发 `core/net.py` 的 SSRF 拦截。

---

## 2. 两封邮件质量评价

> **样本说明**：`InfoAutoCollector` 刚部署上线，目前仅存在 **1 次**真实生产发送记录（`2026-11-21`），`drafts/` 目录为空（因生产发送直接归档至 `sent/`）。以下评价基于该次完整快照与实发 HTML。

### 2.1 全球综合新闻早报（`sent_2026-11-21_20261121_165423.html`）
- **实际输出**：4 条（目标 10 条），分类为 `宏观金融 (2)`、`国际外交 (1)`、`地缘政治 (1)`，**4 条 100% 来自华尔街见闻**。
- **优点**：
  - 4 条选题本身质量较高（MSCI 新兴市场跌入熊市、现货黄金回撤超 37%、美伊柏林斡旋、伊朗称击落美军无人机），符合宏观金融与地缘重点；
  - 结构完整（核心事实 / 背景动因 / 影响评估 / 后续关注 / 不确定性），其中无人机事件主动标注了「美方尚未发表官方声明，仅为伊方单方面口径」，具备较好的事实克制度。
- **不足**：
  - **来源极度单一**：`联合国新闻`（如 COP31 闭幕谈判、约旦河西岸局势、乌克兰危机）无一条入选，日本/亚太与欧洲视角完全缺失；
  - **信息覆盖不足**：全球重要经济体政策、中日关系、国际科技产业重大动向当天为空白，4 条体量偏单薄；
  - **触发不完整告警横幅**：因 `kyodo_news` 报错且未到达截止时间，邮件顶部显示了黄色告警条。

### 2.2 AI 与工程前沿日报（`sent_2026-11-21_20261121_165457.html`）
- **实际输出**：3 条（目标 10 条），分别为 `Spring AI v2.1.0`（框架发布）、`Arize AI: 8 ways to reduce eval costs`（工程讨论）、`ROGUE-AI`（arXiv 安全审计论文）。
- **优点**：
  - 选题克制，成功过滤了 `langchain-openai` / `openai-python` 等小版本补丁，保留了有 MCP 与会话记忆价值的 `Spring AI v2.1.0` 与高工程价值的 Eval 降本指南；
  - 内容能解释技术痛点、工程影响与后续验证点，而非机械翻译。
- **不足**：
  - **严重编辑不一致（概览与正文脱节）**：`今日概览` 中明确提到 *Langfuse 深度集成 MCP 协议* 与 *OpenAI 针对模型蒸馏防御*，但正文中这两条全部缺失；
  - **关键领域覆盖断档**：当期快照中明明抓到了 `OpenAI Blog (Combatting adversarial distillation)`、`langfuse v4.83.0`、`arize-phoenix v22.0.0`、`anthropic-sdk-python v2.12.0`、`crewAI 1.15.44`，却因 Stage 2 丢失与截断，最终仅发出 3 条；Coding Agent（Claude Code / Cursor / Codex / Aider 等）与国内 AI 工程生态缺少专门信源。

---

## 3. 信息源健康矩阵（基于 `2026-11-21` 实测与只读探针）

### 3.1 全球频道（`global`）
| 信息源 | 请求状态 | 原始获取 | 过滤/截断后入池 | 最终入选 | 真实根因分类 | 建议 |
|---|---|---|---|---|---|---|
| `wscn_global` | 成功 | 60 | 28（入 `pool30`） | **4**（第5条被QA拒） | 正常；但内容混杂国内公司/消费噪音 | 增加宏观/国际关键词预筛或提高信息源配额上限前先分流 |
| `un_news` | 成功 | 10 | 2（入 `pool30`） | **0** | 8 条在排序截断中被华尔街见闻挤出；2 条被 Stage 1 淘汰 | 改为按信源配额/轮询入池，避免短摘要 RSS 被长快讯挤出 |
| `sina_finance` | 成功 (HTTP 200) | 0 | 0 | **0** | **接口返回 2024–2025 历史旧文**，100% 被 `window_hours=36` 过滤 | **废弃/替换该 `lid=2510` 接口** |
| `sina_world` | 成功 (HTTP 200) | 0 | 0 | **0** | **接口返回 2025 年旧文**，100% 被 `window_hours=36` 过滤 | **废弃/替换该 `lid=2511` 接口** |
| `kyodo_news` | 失败 (SSL EOF) | 0 | 0 | **0** | **代理配置错配**：配了 `use_proxy=true` 触发代理 SSL EOF；**直连可正常获取 13.4KB** | 将 `kyodo_news` 改为 `use_proxy: false` |

### 3.2 AI 频道（`ai`）
| 信息源 | 请求状态 | 原始获取 | 过滤/截断后入池 | 最终入选 | 真实根因分类 | 建议 |
|---|---|---|---|---|---|---|
| `github_releases` | 成功 | 14 | 8（入 `pool30`） | **1** | 多个重要 Release 在 Stage 2 被静默丢弃（如 `langfuse v4.83.0`）或被截断 | 合并同仓库多版本（如 `v2.1.0` 与 `v2.0.3` 只取最新），修复 Stage 2 丢条 |
| `rss_blogs` - OpenAI / Arize / Simon / Spring | 成功 | 13 | 12（入 `pool30`） | **1** | `OpenAI Blog` 入选 Stage 1 但疑似在 Stage 2 被丢弃；`Spring Releases` 摘要 `len=0` | 检查 Atom `<summary>/<content>` 提取，修复 `Spring Releases` 与 GitHub 重复 |
| `rss_blogs` - `google_ai_blog` | 失败 (SSL EOF) | 0 | 0 | **0** | 直连本次探针成功 (`30KB`)，运行时偶发 TLS EOF（配了代理反而更易 EOF） | 为 `fetch_text` 增加 1–2 次瞬态 SSL/网络重试 |
| `rss_blogs` - `huggingface_blog` | 被本地拦截 | 0 | 0 | **0** | 代理模式下本机 DNS 返回保留 IPv6 `2001::6ca0:a63d`，触发 SSRF 拦截 | 当 `use_proxy=true` 时由代理端解析域名，本地跳过对伪造/保留 DNS 结果的拦截（保留 URL 字面量内网拦截） |
| `rss_blogs` - DeepMind / Weaviate | 成功 | 0 | 0 | **0** | 成功获取并解析，但 48h 窗口内无新文章 | 正常 |
| `hacker_news` | 成功 (HTTP 200) | 0 | 0 | **0** | **查询语法问题**：长 `OR` 查询在 Algolia 仅命中 `2026-06-26` 旧帖，100% 被 48h 过滤 | 改用 Algolia `numericFilters=created_at_i>...` + `tags=story` 按热度/分数抓取 AI 讨论 |
| `arxiv` (`cs.AI/CL`) | 成功 | 15 | 10（入 `pool30`） | **1** | 正常，但纯 `900` 字符截断占据过多 `pool30` 席位 | 限制单篇或 `arxiv` 入池上限（如最多 4–5 篇入 Stage 1） |

---

## 4. 筛选链路分析（逐阶段追踪）

结合 `run.py` 源码、`raw_snapshots` 与最终 `sent/*.html` 实测流转：

### 4.1 全球频道（`global`）
```
采集(70: WSCN 60, UN 10)
  └─> filter_unseen(70)
  └─> dedup(70, 无跨源重复)
  └─> sort(tier, -len) + [:30] ──> 丢弃 40 条（含 8 条 UN News、32 条较短 WSCN）
  └─> Stage 1 语义筛选 ──> 仅返回 ~5 条（淘汰 ~25 条）
  └─> FullTextFetcher ──> 抓取 5 条正文
  └─> Stage 2 深度研判 ──> 输出 5 条
  └─> QualityGate ──> 拒绝 1 条（大概率因 max_per_source=4 且无 quota_override_reason）
  └─> 最终发送：4 条（全部为华尔街见闻）
```

### 4.2 AI 频道（`ai`）
```
采集(42: GitHub 14, RSS 13, arXiv 15)
  └─> filter_unseen(42)
  └─> dedup(35, 合并 7 条相似/同URL条目，如 Spring AI Release 与 Blog)
  └─> sort(tier, -len) + [:30] ──> 丢弃 5 条
  └─> Stage 1 语义筛选 ──> 选出 >=5 条（已知含 Spring AI, Arize AI, ROGUE-AI, OpenAI, Langfuse）
  └─> FullTextFetcher ──> 抓取正文
  └─> Stage 2 深度研判 ──> 仅返回 3 条 items，却在 daily_overview 总结了 5 条！
  └─> QualityGate ──> 通过 3/3
  └─> 最终发送：3 条
```

### 4.3 观测指标缺失说明
目前 `logs/briefing.log` **未记录各阶段条数漏斗**（`dedup` 后、`pool` 截断后、`Stage 1` 选中数、`Stage 2` 返回数与被丢弃 ID、`QA` 拒绝明细仅在 stdout JSON 输出而未持久化进日志），建议下一阶段补充结构化阶段日志。

---

## 5. Profile 与 Prompt 审计

### 5.1 `profiles/global.json` & `profiles/ai.json`
1. **`window_hours`（global=36h, ai=48h）**：合理，无需放宽。
2. **`target_count=10` & `candidate_pool_size=30`**：`target_count=10` 偏高（尤其在部分信源 0 条时），`5–8` 条高密度精选更符合“宁缺毋滥”；而 `candidate_pool_size=30` 在 `global` 频道过小且排序仅按内容长度，导致长内容单源垄断候选池。
3. **`soft_caps.max_per_source=4`**：在当前有效信源不足时，直接把第 5 条高质量华尔街见闻新闻拦在门外（因为 Stage 1 未填写 `quota_override_reason`），导致邮件缩水为 4 条。
4. **`focus_topics`**：
   - `global.json` 缺少“中日与亚太地缘/经贸”显式权重；
   - `ai.json` 覆盖了 Agent/推理/评测，但未显式纳入 **Coding Agent**、**RAG 架构实践** 与 **基础模型能力评测**。

### 5.2 `prompts/*.txt`
1. **Stage 1 与 Stage 2 职责区分清晰**：两频道各自有独立筛选标准与工程/宏观话语体系，未出现照搬模板。
2. **核心缺陷在 Stage 2 批量输出稳定性**：
   - Prompt 要求一次性为所有入选条目生成包含 7 个字段（`what_happened`, `background_cause`, `impact_analysis`, `future_watch`, `key_facts`, `uncertainty_note`）的 JSON，且 `max_tokens=4096`；当 Stage 1 选出 6–8 条时，`gemini-3.1-flash-lite` 容易遗漏部分 `items` 或输出未覆盖全集，而代码端又静默 `continue` 丢弃。
   - `Stage 1` Prompt 对 `target_count` 缺乏下限引导，且未要求在单一信源占主导时主动填写 `quota_override_reason`，导致被 QA 误杀。

---

## 6. 问题分级

- **P0（数据丢失与可靠性问题）**
  - **P0-1**：`core/llm.py` Stage 2 静默丢弃漏返回的条目，导致 `daily_overview` 与正文条目自相矛盾（已实锤丢失 OpenAI / Langfuse）。
- **P1（严重影响内容质量与信息覆盖）**
  - **P1-1**：`sina_finance`、`sina_world` 接口返回 2024–2025 历史数据，实质失效。
  - **P1-2**：`hacker_news` Algolia 查询语法失效，导致工程社区讨论长期为 0。
  - **P1-3**：`candidate_pool_size=30` 按内容长度排序截断，严重挤占短摘要权威信源（联合国新闻、官方博客、短 Release）。
  - **P1-4**：`kyodo_news` 代理配置错误与 `huggingface_blog` 代理 DNS 触发 SSRF 误拦截。
  - **P1-5**：全球频道缺少权威国际/亚太信源，且 `wscn_global` 未过滤国内消费/个股杂讯。
- **P2（体验、可观测性与效率优化）**
  - **P2-1**：缺少各阶段漏斗观测日志（无法在 `briefing.log` 追溯每步丢弃原因）。
  - **P2-2**：`Spring Releases` Atom 正文提取为空、同仓库多版本（`v2.1.0` + `v2.0.3`）未合并。
  - **P2-3**：瞬态 `SSL UNEXPECTED_EOF_WHILE_READING` 缺少 1–2 次网络重试。
- **P3（长期演进建议）**
  - **P3-1**：引入按信源类别/质量分的动态配额池与跨源事件级聚合（多来源报道同一事件时自动合并证据）。

---

## 7. 优化建议

1. **修复 Stage 2 丢条与不一致问题（P0）**
   - **方向**：Stage 2 改为按批（每批最多 3–4 条）或逐条并发/串行调用，或校验返回 `id` 集合完整性，对缺失条目单独补全；同时在 `daily_overview` 生成前确保只基于最终保留条目汇总，并记录丢失告警日志。
   - **预期收益**：彻底消除“概览有、正文无”和无故丢条问题，AI/全球日报可稳定输出 6–8 条高质量内容。
   - **风险**：多批调用会略微增加 5–10 秒耗时，仍在可接受范围。
2. **修复失效信源与代理/SSRF 策略（P1）**
   - **方向**：
     - 替换新浪两个失效接口（改为可用的财经/国际 RSS 或如财新/BBC中文/路透/NHK/CNA 等权威源）；
     - 修复 `hacker_news` 为 `numericFilters=created_at_i>...` + 高分过滤（如 `points>=30`）；
     - `kyodo_news` 改为 `use_proxy: false`；`core/net.py` 为 `fetch_text` 增加瞬态 SSL 重试，并在 `use_proxy=True` 时避免本机伪造 DNS IPv6 误触发 SSRF 拦截；
     - 补充 Coding Agent / AI 基础设施信源（如 Anthropic Blog、Cloudflare AI、LangChain Blog、Vercel AI 等）。
   - **预期收益**：恢复多源健康供给，消除长期 0 条与假性报错。
3. **重构候选池配额入池逻辑（P1）**
   - **方向**：在进入 Stage 1 前，按信源分层配额抽取（例如每个活跃信源至少保留配额进入 `pool=45`），而非全局按字符长度粗暴截断前 30 条；GitHub Releases 对同一仓库只保留最新一个非 prerelease 版本。
   - **预期收益**：联合国新闻、官方短博客不会被长文本快讯或 15 篇 arXiv 挤出候选池。
4. **增强漏斗可观测性与调整目标条数（P2）**
   - **方向**：在 `run.py` 中将 `raw -> dedup -> pool -> stage1 -> stage2 -> qa` 各步计数与拒绝原因写入 `briefing.log`；将 `target_count` 调整为 `6–8`（宁缺毋滥）。

---

## 8. 下一阶段实施计划

- **必须做（Must Do，P0–P1 核心修复）**
  1. 修复 `core/llm.py` Stage 2 分批/完整性校验与概览一致性，杜绝静默丢条。
  2. 修复 `kyodo_news` 代理配置、`google_ai_blog` 瞬态 SSL 重试、`huggingface_blog` 代理 DNS 与 SSRF 兼容。
  3. 修复 `hacker_news` 查询过滤逻辑；下线或替换失效的 `sina_finance` / `sina_world` 接口，并补充 2–3 个高信噪比国际/宏观信源。
  4. 优化候选池入池算法（按信源配额均衡入池 + 同仓库多版本去重），适当放宽 `candidate_pool_size` 至 `40–45`。
- **建议做（Should Do，P2 质量提升）**
  5. 在 `briefing.log` 增加全链路漏斗计数与 QA 拒绝明细日志。
  6. 调整 `target_count` 为 `6–8`，微调 Stage 1 Prompt 对低价值国内消费资讯的排除规则。
  7. 修复 `Spring Releases` Atom 正文提取。
- **暂缓做（Defer，P3 演进）**
  8. 复杂信源动态评分体系与数据库化存储（当前 JSON 足够轻量稳定）。
