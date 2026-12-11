# 云端部署（GitHub Actions）— 交接说明

> 本地 Windows 计划任务方案**已废弃**（PowerShell 编码与沙箱环境反复出问题）。
> 每日自动更新改为 **GitHub Actions 云端运行**，不依赖你的电脑开机。
> 更新于 2026-12-11。

---

## 一、结论先说

站点**已经在线上正常运行**（`https://chargespecs.com`），GSC 已验证、sitemap 已提交。
本次切云端，改的是「以后每天怎么自动更新」，不影响当前线上任何内容。

| 范围 | 谁做 | 状态 |
|---|---|---|
| 修 workflow 缺陷、加固 .gitignore、初始化 git 仓库、首次提交、隔离验证 | AI | ✅ 已完成 |
| 建 GitHub 仓库、推送代码、配 2 个 Secret、首次触发验证 | 你（需账号授权） | ⬅️ 剩下这些 |

**硬边界**：建仓库和授权必须你本人操作——这台机器没有 GitHub 登录态，也没有 gh CLI。
下面把所有步骤压缩到 4 步、约 5 分钟。

---

## 二、架构（云端每天发生什么）

```
UTC 06:00（北京 14:00）GitHub Actions 自动触发
   ↓
Preflight      缺 Secret 就立刻报错，不浪费时间
   ↓
fetch.py       NLR/AFDC 正式 key 抓取 CA,NV 数据
   ↓
健康闸门       空数据 / 字段缺失率>50% / 站点数跌>20% → 中止，线上不变
   ↓
指纹对比       数据与上次一致 → 跳过生成（省资源）
   ↓
build.py       生成 1200 规格页 + 索引 + 计算器 + 合规页
deploy_pack.py 注入 canonical/sitemap/JSON-LD/GSC 验证文件/_headers
   ↓
发布前闸门     页数较上次跌 >70% → 中止
原子发布       旧站备份到 site_prev，新站上线；异常自动回滚
   ↓
Sanity check   校验 canonical 非占位符、sitemap 无 .html、GSC 文件存在
   ↓
wrangler       直传部署到 Cloudflare Pages 项目 ev-specs
   ↓
提交基线       只提交 data/pipeline_state.json（闸门历史），site/ 不入库
```

**关键设计**：
- `on:` 只有 `schedule` + `workflow_dispatch`，**没有 push**，所以自动提交不会触发死循环。
- 只有真正发布了才部署；数据无变化或被闸门拦下时，线上保持原样（AI 只做减法）。
- `site/` 是每日重建的派生产物，不入库；回滚靠 Cloudflare Pages 的部署历史。

---

## 三、已自动完成（无需你操作）

1. **修掉会让云端重建弄坏站点的 5 个缺陷**（`daily.yml`）：
   - 把 `BASE_URL` / `GSC_TOKEN` / `EV_STATES` / `EV_PAGES` 写死为**线上生产默认值**，
     即使一个 Variables 都不配，canonical 也不会退回 `example.com`、GSC 验证文件也不会丢。
   - 默认值从 `CA`/`120` 改为 `CA,NV`/`1200`，与线上一致，页数闸门不会天天误拦。
   - 去掉 `git add` 里被 `.gitignore` 排除的 `data/pipeline.log`（原会报错）。
   - 修掉引用不存在的 `steps.run.outcome`。
   - 固定 `wrangler@4.172.1`，避免上游版本漂移。
2. **新增安全护栏**：Preflight 缺 Secret 快速失败、Sanity check 部署前校验产物、`--force` 手动强制重建（不绕过闸门）。
3. **加固 `.gitignore`**：排除 `node_modules/`（244M）、`.wrangler/`（含 OAuth 缓存）、`.env`、日志、本地计划任务脚本、`site/`。
4. **密钥泄露扫描**：20 个待入库文件中无任何真实 key / token 明文。
5. **git 仓库初始化 + 首次提交**（main 分支）。
6. **隔离验证**：用与云端完全相同的环境变量复现生成链路，1200 页 canonical、sitemap 1206 条无 `.html`、GSC 验证文件、4 个合规页、计算器、`_headers`/robots 全部正确。

---

## 四、你要做的 4 步（约 5 分钟）

### 步骤 1 · 建一个 GitHub 空仓库
打开 <https://github.com/new>：
- Repository name：`ev-specs`（或任意名字）
- 选 **Private** 或 Public 均可
- **不要**勾选 "Add a README" / .gitignore / license（保持全空，否则推送会冲突）
- 点 Create repository，复制仓库地址，形如 `https://github.com/<你的账号>/ev-specs.git`

