# InfoAutoCollector（信息自动化收集系统）

将原「全球综合新闻早报」与「AI 工程日报」合并为单一轻量化 Python 项目，采用 **内容分层、独立可编辑、可视化预览** 架构。

## 目录结构

```text
info-auto-collector/
├── run.py                  # CLI 调度入口 (--channel global|ai|all --dry-run --mock)
├── run_ui.py               # 本地可视化管理台入口 (http://127.0.0.1:8787)
├── profiles/               # 频道配置文件（信源开关、窗口、软配额、关注主题）
│   ├── global.json
│   └── ai.json
├── prompts/                # 分层 Prompt 模板（Stage 1 筛选 / Stage 2 研判）
│   ├── global_stage1.txt
│   ├── global_stage2.txt
│   ├── ai_stage1.txt
│   └── ai_stage2.txt
├── channels/               # 频道采集器
├── core/                   # 共享核心（SSRF 防护、去重、事件记忆、四态 SendJournal、QA、SMTP）
├── templates/briefing.html # 统一 Jinja2 邮件模板
├── web/                    # 纯标准库可视化管理台
├── storage/<channel>/      # 各频道隔离状态（seen_item_ids / event_memory / send_journal）
└── output/<channel>/       # 各频道草稿 drafts/ 与已发归档 sent/
```

## 快速开始

```bash
pip install -r requirements.txt
cp .env.example .env
# 在 .env 中填入 DEEPSEEK_API_KEY 与 SMTP 配置
```

### 1. 启动可视化管理台
```bash
python run_ui.py
# 浏览器访问 http://127.0.0.1:8787
```

### 2. 命令行运行
```bash
# Mock 测试并生成草稿（不发邮件、不污染生产状态）
python run.py --channel all --dry-run --mock

# 真实采集 + LLM 研判但不发送邮件
python run.py --channel global --dry-run

# 正式运行并发送邮件
python run.py --channel all
```
