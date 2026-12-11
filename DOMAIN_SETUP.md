# 自定义域名绑定（EV Specs）— 已完成

## 当前状态（2026-12-11）
- ✅ 域名 `chargespecs.com` 已在 Cloudflare Registrar 购入（约 $11.17/年，免费 WHOIS）
- ✅ Pages 项目 `ev-specs` 已绑定 `chargespecs.com` 与 `www.chargespecs.com`
- ✅ 全站 canonical / sitemap / 内链已改为指向 `https://chargespecs.com`（1200 规格页 + 6 个静态页）
- ✅ 线上实测：`https://chargespecs.com` 与 `https://www.chargespecs.com` 均 HTTP 200，内容/canonical/合规页/sitemap 全部正确
- ✅ `ev-specs.pages.dev` 仍照常服务
- ✅ GSC 所有权已验证（HTML 文件方式）
- ✅ sitemap `https://chargespecs.com/sitemap.xml` 已提交，进入收录队列
- ✅ 每日自动更新已改为 **GitHub Actions 云端方案**（见 `CLOUD_SETUP.md`），本地计划任务已废弃

## 域名与部署信息
| 项 | 值 |
|---|---|
| 主域名 | `https://chargespecs.com` |
| www | `https://www.chargespecs.com`（canonical 统一指向主域，避免重复内容） |
| 旧域名 | `https://ev-specs.pages.dev`（保留，可继续访问） |
| Pages 项目 | `ev-specs` |
| CNAME | `@` 和 `www` → `ev-specs.pages.dev`（Proxied 橙云） |
| zone id | `a361729567e6149179771a5da27be978` |

## DNS 记录（已在 Cloudflare 配置）
| Type | Name | Target | Proxy |
|---|---|---|---|
| CNAME | `@` | `ev-specs.pages.dev` | Proxied ☁️ |
| CNAME | `www` | `ev-specs.pages.dev` | Proxied ☁️ |

## 绑定命令（备查，已完成）
```bash
python bind_domain.py chargespecs.com
```
它会：校验 zone → Pages 绑定 apex+www → 回填 `.env` BASE_URL → 重新生成 canonical/sitemap → 原子发布 → 部署 → 验证。
注：DNS CNAME 需手动在 Cloudflare Dashboard 添加（wrangler OAuth token 无 DNS 写权限），Pages 不会自动建 CNAME。

## GSC 验证（已完成）
- 验证文件名：`googlecad6fdab1d9f5800.html`
- 已写入 `.env` 的 `GSC_TOKEN`，且**云端 workflow 也内置同一默认值**，每次重建自动生成验证文件，不会掉验证
- 线上实测：主域与 www 均返回 200，内容精确为 `google-site-verification: googlecad6fdab1d9f5800.html`
- ✅ 所有权已在 Search Console 验证通过
- ✅ sitemap `https://chargespecs.com/sitemap.xml` 已提交（1206 条 URL）

## 挂广告前剩余清单
- [ ] 完成云端部署交接：推送 GitHub 仓库 + 配 2 个 Secret + 勾 Force 跑首次验证（见 `CLOUD_SETUP.md`）
- [ ] 等 4-8 周收录稳定
- [ ] 申请 AdSense（审核 3-14 天；合规四件套已就位）
- [ ] 通过后先低密度挂 2-3 个广告位

> 注：`BASE_URL` 等公开配置已写死在 `daily.yml`，**无需再配 GitHub Variables**；
> 只需 `NLR_API_KEY` 与 `CLOUDFLARE_API_TOKEN` 两个 Secret。
