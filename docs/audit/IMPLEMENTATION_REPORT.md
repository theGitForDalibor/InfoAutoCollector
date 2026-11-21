# InfoAutoCollector — 审计问题修复实施报告

- **项目路径**：`D:\myProject\InfoAutoCollector`
- **基准分支**：`main`（基准 commit `07ec5e3`）
- **实施状态**：已完成 Sprint 1–3 代码实施与全量验收测试（未部署服务器、未发送真实邮件、未推送 GitHub，等待独立代码审查）

---

## 1. 实际修复的问题

1. **Sprint 1 — Stage 2 数据完整性与概览一致性（P0）**
   - 修复了 `SemanticEditor.analyze_items()` 一次性打包长文本导致模型漏返回条目、并静默 `continue` 丢弃的问题。
   - 建立 Stage 1 输入 ID 集合与 Stage 2 输出 ID 集合的完整性校验，显式检测漏返回、未知 ID、重复 ID、非 dict/空 ID、空 `what_happened` 与结构异常。
   - 对缺失/失败条目实施有限次单条定向重试（不重复处理已成功条目），并在 `last_stage2_report` 中明确区分 `succeeded`、`retried_recovered`、`failed`、`filtered`。
   - 修复 `daily_overview` 生成逻辑：当发生分批、定向重试、分析失败、全失败或 `QualityGate` 拒绝条目时，强制基于最终保留条目重新生成概览（全失败时返回空概览并中止发送），彻底消除“概览提及但正文缺失”的不一致问题。

2. **Sprint 2 — 来源感知候选池分配与 GitHub Releases 同仓库去重（P1）**
   - 移除 `run.py` 中全局按 `(tier, -len(content))` 排序截断逻辑，新增 `core/pool.py` 实现来源感知两阶段候选池分配（`min_per_source` 保底配额 + `max_source_share`/`source_caps` 上限控制 + 余量动态轮询分配）。
   - 在 `channels/ai_engineering.py` 中新增 `_select_repo_releases()`，同一仓库在同一时间窗口内保留最新版本；较旧版本仅当标题或正文中包含安全公告/Breaking Change 关键词（`security`, `cve-`, `vulnerability`, `breaking change`, `critical`, `advisory`, `hotfix`）时保留，避免同仓库多版本挤占名额。
   - 调整 `profiles/global.json` 与 `profiles/ai.json`：`candidate_pool_size` 设为 `40`，`target_count` 设为 `8`，并配置 `pool_config`（如 `arXiv cs.AI/CL` 上限 `6`）。

3. **Sprint 3 — 信息源与网络访问修复（P1–P2）**
   - **新浪财经/国际**：核实旧 `feed.mix.sina.com.cn`（`lid=2510/2511`）接口返回 2024–2025 年历史旧文；在 `profiles/global.json` 中停用旧接口，并在 `channels/global_news.py` 中对仍启用该接口返回 0 条的情况显式标记 `unavailable_stale_upstream`；新增稳定的 `chinanews_world` 与 `chinanews_finance` RSS 源。
   - **Kyodo News**：将 `profiles/global.json` 中 `kyodo_news` 的 `use_proxy` 改为 `false`（直连），恢复稳定拉取（实测返回 21 条）。
   - **Hacker News**：修复 `channels/ai_engineering.py` 中长 `OR` 查询命中历史旧帖的问题，抽取 `build_hn_algolia_url()` 改用 `numericFilters=created_at_i>{cutoff},points>{min_points}` 严格限定时间范围，并结合 `_is_hn_ai_relevant()` 过滤工程讨论，同时区分“无新内容 (`[]`)”与“请求失败（向上抛出由 `source_health` 记为 `error`）”。
   - **Google AI Blog & 瞬态网络重试**：在 `core/net.py` 中为 `fetch_url()` 增加有限次瞬态网络重试（仅对 `URLError`、`TimeoutError`、`ssl.SSLError`、`IncompleteRead`、`ConnectionError` 重试，绝不对 `SSRFBlockedError`、`ValueError`、HTTP `4xx` 重试）。
   - **HuggingFace Blog 与代理模式 SSRF 安全边界**：更新 `core/net.py` 的 `validate_public_url(url, via_proxy=False)` 与 `_SafeRedirectHandler`：无论直连或代理模式，均严格校验 `http/https` scheme、阻断内部域名与非公网 IP 字面量、合法端口及每一跳重定向目标；直连模式强制要求本地 DNS 全部解析为公网 IP；代理模式显式记录本地 TUN/fake-ip（`198.18.0.0/15`、`2001::/32`）与代理端最终目标解析之间的信任边界，不再因本地 fake-ip 误杀 `huggingface.co`，同时继续阻断明确回环/私有 DNS 结果。

