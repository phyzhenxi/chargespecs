# EV 充电规格库 · 全自动 PoC（可运行、可无人值守）

这是 #1 方向"2 周 PoC"的骨架，**已从"手动可跑"升级为"全自动可托管"**。核心判据——“可自动更新的结构化页 + 1 个工具能否全自动跑通”——已用真实数据验证通过，并加上了无人值守所需的全部减法护栏。

## 一、现在能做什么（已实测）

- 数据接入：`fetch.py` 直连 `developer.nlr.gov`，分州分页抓取，429/5xx 指数退避重试，原子落盘。
- 自动生成：`build.py` 把结构化字段变成规格页 + 索引枢纽页 + 成本计算器，内置归属行、背书词黑名单、质量闸门（独特事实 < 5 不生成）。
- 无人值守编排：`pipeline.py` 串起完整周期，含三道减法护栏（下方详述）。
- 云端调度：`.github/workflows/daily.yml` 每天 UTC 06:00 自动跑完整周期并部署（**当前方案**）。
- 实测产物：CA + NV 共 1200 个真实站点 → 1200 规格页 + 6 个静态页，已上线 `https://chargespecs.com`。
- 线上状态：自定义域名已绑定、GSC 已验证、sitemap 已提交；合规四件套（隐私/关于/联系/条款）齐备。

## 二、三道减法护栏（已逐一实测通过）

| 护栏 | 触发条件 | 行为 | 测试结果 |
|---|---|---|---|
| ① 无变化跳过 | 数据指纹与上次一致 | 跳过生成/发布，线上零改动 | ✅ index.html 字节级不变 |
| ② 数据骤降拦截 | 站点数较上次跌 >20%，或关键字段缺失率飙升 | 中止，保留线上站点 | ✅ 模拟 10000→400 被拦，退出码 3 |
| ③ 发布异常回滚 | 发布环节抛异常 | 自动回滚到发布前版本 | ✅ 恢复到发布前 LIVE 版 |

**设计原则**：AI 只做减法（暂停 / 回滚 / 保留旧版），绝不自动做加法（恢复 / 解封 / 强发）。异常一律向"冻结"侧倾斜。人工只在 ToS 判定表的 3 项上确认（OCM 许可变更、地图方案、归属措辞），当前 PoC 均未触发。

## 三、目录结构

```
ev-poc/
├── fetch.py                  # 数据接入：分页 + 退避 + 指纹 + 原子写
├── build.py                  # 生成器：规格页 + 索引 + 计算器 + 合规页 + 护栏
├── deploy_pack.py            # 部署打包：canonical / sitemap / JSON-LD / GSC / _headers
├── pipeline.py               # 编排层：抓取→闸门→生成→打包→原子发布→回滚
├── bind_domain.py            # 一次性脚本：自定义域名绑定（已完成）
├── .github/workflows/daily.yml  # ★ 云端每日流水线（GitHub Actions）
├── CLOUD_SETUP.md            # ★ 云端部署交接说明（先看这个）
├── DEPLOY.md                 # Cloudflare Pages 部署参考
├── DOMAIN_SETUP.md           # 域名 / GSC 状态记录
├── .env.example              # key / webhook / 州配置模板
├── .gitignore                # 排除密钥、依赖、生成产物
├── assets_src/               # 站点源模板（计算器 / 样式 / 合规页）
├── data/
│   ├── raw/                  # 线上数据的来源快照（本地，不入库）
│   ├── staging/              # 本轮抓取暂存（不碰线上）
│   ├── pipeline_state.json   # 指纹/站点数/页数基线（入库，供云端闸门比对）
│   └── pipeline.log          # 运行日志
├── site/                     # 当前线上站点（发布产物，云端每日重建，不入库）
├── site_staging/             # 本轮生成暂存
└── site_prev/                # 上一版站点（回滚用）
```

> 本地 Windows 计划任务脚本（`daily_deploy.ps1` 等）已废弃，不入库、不再维护。
> 原因：PowerShell 5.1 在该环境下对 UTF-8 无 BOM 脚本的解码与变量作用域有兼容问题。

