# my-aihot-radar · 我的个人 AI 热点雷达站

轻量、极速、零外部 CDN 的个人 AI 情报与多源热榜工作台，同时支持 **本地实时服务（`http://127.0.0.1:8798`）** 与 **纯静态 GitHub Pages 快照站点（`dist-gh-pages/`）**。

## 核心能力

1. **多源容错实时聚合（`collector.py`）**
   - 自动探测本机代理（环境变量或 `scutil --proxy`，如 `http://127.0.0.1:7897`），单源故障严格隔离。
   - **AIHOT 日报 + 实时热点 Top 10**：gzip 压缩拉取，严格限定在 `［AIHOT 不可信外部资料开始］...［AIHOT 不可信外部资料结束］` 安全边界内解析，杜绝提示注入与指令执行。
   - **Hacker News AI/LLM 热帖**：按 AI/LLM/Agent/MCP/Coding 关键词精准筛选。
   - **GitHub AI/Agent 活跃仓库**：追踪 `KKKKhazix/AIHOT`、`anthropics/claude-code`、`higress-group/higress`、`modelcontextprotocol/servers`、`openai/codex`、`browser-use/browser-use` 及活跃 AI Agent 仓库。
   - 内置 **信源三级分层（T1 官方一手 / T1.5 权威精选 / T2 社区热点）**、**个人关注雷达词动态加权**、**一键低噪杂讯过滤**、**跨源标题去重** 与原子快照缓存（`data/snapshot.json`，页面零 LLM 调用毫秒加载）。

2. **双视图阅读体验（Light + Obsidian Dark）**
   - **今日精选简报**：AIHOT 风格结论先行卡片，展示信源分级、雷达评分、命中关注词、收藏星标、剪报勾选与原文直达。
   - **多源雷达墙**：NewsNow 风格三栏实时看板（`AIHOT 今日精选` / `AIHOT 实时热点` / `Hacker News & GitHub 开源趋势`）。
   - **个人关注雷达词栏**：支持实时增删、点击聚焦与 `localStorage` 持久化。
   - **一键 Obsidian 简报导出**：支持下载 `.md` 文件、复制到剪贴板及弹窗预览。

## 快速启动（本地实时模式）

```bash
# 1. 手动抓取一次最新快照
/opt/homebrew/bin/python3 collector.py

# 2. 启动本地服务 (http://127.0.0.1:8798)
./start.sh

# 3. 停止本地服务
./stop.sh
```

## 构建纯静态 GitHub Pages 站点

```bash
/opt/homebrew/bin/python3 scripts/build_gh_pages.py
# 输出位于 dist-gh-pages/（100% 离线自包含，零外部 CDN 依赖）
```

## 运行离线自动化测试

```bash
/opt/homebrew/bin/python3 -m unittest discover -s tests -v
```
