# Cloudflare Pages 部署指南（EV 充电规格库）

## ✅ 当前部署状态（已完成 2026-12-11）

- **主域名**：https://chargespecs.com （自定义域名，已验证 HTTP 200）
- **www**：https://www.chargespecs.com （canonical 统一指向主域）
- **保留旧域**：https://ev-specs.pages.dev （仍可访问）
- **项目名**：`ev-specs`，Cloudflare 账号 `phyzhenxi@gmail.com`
- **已部署**：1200 规格页 + 计算器 + 合规四件套 + sitemap(1206 URL) + robots + `_headers`
- **canonical / sitemap**：已全部指向 `https://chargespecs.com`，非占位符，URL 无 `.html`
- **GSC**：所有权已验证，sitemap 已提交
- **部署方式**：GitHub Actions → Wrangler 直传（云端，见下）

> 手动补部署：`npx wrangler pages deploy site --project-name=ev-specs --branch=main`

### 每日全自动部署（云端 GitHub Actions）

本地 Windows 计划任务方案**已废弃**，改为 `.github/workflows/daily.yml` 每天 UTC 06:00（北京 14:00）云端运行。
完整交接步骤见 **`CLOUD_SETUP.md`**。要点：

1. 把仓库推到 GitHub（本地 git 已初始化并完成首次提交）。
2. 仓库 Settings → Secrets → Actions，新增 **2 个必需 Secret**：
   - `NLR_API_KEY` = 本地 `.env` 里的 40 字符 key
   - `CLOUDFLARE_API_TOKEN` = https://dash.cloudflare.com/profile/api-tokens → 用「Edit Cloudflare Workers」模板创建（含 Pages:Edit）
3. `BASE_URL` / `GSC_TOKEN` / `EV_STATES` / `EV_PAGES` **已写死为生产默认值**（`https://chargespecs.com` 等），**无需再配 Variables**。
4. Actions → Run workflow 勾 **Force** 做首次验证。

> 注意：`CLOUDFLARE_ACCOUNT_ID` 已写死在 workflow；wrangler 的 OAuth token 只有 `zone(read)`
> 权限（DNS 写入曾 403），CI 部署**必须**用显式创建的 API Token。

## 部署前必须知道的两件事

1. **不能用拖拽上传**：`site/` 有 1207 个文件，Cloudflare 拖拽上传上限是 1000 个文件。只能用 Wrangler CLI（上限 20000）或 Git 集成。
2. **先定域名，再生成产物**：canonical 和 sitemap 依赖 `BASE_URL`。未设置时会退回占位符 `https://example.com`，直接用它上线会导致全站 canonical 指向错误域名。
   **现已配置完成**：本地 `.env` 与云端 `daily.yml` 均为 `https://chargespecs.com`。

推荐顺序（已完成）：**先部署拿到 `pages.dev` 免费域名 → 买自定义域名并绑定 → 以 `chargespecs.com` 为 BASE_URL 重新打包 → 重新部署**。

### pages.dev 域名怎么来（不用申请）

`pages.dev` 子域名是**创建 Pages 项目时自动分配的**，不需要单独注册、购买或申请：

- **命令行**：`wrangler pages project create ev-specs --production-branch main` → 自动得到 `https://ev-specs.pages.dev`（若名字被占用会加随机后缀）。
- **网页**：Dashboard → Workers & Pages → Create → 走完任一部署方式 → 项目主页的 **Production URL** 就是它。

只要有一个免费 Cloudflare 账号即可，无需付费套餐。首次部署成功后立即可公网访问，自带 HTTPS 证书与 CDN。拿到后在项目 **Settings → Domains & Routes**（或概览页）可随时查看确切域名。

---

## 方式 A：Wrangler CLI 直传（最快，适合首次验证）

### 1. 安装并登录

```bash
npm install -g wrangler
wrangler login        # 打开浏览器授权 Cloudflare 账号
```

### 2. 创建项目并部署

```bash
cd ev-poc
npx wrangler pages project create ev-specs --production-branch main

# 先设一个占位 BASE_URL 打包一次（或用后面拿到的 pages.dev 域名）
python build.py --raw-dir data/raw --site-dir site
python deploy_pack.py --site-dir site

# 部署 site/ 整个目录
npx wrangler pages deploy site --project-name=ev-specs
```

成功后输出生产地址：`https://ev-specs.pages.dev`（若名字被占用会加随机后缀）。

### 3. 用正式域名重新打包并重新部署

```bash
BASE_URL=https://chargespecs.com python deploy_pack.py --site-dir site
npx wrangler pages deploy site --project-name=ev-specs
```

### 4. 后续每次更新

**已由 GitHub Actions 云端自动完成**（`daily.yml`），无需手动执行。
本方式 A 仅用于本地临时调试 / 手动补部署。

---

## 方式 B：GitHub Actions 云端全自动（当前采用）

> 早期曾考虑「Cloudflare Git 集成监听 push 自动部署」，但那样要求 `site/` 入库、
> 每天 1200 个文件全量 diff。现已改为 **GitHub Actions 直传 Wrangler**：
> 云端每天重新生成 → 校验 → 部署，`site/` 不入库，仓库只存代码与闸门基线。

详见 **`CLOUD_SETUP.md`**。仓库配置要点：

- **2 个必需 Secret**：`NLR_API_KEY`、`CLOUDFLARE_API_TOKEN`
- **可选 Secret**：`ALERT_WEBHOOK`
- **Variables 全部可省略**，`daily.yml` 已内置生产默认值：

| Variable | 默认值 |
|---|---|
| `BASE_URL` | `https://chargespecs.com` |
| `GSC_TOKEN` | `googlecad6fdab1d9f5800.html` |
| `EV_STATES` | `CA,NV` |
| `EV_PAGES` | `1200` |

`.gitignore` 已排除 `.env`、`node_modules/`、`.wrangler/`、日志与生成产物，
确保密钥与 244M 依赖不会上传。

---

## 绑定自定义域名（已完成）

`chargespecs.com` 已在 Cloudflare Registrar 购入并绑定，详见 **`DOMAIN_SETUP.md`**。
DNS 记录：`@` 与 `www` 两条 CNAME → `ev-specs.pages.dev`（Proxied 橙云）。
全站 canonical / sitemap 已指向 `https://chargespecs.com`，www 的 canonical 统一指向主域避免重复内容。

---

## 上线后：GSC 与 AdSense（当前进度）

- ✅ **GSC 验证**：已完成（HTML 文件 `googlecad6fdab1d9f5800.html`），token 已写入 `.env` 的 `GSC_TOKEN`，云端 workflow 也内置同一值，每次重建自动生成验证文件，不会掉验证。
- ✅ **提交 sitemap**：已提交 `https://chargespecs.com/sitemap.xml`（1206 条 URL）。
- ⏳ **观察收录**：等 2-4 周。PoC 阶段新站前 3–6 个月大概率零收入，属正常。
- ⏳ **接 AdSense**：等收录稳定（4-8 周）、有自然流量后再申请；合规四件套已就位。

---

## 护栏提醒（与部署相关）

- `site/_headers` 已含安全头与缓存策略，Cloudflare Pages 原生支持，无需额外配置。
- 数据异常时 `pipeline.py` 返回非零并保留线上站点；`daily.yml` 只在**真正发布**时才部署，异常时线上零改动。
- 部署前有 Sanity check：canonical 非占位符、sitemap 无 `.html`、GSC 验证文件存在、页数 >100，任一失败即中止。
- 若某次部署损坏了站点，Cloudflare 项目页可一键回滚到历史部署。
