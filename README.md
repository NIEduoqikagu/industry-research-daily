# 行业研究日报 · GitHub Pages 版

用 Tushare Pro 数据生成的行业研究日报网页。GitHub Pages 提供公开访问链接，GitHub Actions 每个工作日收盘后自动拉取新数据并重新发布，链接不变。

数据在页面加载时就已内嵌，打开即完整显示，不依赖额外的 `data.js` 请求。

## 目录结构

```
.
├── index.html                     # 网页（数据已内嵌）
├── data.js                        # 数据文件（脚本产物，页面本身不依赖它）
├── refresh.py                     # 数据刷新脚本，自包含，只读环境变量 Token
├── requirements.txt               # Python 依赖
├── .github/workflows/daily.yml    # 每日自动更新配置
└── README.md
```

## 部署步骤

### 1. 创建仓库并上传文件

1. 在 GitHub 右上角点 **New repository**
2. 仓库名随意，例如 `industry-research-daily`；建议选 **Public**
3. **不要**勾选 "Add a README file"（本目录已自带）
4. 创建后，把本目录的**全部文件**上传到仓库根目录，包括隐藏的 `.github` 文件夹：
   - 最简单：网页上点 **Add file → Upload files**，全选拖进去
   - 或用命令行：

```bash
cd github-ready
git init
git remote add origin https://github.com/你的用户名/仓库名.git
git add -A
git commit -m "init"
git branch -M main
git push -u origin main
```

### 2. 添加 Token Secret（关键步骤）

1. 进入仓库 **Settings → Secrets and variables → Actions → New repository secret**
2. Name 填：`TUSHARE_TOKEN`（必须完全一致，大写）
3. Value 填：你的 Tushare Token（在 Tushare 官网账号页面复制）
4. 点 **Add secret**

> **绝对不要把 Token 写进任何文件、README 或提交信息里。** 仓库是公开的，Token 一旦提交上去，任何人都能看到并拿去用，你的额度会被刷爆。脚本只在运行时从环境变量读取，且日志会脱敏。

### 3. 开启 GitHub Pages

1. 进入仓库 **Settings → Pages**
2. **Build and deployment → Source** 选 `Deploy from a branch`
3. Branch 选 `main`，目录选 `/ (root)`，点 **Save**
4. 等 1–2 分钟后访问：`https://你的用户名.github.io/仓库名/`

### 4. 手动跑一次验证

1. 打开仓库的 **Actions** 标签
2. 左侧选 **行业研究日报 · 每日更新**，点右侧 **Run workflow → Run workflow**
3. 等 1–3 分钟，出现绿色对勾即成功
4. 点开这次运行，日志里应显示 `"ok": true` 和 `trade_date`
5. 刷新 Pages 链接，页面顶部应显示当天交易日

## 自动更新机制

- 每天 **UTC 10:30（北京时间 18:30，周一至周五）** 自动运行
- 流程：拉取数据 → 更新 `data.js` 和 `index.html` 内嵌数据 → 自动提交到仓库 → Pages 重新发布
- 分享链接永远不变，别人每次打开都是最新数据
- GitHub 定时不保证准点，通常有几分钟到半小时的延迟，这是平台限制
- 想改时间：编辑 `.github/workflows/daily.yml` 里的 `cron`。UTC 时间 = 北京时间减 8 小时

## 本地运行（可选）

不需要 GitHub，在本机也能跑：

```bash
pip install -r requirements.txt
TUSHARE_TOKEN=你的token python3 refresh.py
```

刷新 `index.html` 即可看到新数据。Windows 命令行用 `set TUSHARE_TOKEN=你的token && python refresh.py`。

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| Actions 报 `TUSHARE_TOKEN_MISSING` | Secret 名字拼错或没添加，回第 2 步 |
| Actions 报 `permission_denied` / 积分不足 | Tushare 账号积分不够某个接口；脚本会如实报错，不会编造数据 |
| 页面一直显示旧日期 | Pages 有缓存，按 Ctrl+F5 强制刷新；或确认 Actions 是否成功 |
| 改了页面样式但 Pages 没变 | Pages 构建有 1–2 分钟延迟，稍等再刷新 |
| 国内打开很慢 | GitHub Pages 在国内访问不稳定；若主要在国内手机看，WorkBuddy 发布的链接更稳 |

## 安全与数据口径

- Token 只在 Actions 运行时通过环境变量注入，不进入代码、文件或日志
- `data.js` 和 `index.html` 中只有公开行情数据，无敏感信息
- 行业涨跌幅是自建口径：申万一级行业成分股按当日总市值加权计算，非申万官方行业指数点位（当前账号无 `sw_daily` 权限）
- 行业 PE/PB 为成分股中位数；涨停/跌停按涨跌幅 ±9.8% 统计，未区分 ST 与 20% 涨跌幅板块
- 新闻/公告接口（`news`、`anns_d`）当前账号无权限，未接入资讯模块
- 数据来源：Tushare Pro（api.waditu.com）。以上仅为公开数据整理，**不构成投资建议**