---

## 2. 修改涉及的文件

| 文件 | 变更摘要 |
|---|---|
| `core/llm.py` | Stage 2 分批处理、输入/输出 ID 完整性校验、单条定向重试、状态报告 `last_stage2_report`、`generate_overview()` |
| `core/pool.py` | 新增来源感知候选池分配器 `build_candidate_pool()` |
| `core/net.py` | 区分直连与代理的 `validate_public_url()` 安全边界、`_SafeRedirectHandler` 重定向跳数与协议校验、瞬态网络错误重试 |
| `run.py` | 接入 `build_candidate_pool()`、补充漏斗日志、Stage 2 全失败保护、QA 拒绝后自动重算 `daily_overview` |
| `channels/global_news.py` | 新增 `chinanews_world` / `chinanews_finance`、显式标记失效新浪源为 `unavailable_stale_upstream` |
| `channels/ai_engineering.py` | `_select_repo_releases()` 同仓库版本去重、修复 `build_hn_algolia_url()` 与 `_fetch_hn_ai()` |
| `profiles/global.json` | `candidate_pool_size=40`、`target_count=8`、`pool_config`、停用新浪源、启用中新网国际/财经、`kyodo_news` 改直连 |
| `profiles/ai.json` | `candidate_pool_size=40`、`target_count=8`、`pool_config`（限制 arXiv 上限 6）、更新 `focus_topics` |
| `tests/test_stage2_integrity.py` | 新增 Sprint 1 Stage 2 完整性与概览一致性测试（6 项） |
| `tests/test_pool_allocation.py` | 新增 Sprint 2 候选池分配与 GitHub Release 去重测试（4 项） |
| `tests/test_sources_sprint3.py` | 新增 Sprint 3 代理 SSRF 边界、瞬态重试与 Hacker News 修复测试（7 项） |

---

## 3. 关键设计决策及理由

1. **Stage 2 分批（默认 `batch_size=4`）+ 单条定向重试**：避免单次请求输出超长 JSON 触发模型遗漏或截断；仅重试缺失条目，不重复消耗已成功条目的 Token。
2. **概览与正文最终一致性校验**：在 `analyze_items()` 之后及 `QualityGate` 之后，只要保留条目集合相对单批原始输入发生变化，就调用 `generate_overview(passed)` 重新汇总，从根本上杜绝幽灵新闻。
3. **两阶段来源感知候选池**：第一轮保底 `min_per_source` 防止短摘要权威源（联合国新闻、官方博客）被长文本挤出；第二轮轮询动态分配防止低产量源浪费名额。
4. **保守代理 SSRF 边界**：明确不在代码中声称本地 DNS 等价于代理端最终校验；代理模式仍强制阻断非 `http/https`、内部域名、私有/回环 IP 字面量及恶意重定向，仅对 TUN/fake-ip 段（`198.18.0.0/15`、`2001::/32`）记录边界日志并交由本地受信任代理处理。

---

## 4. 测试结果

在服务器隔离临时目录 `/tmp/iac_sprint_test` 中执行了完整测试（测试后已清理临时目录，未触碰生产状态）：

