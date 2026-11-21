# InfoAutoCollector — Sprint 1–3 最终工程交付报告

- **交付时间**：2026-11-21
- **项目路径**：`D:\myProject\InfoAutoCollector`
- **完整 UTF-8 Diff**：[`docs/audit/sprint1_3_final.diff`](file:///D:/myProject/InfoAutoCollector/docs/audit/sprint1_3_final.diff)（12 个文件，`1314 insertions(+), 135 deletions(-)`，UTF-8 无 BOM）

---

## 1. 最终 Git 基线与工作区状态
- **当前分支**：`main`
- **基线 Commit（HEAD）**：`07ec5e350acd9829a46dcb5aefeb14d695861e05`（`feat: add UI_AUTH_TOKEN authentication for Web UI`）
- **工作区状态**：Sprint 1–3 全部变更保留在本地工作区（新增文件已通过 `git add -N` 纳入 `git diff HEAD`），未执行 `commit`、`push`、`merge`、生产部署或真实邮件发送。

---

## 2. 修改文件清单及每项修改目的

| 文件 | 类型 | 修改目的 |
|---|---|---|
| `core/net.py` | 修改 | 移除未经验证的 `2001::/32` / `198.18.0.0/15` 默认放行；实现直连与代理模式一致的 fail-closed SSRF 防护（仅识别 `PROXY_FAKE_IP_RANGES` 显式授权网段、DNS 失败/空结果严格拒绝、`_SafeRedirectHandler` 每跳重验与跳数限制）、瞬态网络错误有限重试 |
| `core/llm.py` | 修改 | Stage 2 分批分析（`batch_size=4`）+ 输入/输出 ID 完整性校验 + 单条定向重试；严格互斥的 `succeeded` / `retried_recovered` / `failed` 统计口径（之和恒等于 `input_count`）；`generate_overview()` 概览一致性重算及 `overview_used_fallback` 标记（过滤空标题与截断） |
| `core/pool.py` | 新增 | 来源感知两阶段候选池分配器 `build_candidate_pool()`（保底配额 `min_per_source` + 占比/信源上限 + 动态轮询填充），替代长文本偏科截断 |
| `run.py` | 修改 | 接入 `build_candidate_pool()`、漏斗日志、Stage 2 全失败保护、QA 拒绝后自动重算 `daily_overview`；修复 `FullTextFetcher` 漏传 `rss_feeds` 代理配置缺陷；补充 `pool_report` / `stage2_report` 返回 |
| `channels/global_news.py` | 修改 | 接入 `chinanews_world` 与 `chinanews_finance` RSS，改用原始字节 `ET.fromstring(fetch_url(...))` 兼容声明编码；对旧 `sina_finance`/`sina_world` 标记 `unavailable_stale_upstream` |
| `channels/ai_engineering.py` | 修改 | `_select_repo_releases()` 同仓库版本筛选（安全时间排序 + 保留安全/功能/架构/关键修复版本 + `max_per_repo` 限制）；`_fetch_hn_ai()` 3 路互补查询 + `objectID` 去重 + 标题/正文/URL 联合相关性 + 互动排序；`_parse_feed_entries()` 支持 RSS 2.0 `<content:encoded>` 提取（修复 `Spring Releases` 正文全空） |
| `web/server.py` | 修改 | 为 `/api/preview/` HTML 预览响应增加 `Content-Security-Policy` 与 `X-Content-Type-Options: nosniff` 纵深防御头 |
| `profiles/global.json` | 修改 | `candidate_pool_size=40`、`target_count=8`、`pool_config`、停用失效新浪源、启用中新网国际/财经、`kyodo_news` 改为直连 |
| `profiles/ai.json` | 修改 | `candidate_pool_size=40`、`target_count=8`、`pool_config`（限制 arXiv 上限 6）、扩展 `focus_topics` |
| `tests/test_stage2_integrity.py` | 新增 | Stage 2 完整性、定向重试、统计互斥性、概览重算及 fallback 单元测试（7 项） |
| `tests/test_pool_allocation.py` | 新增 | 来源感知候选池与 GitHub Releases 筛选策略单元测试（4 项） |
| `tests/test_sources_sprint3.py` | 新增 | fail-closed SSRF、代理边界、重定向拦截、瞬态重试、HN 多查询与 RSS `<content:encoded>` 测试（8 项） |

---

## 3. 关键架构与设计决策
1. **SSRF Fail-Closed 优先于可用性**：核查服务器 `/etc/mihomo/config.yaml` 未配置 `fake-ip-range` 且末尾规则为 `MATCH`（无内网 `REJECT`），因此拒绝默认放行 `2001::/32`，任何未显式配置且经过验证的非公网 DNS 或 DNS 失败均拒绝。
2. **Stage 2 分批与单条定向重试**：控制单次输出长度防止截断丢条；统计归类延后至 `NewsItem` 最终应用完成时统一结算，杜绝重复或漏计。
3. **两阶段候选池分配**：先保底各活跃信源最低名额，再按 tier 与剩余配额动态轮询填充，避免长快讯或大量论文垄断候选池。
4. **多路互补 Hacker News 召回**：用 3 次低开销 Algolia 请求兼顾高热通用讨论与低热度 AI/Agent 垂直工程帖。

---

## 4. 已修复问题及其验证证据（按证据等级区分）

- **证据等级 1（代码静态审查）**：核查 `core/net.py`、`core/llm.py`、`core/pool.py`、`run.py`、`web/server.py`、`channels/*.py` 与 `docs/audit/sprint1_3_final.diff` 一致。
- **证据等级 2（自动化测试通过）**：在服务器隔离临时目录 `/tmp/iac_final_verify` 运行 `python3 -m unittest discover -s tests -v`，**33 项全部通过，0 失败，0 跳过**（`Ran 33 tests in 1.079s - OK`）。
- **证据等级 3（本地/隔离环境端到端验证）**：隔离运行 `run_channel("global", dry_run=True, mock=True)` 与 `run_channel("ai", dry_run=True, mock=True)`：
  - `global`：`dry_run_ok`，`passed=8`，候选池 `8+8+8+8+8`；
  - `ai`：`dry_run_ok`，`passed=8`，候选池 9 源全部均衡入池；
  - `output/global/sent` 与 `storage/global/state.json` 均为 `False`（完全隔离无污染）。
- **证据等级 4（真实网络验证）**：
  - `Spring Releases` 实测提取 4 条，正文长度 `607 / 607 / 900 / 900` 字符（此前为 0）；
  - 真实 Mihomo HTTP 代理（`http://127.0.0.1:7890`）访问 `https://huggingface.co/blog/feed.xml` 成功返回 `270,300` 字节；
  - 真实 Hacker News 多查询 48h 窗口召回 `7` 条；
  - 真实全球频道采集 `142` 条（`wscn_global:60`, `chinanews_world:25`, `chinanews_finance:25`, `un_news:10`, `kyodo_news:22`, `incomplete=False`）。
- **证据等级 5（生产环境验证）**：**本轮未执行**（严守禁止生产部署与发信边界）。

---

## 5. 尚未验证的内容
1. 真实公网目标经真实 Mihomo 代理返回 `302 -> 127.0.0.1 / 10.0.0.0/8` 的外部恶意重定向端到端测试（当前仅通过 `_SafeRedirectHandler` 单元测试验证）。
2. 新版（含 Phase 3 修复）在生产环境连续多日定时运行后的跨日 `EventMemory` 与 `seen_item_ids` 实战观察。
3. 本轮未在生产 `/home/dev/InfoAutoCollector` 部署后重启 `info-auto-collector-ui.service` 实测 Web UI `/api/preview/` 的 CSP 响应头。

---

## 6. 剩余风险及其严重程度
- **中风险（安全边界）**：服务器 `/etc/mihomo/config.yaml` 代理端未显式配置 `IP-CIDR` 私网 `REJECT` 规则，且本地 DNS 校验无法防御远端代理节点的独立 DNS 重绑定（通过“仅采集可信配置文件信源 + 本地 fail-closed + 预览 CSP”缓解）。
- **低风险（可用性）**：若阿里云本地 DNS 对部分海外站点偶发返回被污染的特殊 IPv6（如 `2001::/32`），fail-closed 策略会直接拦截该次抓取；`deepmind_research` 在部分时段仍可能因上游 TLS EOF 出现单源失败。
- **低风险（外部依赖）**：Google AI Studio `gemini-3.1-flash-lite` 偶发 `HTTP 503`，依赖重试与 `fallback_model` 兜底会略微拉长单次执行耗时。

---

## 7. 合并与部署建议
- **是否建议合并**：**建议在确认 `docs/audit/sprint1_3_final.diff` 后合并至 `main`**（33 项测试与真实网络/隔离 Dry-run 均已验证通过，无架构回归）。
- **是否建议部署及前置条件**：**建议在合并后部署到服务器**，前置条件如下：
  1. 确认接受本地 fail-closed SSRF 策略（不放行未验证 `2001::/32`）；
  2. 部署同步 `/home/dev/InfoAutoCollector` 代码与 `profiles/*.json`（保留服务器 `.env` 与 `storage/`、`output/` 生产状态不变）；
  3. 重启 `info-auto-collector-ui.service` 并运行一次 `--dry-run` 确认生产环境无误。