### 步骤 2 · 推送代码
在 `ev-poc/` 目录执行（把地址换成你的）：
```bash
git remote add origin https://github.com/<你的账号>/ev-specs.git
git push -u origin main
```
首次提交已完成，无需再 `git add` / `git commit`。
若提示登录，用你的 GitHub 账号授权即可（Git Credential Manager 会弹窗）。

### 步骤 3 · 配置 2 个 Secret（必需）
仓库 → **Settings → Secrets and variables → Actions → New repository secret**：

| Secret 名 | 值从哪来 |
|---|---|
| `NLR_API_KEY` | 打开本地 `ev-poc/.env`，复制 `NLR_API_KEY=` 后面那 40 字符（**不要写进任何会提交的文件**） |
| `CLOUDFLARE_API_TOKEN` | 见下方创建方法 |

**创建 Cloudflare API Token**（约 1 分钟）：
1. 打开 <https://dash.cloudflare.com/profile/api-tokens> → **Create Token**
2. 用模板 **「Edit Cloudflare Workers」**（含 `Account:Cloudflare Pages:Edit`），
   或自定义：Permissions = `Account` / `Cloudflare Pages` / `Edit`；Account Resources = 你的账号
3. 创建后复制 token（只显示一次），填入上面的 Secret

> `CLOUDFLARE_ACCOUNT_ID` 已写死在 workflow 里（`ebf03aa7...`），不用再填。
> 注意：之前 DNS 写入 403 是因为 wrangler 的 OAuth token 只有 `zone(read)` 权限；
> CI 部署必须用**显式创建的 API Token**，两者不是一回事。

**可选 Secret**：`ALERT_WEBHOOK`（企业微信/钉钉机器人地址），配了才能在闸门拦下时收到告警；不配不影响运行。

### 步骤 4 · 首次验证（重点：勾 Force）
仓库 → **Actions** → 左侧 **EV Specs Daily Pipeline** → **Run workflow** →
勾选 **Force rebuild even when source data is unchanged** → **Run workflow**。

> **为什么要勾 Force**：`data/pipeline_state.json` 里已存了当前线上数据的指纹。
> 不勾的话首次运行会判定「数据无变化」直接跳过，看不到部署动作。
> 勾 Force 会强制完整重建一次（**安全闸门仍全部生效**），让你确认端到端链路通。

之后每天 UTC 06:00 自动跑，无需再管。

---

## 五、Variables（可选，已内置默认值）

以下值已写死在 `daily.yml`，**不配也能正确运行**。仅当你要改范围/域名时才在
Settings → Secrets and variables → Actions → **Variables** 里覆盖：

| Variable | 内置默认值 | 什么时候需要改 |
|---|---|---|
| `BASE_URL` | `https://chargespecs.com` | 换域名时 |
| `GSC_TOKEN` | `googlecad6fdab1d9f5800.html` | 换 GSC 验证文件时 |
| `EV_STATES` | `CA,NV` | 扩州或改 `ALL` |
| `EV_PAGES` | `1200` | 调整抓取深度 |

> 扩州时 `pipeline.py` 会自动识别范围变化并重置跌幅基线，不会被闸门误拦。

---

## 六、验收与排障

**成功标志**（Actions 日志）：
- `Preflight` 打印正确的 BASE_URL / states / pages
- `deploy pack OK: 1200 pages injected, sitemap 1206 URLs, base=https://chargespecs.com`
- `Sanity check` 打印 `generated station pages: 1200`
- `Deploy to Cloudflare Pages` 输出部署成功 URL
- 访问 `https://chargespecs.com` 内容正常，GSC 验证文件仍在

| 现象 | 原因 / 处理 |
|---|---|
| Preflight 报 `secret is missing` | 步骤 3 的两个 Secret 没建或名字拼错 |
| `no rebuild published (data unchanged)` | 正常；想强制部署就重跑并勾 Force |
| `::warning:: health/page gate blocked` | 数据异常，已被安全拦下，线上保持旧版（预期行为） |
| 部署步骤 401/403 | Cloudflare API Token 权限不对，需含 `Cloudflare Pages:Edit` |
| 部署报找不到项目 | 确认项目名 `ev-specs`、分支 `main` 未变 |

---

## 七、当前线上状态（不受本次改动影响）

- 主域 `https://chargespecs.com`、www、旧域 `ev-specs.pages.dev` 均可访问
- 1200 规格页 + 计算器 + 隐私/关于/联系/条款四件套
- canonical / sitemap 全部指向 `chargespecs.com`，无 `.html` 跳转
- GSC 所有权已验证，`https://chargespecs.com/sitemap.xml` 已提交
- 联系邮箱 `phyzhenxi@gmail.com`

**挂广告前剩余**：等 4-8 周收录稳定 → 申请 AdSense（合规页已就位）。
