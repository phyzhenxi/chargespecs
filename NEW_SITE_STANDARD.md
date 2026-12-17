# 新站点建站规范（强制检查清单）

> 来源：chargespecs.com 从 0 到上线踩过的全部坑。以后**任何新站点**从第一行代码起就按此执行，
> 不再走"先上线→被 Google 报排除→回头修"的老路。
> 建立于 2026-12-17。

---

## 0. 核心原则

1. **需求侧先行**：开工前先回答"用户为什么要来这个站"，而不只是"我能不能程序化生成页面"。
   批量模板页 + 无增量价值 = Google `scaled content` 打击对象，收录慢、不给排名。
   每个页面必须提供**算出来的结论**或**可执行工具**，不是原始数据搬运。
2. **规范固化在代码里，不靠人记**：所有约束写成 CI 闸门 / sanity check，违规就中止发布、保留线上旧版。
3. **上线必验证**：部署后实测（状态码、canonical、sitemap），不假设"应该好了"。

---

## 1. URL 与索引规范（GSC 三连坑的根治）

- **全站只用无扩展名 URL**：`/cities/nv-las-vegas`，**禁止**站内链、canonical、sitemap 里出现 `.html`。
  Cloudflare Pages 对 `.html` 会返回 308 跳转，造成"备用页面（正确 canonical）"警告。
- **每个可索引页面必须有唯一 canonical**，指向无扩展名绝对 URL（`https://<域名>/...`）。
  www / http / `.html` 变体一律由 canonical 归一到同一规范 URL。
- **必须有真正的 `404.html`** 放在站点根目录：未知路径返回 **404**，绝不能 fallback 成 200 + 首页副本。
  软 404 会污染 GSC 规范判断，产生"Google 选了不同规范网址""被 noindex 排除"等连锁警告。
  404 页**不加 canonical、不进 sitemap**，但要带导航。
- **sitemap 只含规范 URL**：无 `.html`、无 `www`、无 404、无重定向路径；带准确 `lastmod`。
- **robots.txt** 指向 sitemap；`_headers` 设置缓存与安全头。
- **GSC 验证文件**必须在站点根目录、可匿名 200 访问，且**无扩展名版本也可达**（`.html` 会 308）。

---

## 2. 页面粒度与平台限制

- **禁止"一个实体一页"**（本次教训：22,302 个站点 → 22,302 个 HTML，直接撞 Cloudflare 免费版
  **20,000 文件/部署**上限）。改为**按自然维度聚合**（本次按 state+city → 869 页，占上限 4.4%）。
- 建站前先估算**最坏情况下的文件数**，并在 build 里设**硬闸门**（本次 `MAX_FILES=15000`），
  CI sanity check 再设一道（本次 19000）。超限即中止发布，不硬发。
- 聚合 key 用 **slug** 而非原始字符串，并合并大小写等变体（本次 `Las Vegas`/`LAS VEGAS`
  曾同 slug 覆盖，导致站点丢失）；显示名取站点数最多的变体。

---

## 3. 内容质量（避免 thin / scaled content）

- 每页要有**数据算出的结论**：如"47 站有直流快充、494 快充口、273 个 24 小时站、36 个免费站"
  + 一句话判断（适合长途 / 目的地停车），而不是字段罗列。
- 提供至少一个**可执行工具页**（本次 `/finder`：按接口 / 快充 / 免费 / 24h 筛选），
  让用户有主动访问理由。
- **诚信披露数据新鲜度**（"97% 站点过去一年核实过"）——这是官方源不提供的差异点。
- **合规四件套**：privacy / about / contact / terms，页脚可直达（AdSense 审核硬性要求：隐私政策）。
- **背书词黑名单**（official/certified/endorsed/partnership/官方/认证/推荐/合作）在 build 时扫描，命中即跳过该页。

---

## 4. 工具链版本（踩过的版本坑）

- GitHub Actions：`actions/setup-node` 用 **Node 22+**。wrangler 4.x 要求 **Node ≥ 22.12**，
  用 Node 20 会在部署步直接报 `Wrangler requires at least Node.js v22.12.0`。
- **wrangler 锁版本**（本次 `wrangler@4.172.1`），不要 `latest`，避免 runner 环境漂移。
- Cloudflare API Token 需含 **`Account → Cloudflare Pages → Edit`** 权限（"Edit Cloudflare Workers"
  模板不含 Pages 权限）。

---

## 5. CI / Secrets / 发布纪律

- Workflow 开头 **Preflight** 检查所有 Secret 存在，缺失立即失败，不浪费后续步骤。
- 生产参数（域名、数据范围、GSC token、account id）**写死在 workflow**，不依赖手动配的变量，
  防止默认值（如 `example.com`）污染线上。
- 数据抓取量必须与线上一致（本次曾因本地快照 1200 站 vs 云端全量 22,302 站不一致而漏检）——
  **用全量数据做一次本地验证**再上线。
- 闸门基线 `pipeline_state.json` 入库；派生产物（`site/`）不入库。
- **触发部署用 workflow 页的 Run workflow（新 commit），不要点旧 run 的 Re-run**——
  Re-run 永远用触发时的旧 commit，改了代码不会生效（本次踩过两次）。
- 改了**页面生成逻辑**或 404 / sitemap 等静态结构后，必须 **Force rebuild** 重跑并实测。

---

## 6. 上线验证清单（每次部署后逐条实测）

```
[ ] 最新 run 的 commit = 本地 HEAD，且结论 success、各步全绿
[ ] 未知路径（/random-abc、/stations/123 等）返回 HTTP 404，标题为 Page not found
[ ] 关键页全部 200：/ /calculator /finder /cities/<state> /<city> /sitemap.xml 合规页
[ ] sitemap：URL 数合理、无 .html / www / 404，canonical 与内链一致
[ ] 页面决策面板文案准确、背书词 0 命中、数据新鲜度显示正常
[ ] GSC：验证文件 200；提交 sitemap；索引排除报告无新增原因
```

---

## 7. 事故复盘（为什么会踩这些坑）

| 现象 | 根因 | 已固化的规则 |
|---|---|---|
| 页面太丑、无导航 | 模板没统一 header | 统一 `site_header()` 注入、单一 `assets_src/` 源头 |
| `.html` 308 重定向 | Cloudflare 自动跳转 | 全站无扩展名 URL（§1） |
| 部署失败 exit 1 | Node 20 < wrangler 要求 | Node 22 + 锁版本（§4） |
| 20,000 文件超限 | 每站一页 | 聚合页 + 硬闸门（§2） |
| 城市页站点丢失 | slug 覆盖大小写变体 | slug 聚合 + 多数变体命名（§2） |
| GSC 三条排除 | 软 404 + 旧 /stations/ URL | 真 404.html + 干净 sitemap（§1） |
| 修了但没生效 | 点了旧 run 的 Re-run | 用新 commit 的 Run workflow（§5） |
| 推送被拒 | Actions 自动提交基线 | `git rebase origin/main` 再 push |
