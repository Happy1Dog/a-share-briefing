# A股信息差简报 · GitHub Actions 全云端版

每天北京时间 06:00 自动：抓上一交易日 A 股收盘 + 隔夜海外 → GLM API 撰写内容 → 生成 HTML → 13 项防错校验 → 发布 GitHub Pages。**全程无需电脑在线。**

线上地址（仓库创建后）：`https://<你的GitHub用户名>.github.io/<仓库名>/`

## 一次性部署（约 10 分钟）

### 1. 建仓库并推送本项目

GitHub 网页右上角 **+ → New repository**，取名如 `a-share-briefing`，选 **Private**（数据与内容不公开；Pages 仍可公开访问）。然后：

```bash
cd github_briefing   # 本目录
git init
git add -A
git commit -m "init briefing"
git branch -M main
git remote add origin https://github.com/<你的用户名>/a-share-briefing.git
git push -u origin main
```

### 2. 配置 Secrets（仓库 → Settings → Secrets and variables → Actions → New repository secret）

| Secret | 值 | 来源 |
|---|---|---|
| `TUSHARE_TOKEN` | tushare 积分 token | tushare.pro 个人主页 |
| `FRED_API_KEY` | FRED api key | fred.stlouisfed.org（免费注册） |
| `LLM_API_KEY` | 智谱 API key | open.bigmodel.cn（**glm-4-flash 免费**，注册即用） |

可选 Variables（不配也有默认值）：`LLM_MODEL=glm-4-flash`、`LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4`

### 3. 开通 GitHub Pages

仓库 → Settings → Pages → Source 选 **Deploy from a branch** → Branch 选 **gh-pages** / **(root)** → Save。
（gh-pages 分支会在第一次运行后自动出现；若第一次设置时没有该分支，先做第 4 步再回来设置。）

### 4. 试跑

仓库 → Actions → 左侧「A股信息差简报 · 每日盘前版」→ **Run workflow** → Run。
绿勾后打开 `https://<用户名>.github.io/<仓库>/` 检查页面。

- Actions 运行中每一步日志都可点开看：数据层/LLM撰写/生成/校验哪个环节出问题一目了然
- 校验（verify_briefing）失败会红叉并终止，不会发布坏页面

### 5. 数据链自续机制（无需维护）

每期运行后 workflow 自动把 `data/db/series_*.json`（增量缓存）、`content/`（撰写结果）、`output/`（模板链）提交回仓库——下期 checkout 即是最新状态。手动改内容：直接编辑 `content/<日期>.json` 后 commit 即可。

## 与 WorkBuddy 本地版的差异

| | WorkBuddy 本地 | GitHub Actions |
|---|---|---|
| 电脑 | 需开机+客户端在线 | **完全不需要** |
| 定时精度 | 06:00 准点 | 06:00 ± 20 分钟（GitHub cron 特性） |
| 内容撰写 | WorkBuddy agent | GLM-4-Flash API（免费） |
| 线上地址 | a-share-briefing-72449.app.workbuddy.host | `<用户名>.github.io/<仓库>` |
| 运行记录 | WorkBuddy 定时任务页 | 仓库 Actions 历史 |
| 失败通知 | 客户端红标 | GitHub 邮件通知（默认开） |

## 日常管理

- 手动跑一期：Actions → Run workflow
- 关闭自动：Actions 页选中 workflow → ⋯ → Disable workflow
- 改撰写口吻/格式：编辑 `code/llm_writer.py` 的 build_prompt
- 长假期（如春节）无需处理：非交易日自动跳过
