# InfoAutoCollector — Sprint 1~3 独立代码审查材料包

> 本材料包为只读审查准备，**不包含自我审批或“审查通过”结论**，请独立审查人基于实际源码、`git diff` 与测试/Dry-run 实测证据独立评判。

---

## 1. Git 基线与工作区状态

- **项目路径**：`D:\myProject\InfoAutoCollector`
- **当前分支**：`main`
- **实施前基线 Commit（HEAD）**：`07ec5e350acd9829a46dcb5aefeb14d695861e05`（`feat: add UI_AUTH_TOKEN authentication for Web UI`）
- **当前提交状态**：Sprint 1~3 所有修改均位于工作区（未创建新 commit，未推送 GitHub，未部署服务器）
- **完整 Git Diff 文件**：[`docs/audit/sprint1_3.diff`](file:///D:/myProject/InfoAutoCollector/docs/audit/sprint1_3.diff)（相对于 `07ec5e35` 的完整变更）

### 1.1 Git Diff 统计（`git diff --stat`）
- `channels/ai_engineering.py` | 89 行变更
- `channels/global_news.py` | 40 行变更
- `core/llm.py` | 307 行变更
- `core/net.py` | 137 行变更
- `profiles/ai.json` | 17 行变更
- `profiles/global.json` | 37 行变更
- `run.py` | 29 行变更
- 合计：7 个已跟踪文件修改（`547 insertions(+), 109 deletions(-)`）

### 1.2 所有新增文件（未跟踪）
- 核心模块：`core/pool.py`（来源感知候选池分配器）
- 测试文件：
  - `tests/test_stage2_integrity.py`（Sprint 1 Stage 2 完整性与概览一致性测试）
  - `tests/test_pool_allocation.py`（Sprint 2 候选池与 GitHub Releases 去重测试）
  - `tests/test_sources_sprint3.py`（Sprint 3 代理 SSRF 边界、瞬态重试与 HN 修复测试）
- 审计与交付文档：`docs/audit/CONTENT_QUALITY_AUDIT.md`、`docs/audit/IMPLEMENTATION_REPORT.md`、`docs/audit/INDEPENDENT_REVIEW_PACKAGE.md`、`docs/audit/sprint1_3.diff`

### 1.3 文件修改目的清单
| 文件 | 修改目的 |
|---|---|
| `core/llm.py` | Stage 2 分批分析（`batch_size=4`）、ID 完整性校验、缺失条目单条定向重试、`last_stage2_report` 状态追踪、`generate_overview()` 概览重算 |
| `core/pool.py` | 新增 `build_candidate_pool()`，替代长文本偏科截断，实现保底配额 + 占比上限 + 动态轮询填充 |
| `core/net.py` | 区分直连 (`via_proxy=False`) 与代理 (`via_proxy=True`) SSRF 安全边界、`_SafeRedirectHandler` 跳数上限、瞬态网络错误重试 |
| `run.py` | 接入 `build_candidate_pool()`、记录漏斗日志、Stage 2 全空返回中止保护、QA 拒绝后自动重算 `daily_overview` |
| `channels/global_news.py` | 接入 `chinanews_world` / `chinanews_finance` RSS；对旧 `sina_finance`/`sina_world` 显式标记 `unavailable_stale_upstream` |
| `channels/ai_engineering.py` | 新增 `_select_repo_releases()` 同仓库版本去重；修复 `build_hn_algolia_url()` 时间戳过滤与 `_fetch_hn_ai()` 关键词过滤 |
| `profiles/global.json` | `candidate_pool_size=40`、`target_count=8`、`pool_config`、停用失效新浪源、启用中新网国际/财经、`kyodo_news` 改直连 |
| `profiles/ai.json` | `candidate_pool_size=40`、`target_count=8`、`pool_config`（限制 arXiv 上限 6）、扩展 `focus_topics` |

---

## 2. 重点代码入口及行号索引

### 2.1 Stage 2 与 QA 链路
- `core/llm.py`：
  - `SemanticEditor._apply_analyzed_row`: L216
  - `SemanticEditor._build_evidence_payload`: L237
  - `SemanticEditor._parse_stage2_response`: L266（检测非 dict、无效/空 ID、未知 ID、重复 ID、空 `what_happened`）
  - `SemanticEditor.generate_overview`: L309（基于最终保留列表重算概览；LLM 异常时降级为标题拼接）
  - `SemanticEditor.analyze_items`: L351（分批调用、单条定向重试、`last_stage2_report`、概览重算触发条件）
- `run.py`：
  - `run_channel`: L50（Stage 2 全失败中止 L134–L141；QA 后若存在拒绝条目则重算 `daily_overview` L146–L150）
- `core/qa.py`：
  - `QualityGate.evaluate`: L17（本次未修改，沿用 P1 校验：`http/https` scheme、最小摘要长度、`soft_caps`）

### 2.2 候选池与 GitHub Releases 去重
- `core/pool.py`：
  - `_item_sort_key`: L10（按 `source_tier`、发布时间降序、多源印证数、确定性 `id` 排序）
  - `build_candidate_pool`: L22（Pass 1 `min_per_source` 保底；Pass 2 `max_source_share`/`source_caps` 轮询填充）
- `run.py`：
  - L102–L111（调用 `build_candidate_pool` 并打印漏斗日志）
- `channels/ai_engineering.py`：
  - `_select_repo_releases`: L40（同仓库保留最新一条，较旧版本仅当匹配 `_CRITICAL_RELEASE_KEYWORDS` 时保留）
  - `_fetch_github_releases`: L57

### 2.3 信息源与网络安全
- `core/net.py`：
  - `_is_public_ip`: L41
  - `_is_proxy_fake_ip`: L58（识别 `198.18.0.0/15`、`2001::/32` 代理虚拟地址段）
  - `validate_public_url(url, via_proxy=False)`: L67
  - `_SafeRedirectHandler`: L139（`max_repeats=4`, `max_redirections=5`）
  - `_is_transient_network_error`: L197（排除 `SSRFBlockedError`, `ValueError`, `HTTPError`）
  - `fetch_url`: L212
- `channels/global_news.py`：
  - `collect_global_news`: L182
- `channels/ai_engineering.py`：
  - `build_hn_algolia_url`: L194
  - `_is_hn_ai_relevant`: L203
  - `_fetch_hn_ai`: L214

---

## 3. 测试覆盖清单（共 31 项，全部通过）

在服务器隔离临时目录 `/tmp/iac_sprint_test` 执行 `python3 -m unittest discover -s tests -v`，结果：`Ran 31 tests in 1.069s - OK`。

### 3.1 测试性质明确区分（Mock vs 真实网络）
| 测试文件 | 用例数 | 测试方式 | 覆盖点 |
|---|---|---|---|
| `tests/test_net_ssrf.py` | 7 | 纯单元测试（含 `socket.getaddrinfo` Mock） | disallowed schemes、私有/回环/CGNAT 字面量、DNS 私网拦截、公网放行、gzip bomb 上限、重定向拦截 |
| `tests/test_pipeline.py` | 7 | 单元测试（本地回环 HTTPServer + `MagicMock`） | 频道路径隔离、四态 `SendJournal`、`dry_run` 隔离、`QualityGate`、`Stage-1` ID 去重、Web UI 鉴权 (`401`/`200`) |
| `tests/test_stage2_integrity.py` | 6 | **Mock LLM 单元测试**（`MagicMock`） | 正常返回、漏1条定向重试并重算概览、全漏失败不泄漏原文、未知/重复 ID 检测、批次 JSON 异常恢复与显式失败、频道隔离 |
| `tests/test_pool_allocation.py` | 4 | 纯单元测试（构造样本数据） | 长文本不挤占短文本权威源、动态余量填充、跨源重复合并、GitHub 同仓库版本去重与安全公告保留 |
| `tests/test_sources_sprint3.py` | 7 | **Mock 网络/DNS 单元测试** | HTTP/HTTPS 校验、私有 IPv4/IPv6/回环/保留/内部域名在直连与代理下均拦截、代理 fake-ip (`2001::/32`) 放行与真实回环 DNS 仍拦截、代理 DNS `gaierror` 处理、恶意重定向、SSL EOF 重试与 HTTP 404 不重试、HN 时间戳过滤与空结果/异常区分 |

### 3.2 未覆盖的测试场景（供审查重点关注）
1. **真实 HTTP 代理跳转下的恶意重定向端到端测试**：`test_sources_sprint3.py` 中的代理与重定向测试均基于 `MagicMock` / 直接调用 `_SafeRedirectHandler`，**未通过真实 Mihomo 代理进程测试外部 302 跳转到内网 IP 的拦截**。
2. **真实 Google AI Blog / HuggingFace Blog 的瞬态重试实测**：`test_transient_ssl_error_retries_then_succeeds_while_http_404_does_not_retry` 使用 `build_opener` Mock；在真实 Dry-run 中 `google_ai_blog` 与 `huggingface_blog` 均一次性拉取成功（未实际触发瞬态 SSL 重试），而 `deepmind_research` 在 `retries=1` 下仍报 SSL EOF 失败。
3. **跨日增量去重与 `EventMemory` 真实多日连续演进测试**：当前仅有 `2026-11-21` 单日运行数据，尚未覆盖第 2 天 `seen_item_ids` 过滤后剩余池的分配与 Stage 1/2 连续性判断。
4. **`Stage 2` 超出 1 轮重试仍部分失败时在真实 `run.py` 端到端的渲染验收**：仅在 Mock 单元测试中验证，真实 Dry-run 中 Stage 2 两频道均 `8/8` 一次性成功。

---

## 4. 真实环境 Dry-run 验收数据（非 Mock）

在服务器隔离目录 `/tmp/iac_sprint_test` 使用真实网络、真实 Mihomo 代理与真实 Google AI Studio API 执行 `python3 run.py --channel all --dry-run`（未发送邮件、未修改生产 `storage/` 与 `output/`）：

### 4.1 关键运行日志摘要
```text
[global] Funnel: raw=141 unseen=141 deduped=139 pool=40 sources={'中新网国际': 8, '华尔街见闻': 8, '联合国新闻': 8, '中新网财经': 8, '共同社': 8}
[global] Stage 2 summary: input=8 succeeded=8 retried=0 failed=0 overview_regen=True
[ai] AI RSS feed deepmind_research failed: <urlopen error [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1000)>
[ai] Funnel: raw=50 unseen=50 deduped=48 pool=39 sources={'Arize AI Blog': 2, 'GitHub Releases': 8, 'Google AI Blog': 2, 'Hugging Face Blog': 2, 'OpenAI Blog': 3, 'Simon Willison': 4, 'Spring Releases': 3, 'Hacker News': 9, 'arXiv cs.AI/CL': 6}
[ai] Stage 2 summary: input=8 succeeded=8 retried=0 failed=0 overview_regen=True
```

### 4.2 最终 HTML 草稿验收统计
- **全球频道草稿**（`draft_20261121_172832.html`，共 **8** 条，QA `8/8` 通过）：
  - 来源分布：中新网国际（3）、华尔街见闻（3）、联合国新闻（1）等，无过时新闻、无重复条目，概览与正文 8 条一致。
  - 信源健康：`wscn_global(ok:60)`, `chinanews_world(ok:25)`, `chinanews_finance(ok:25)`, `un_news(ok:10)`, `kyodo_news(ok:21)`, `sina_finance(disabled:0)`, `sina_world(disabled:0)`。
- **AI 频道草稿**（`draft_20261121_173122.html`，共 **6** 条，QA `6/8` 通过，2 条 GitHub Releases 因 `max_per_source_cap` 被拒后自动重算概览）：
  - 内容：Google AI Blog 工具检索、LangGraph `1.2.24`、Spring AI `v2.0.3`、Arize Phoenix `v22.0.0`、OpenAI Python SDK `v3.57.0`、Arize AI Eval 降本策略。
  - 信源健康：`github_releases(ok:9)`, `rss_blogs(partial:17, errors=1)`, `hacker_news(ok:9)`, `arxiv(ok:15)`。

---

## 5. 已知风险（供独立审查评估）

1. **代理模式下的 SSRF 信任边界**：`via_proxy=True` 时本地仅能校验 URL 字面量、内部域名后缀与非 `fake-ip` DNS 结果，无法直接验证远端代理服务器实际连接的出口 IP（依赖本地受信任 Mihomo 代理自身的 ACL/规则防内网穿透）。此外，`198.18.0.0/15` 与 `2001::/32` 段仅对代理模式放行，若被用于非代理隧道的恶意 DNS 响应，则依赖 `via_proxy` 开关的严格控制（仅在 `use_proxy=True` 且存在 `PROXY_URL` 时生效）。
2. **`_select_repo_releases` 默认过滤同仓库非安全旧版本**：若同一仓库在 48 小时内连续发布两个功能小版本（非安全/非 breaking change），较早版本会被静默过滤，仅保留最新版本。
3. **Google AI Studio 503 波动与单次运行耗时**：日志显示 `gemini-3.1-flash-lite` 偶发 `HTTP 503`，分批 Stage 2 + 概览重算使双频道总耗时约 4–5 分钟。
4. **`deepmind_research` 仍出现 1 次 SSL EOF**：当前 `fetch_text` 默认 `retries=1`，对偶发连续两次 TLS 握手失败仍会丢弃该源。