## 四、启动全自动：GitHub Actions 云端（唯一方案）

本地计划任务方案已废弃。完整步骤见 **`CLOUD_SETUP.md`**，要点：

1. 把 `ev-poc/` 推到一个 GitHub 仓库（本地 git 已初始化并完成首次提交）。
2. Settings → Secrets and variables → Actions，新增 **2 个必需 Secret**：
   - `NLR_API_KEY` = 正式 key
   - `CLOUDFLARE_API_TOKEN` = 含 `Cloudflare Pages:Edit` 权限的 API Token
3. `BASE_URL` / `GSC_TOKEN` / `EV_STATES` / `EV_PAGES` **已写死为线上生产默认值**，无需配置。
4. Actions → **Run workflow** 勾 **Force** 做首次验证；之后每天 UTC 06:00 自动跑。

工作流负责：抓取 → 闸门 → 生成 → 打包 → 部署到 Cloudflare Pages → 提交闸门基线。
`site/` 为每日重建的派生产物，不入库；回滚靠 Cloudflare 部署历史。

## 五、正式 API key

- 免费注册：https://developer.nlr.gov/signup （即时发放，40 字符）
- 本地放在 `.env` 的 `NLR_API_KEY`；云端放 GitHub Secret `NLR_API_KEY`
- 效果：限流从 DEMO_KEY 的 10 次提升到 **1000 次/小时**，支撑全美抓取
- 正式 key 已到位；未配置会回退 DEMO_KEY（仅够小规模验证）

## 六、复跑与调试

```bash
# 与云端一致的参数（推荐）
python pipeline.py --state CA,NV --pages 1200

python pipeline.py --state CA,NV --pages 1200 --force   # 数据无变化也强制重建
python pipeline.py --state CA,NV --pages 1200 --notify  # 开启告警
python fetch.py --state CA,NV --pages 1200               # 仅抓数据
python build.py --raw-dir data/raw --site-dir site       # 仅生成
```

`--force` 只跳过「数据无变化则跳过生成」这条省资源短路，**不绕过任何安全闸门**。
退出码：`0` 成功/无变化 · `3` 闸门拦下（线上未变）· `4` 异常已回滚 · `5` 配置错误。
所有运行记录在 `data/pipeline.log`。

## 七、验收判据对照（2 周 PoC）

- ✅ 可自动更新的结构化页：三脚本链路 + 护栏已跑通，真实数据验证。
- ✅ 至少 1 个工具：成本计算器（纯前端、电价用户输入、无外部依赖）。
- ✅ 数据异常自动保护：三道减法护栏逐一实测通过。
- ✅ 政策/数据源判定绿：ToS 判定表完成，AFDC/NLR 绿灯，OCM 红源未接入。
- ✅ 部署上线：Cloudflare Pages + 自定义域名 `chargespecs.com`，已验证 HTTP 200。
- ✅ GSC：所有权已验证，sitemap 已提交，进入收录队列。
- ⏳ 全链路无人值守：云端 workflow 已就绪，待推送仓库并配 2 个 Secret 后启动 7 天观察。
- ⏳ 收录率 ≥60%：等 Google 收录 2-4 周后验证。

## 八、下一步（无方向性风险）

1. **完成云端部署**：按 `CLOUD_SETUP.md` 推送仓库 + 配 2 个 Secret，勾 Force 跑首次验证。
2. 等收录稳定（4-8 周）后申请 AdSense，先低密度挂 2-3 个广告位。
3. 扩州：`EV_STATES` 从 `CA,NV` 扩到更多州 / `ALL`，监控字段缺失率与 thin pages 比例。
4. 补深度内容（接口类型科普、选桩指南），降低模板化数据页被判低价值的风险。
5. 人工确认项仅剩 ToS 表的 3 项，且当前均未触发。

**结论**：数据→结构化页→工具→护栏→原子发布→回滚的全自动链路已用真实数据验证。剩下的都是部署与规模化的工程动作，不再有方向性风险。