1. **全量单元测试**：`python3 -m unittest discover -s tests -v`
   - 结果：**31 项全部通过**（`Ran 31 tests in 1.069s - OK`），覆盖：
     - `test_net_ssrf.py`（7 项：SSRF、重定向、gzip 炸弹）
     - `test_pipeline.py`（7 项：频道隔离、四态 SendJournal、dry-run 隔离、QA Gate、Stage-1 去重、Web UI 鉴权）
     - `test_stage2_integrity.py`（6 项：正常、漏一条重试恢复、全漏失败不泄漏原文、未知/重复 ID、JSON 异常、频道隔离）
     - `test_pool_allocation.py`（4 项：防长文本挤占、动态余量填充、跨源重复合并、GitHub 同仓库去重）
     - `test_sources_sprint3.py`（7 项：HTTP/HTTPS、私有 IPv4/IPv6/回环/保留字面量、代理 fake-ip 与 DNS 异常、恶意重定向、瞬态重试与 HTTP 404 不重试、HN 时间戳过滤与空/错误区分）
2. **隔离 Dry-run 全流程验收**：`python3 run.py --channel all --dry-run`
   - `global`：`status="dry_run_ok"`，`raw=141 -> deduped=139 -> pool=40`（`中新网国际: 8, 华尔街见闻: 8, 联合国新闻: 8, 中新网财经: 8, 共同社: 8`），`Stage 2` `8/8` 成功，`QA` `8/8` 通过。
   - `ai`：`status="dry_run_ok"`，`raw=50 -> deduped=48 -> pool=39`（9 个来源全部均衡入池，`GitHub Releases: 8, RSS Blogs: 14, Hacker News: 9, arXiv: 6`），`Stage 2` `8/8` 成功，`QA` 因 `max_per_source=4` 过滤 2 条 GitHub Releases 后保留 `6` 条，并自动重新生成与 6 条完全一致的概览。

---

## 5. 未解决的问题

1. **`deepmind_research` 偶发 SSL EOF**：本次 Dry-run 中 `deepmind_research` 出现 1 次 `SSL: UNEXPECTED_EOF_WHILE_READING`（经 `retries=1` 后仍失败），其余 7 个 AI 博客均正常（`google_ai_blog` 与 `huggingface_blog` 已成功恢复）。可在配置中为其开启/切换代理或增加 `retries=2`。
2. **Google AI Studio 503 瞬态波动**：日志显示 `gemini-3.1-flash-lite` 偶发 `HTTP 503 Service Unavailable`，现有指数退避重试 + `fallback_model`（`gemini-3.5-flash-lite`）已成功兜底完成运行，但耗时有所增加（约 4 分钟完成双频道）。

---

## 6. 兼容性与部署注意事项

- 所有既有 `.env` 变量、Profile 字段、`storage/<channel>/` 与 `output/<channel>/` 结构完全向后兼容，不会破坏现有生产状态。
- 本次改动**尚未部署到服务器 `/home/dev/InfoAutoCollector`**，也**尚未推送到 GitHub `origin/main`**；待独立代码审查通过后，再同步更新服务器与远程仓库即可。

---

## 7. Dry-run 邮件质量评价

- **全球综合新闻早报（8 条）**：覆盖美中俄深圳会晤（中新网国际）、伊朗浓缩铀表态（华尔街见闻）、日本修订“安保三文件”草案（中新网国际）、丹麦驱逐俄武官（中新网国际）、中新总理会谈（华尔街见闻）、数智经济词元体系（华尔街见闻）、国际金价与 COP31 气候大会（联合国新闻）等，多源均衡、无过时内容、有不确定性标注，概览与正文完全一致。
- **AI 与工程前沿日报（6 条）**：覆盖 Google AI Blog 工具检索、LangGraph 1.2.24、Spring AI v2.0.3、Arize Phoenix v22.0.0、OpenAI Python SDK v3.57.0（Live WebRTC）、Arize AI Eval 降本八大策略；QA 拒绝 2 条后自动重算概览，概览与正文 100% 一致，无静默丢条。
