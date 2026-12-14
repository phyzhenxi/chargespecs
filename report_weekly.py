#!/usr/bin/env python3
"""chargespecs.com 每周统计报告（零第三方依赖，仅用标准库）

数据来源：
  1) Google Search Console API —— 已索引页数、展示量、点击量、平均排名、Top 查询
  2) Cloudflare GraphQL Analytics —— 请求数/带宽（可选，需带 Analytics:Read 的 token）

凭证全部从 .env 读取（已在 .gitignore，不入库）：
  GSC_CLIENT_ID / GSC_CLIENT_SECRET / GSC_REFRESH_TOKEN —— 由 gsc_auth.py 写入
  CLOUDFLARE_ANALYTICS_TOKEN —— 可选，用于拉取访问量；不填则跳过访问量部分
  ALERT_WEBHOOK —— 可选，报告推送到企业微信/钉钉机器人

用法：
  python report_weekly.py            # 打印报告到 stdout
  python report_weekly.py --notify   # 同时推送到 webhook
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SITE = "https://chargespecs.com"
SITE_URL_ENC = urllib.parse.quote(SITE, safe="")  # GSC API 要求 URL 编码
TOKEN_URL = "https://oauth2.googleapis.com/token"
GSC_BASE = "https://www.googleapis.com/webmasters/v3/sites"
CF_GRAPHQL = "https://api.cloudflare.com/client/v4/graphql"
CF_ACCOUNT = "ebf03aa7c3a9567b4af742315e829390"
CF_ZONE_HOST = "chargespecs.com"


def load_env(path=None):
    env = {}
    p = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(p):
        return env
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def gsc_access_token(env):
    """用 refresh_token 换取 access_token。"""
    required = ("GSC_CLIENT_ID", "GSC_CLIENT_SECRET", "GSC_REFRESH_TOKEN")
    missing = [k for k in required if not env.get(k)]
    if missing:
        return None, f"GSC 凭证缺失: {', '.join(missing)}（先运行 gsc_auth.py）"
    data = urllib.parse.urlencode({
        "client_id": env["GSC_CLIENT_ID"],
        "client_secret": env["GSC_CLIENT_SECRET"],
        "refresh_token": env["GSC_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(
        TOKEN_URL, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        tok = json.load(urllib.request.urlopen(req, timeout=30))
        return tok["access_token"], None
    except Exception as e:
        return None, f"refresh token 换取 access_token 失败: {str(e)[:120]}"


def gsc_query(token, start, end, dimensions, row_limit=100, aggregation="total"):
    """调用 GSC Search Analytics API。"""
    body = json.dumps({
        "startDate": start,
        "endDate": end,
        "dimensions": dimensions,
        "type": "web",
        "rowLimit": row_limit,
        "aggregationType": aggregation,
    }).encode()
    url = f"{GSC_BASE}/{SITE_URL_ENC}/searchAnalytics/query"
    req = urllib.request.Request(
        url, data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def listed_urls(token, start, end, cap=50000):
    """统计报告期内产生过展示的 URL 数（≈被 Google 发现/索引的页面）。"""
    seen = set()
    for agg in ("byPage", "byProperty"):
        try:
            d = gsc_query(token, start, end, ["page"], row_limit=cap, aggregation=agg)
            for row in d.get("rows", []):
                seen.add(row["keys"][0])
        except Exception:
            continue
    return seen


def cf_zone_id(token):
    """根据主机名查 Cloudflare zone id。"""
    q = json.dumps({"query":
        f'{{ viewer {{ zones(filter: {{zoneHost: "{CF_ZONE_HOST}"}}) {{ id }} }} }}'
    }).encode()
    req = urllib.request.Request(
        CF_GRAPHQL, data=q,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    try:
        return d["data"]["viewer"]["zones"][0]["id"]
    except (KeyError, IndexError, TypeError):
        return None


def cf_requests(token, zone_id, start_dt, end_dt):
    """查询按天聚合的请求数与带宽。"""
    gql = """query($zone: String!, $start: Time!, $end: Time!) {
      viewer {
        zones(filter: {zoneTag: $zone}) {
          httpRequestsAdaptiveGroups(
            filter: {datetime_geq: $start, datetime_lt: $end, requestSource: "traffic"}
            limit: 500
            orderBy: [datetime_DESC]
          ) {
            dimensions { date: datetime }
            sum { requests, bytes }
          }
        }
      }
    }"""
    variables = {
        "zone": zone_id,
        "start": start_dt.strftime("%Y-%m-%dT00:00:00Z"),
        "end": end_dt.strftime("%Y-%m-%dT00:00:00Z"),
    }
    req = urllib.request.Request(
        CF_GRAPHQL, data=json.dumps({"query": gql, "variables": variables}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        d = json.load(r)
    if d.get("errors"):
        raise RuntimeError(str(d["errors"])[:150])
    try:
        groups = d["data"]["viewer"]["zones"][0]["httpRequestsAdaptiveGroups"]
    except (KeyError, IndexError, TypeError):
        groups = []
    total_req = sum(g["sum"]["requests"] for g in groups)
    total_bytes = sum(g["sum"]["bytes"] for g in groups)
    return total_req, total_bytes, len(groups)


def notify(env, text):
    url = env.get("ALERT_WEBHOOK", "")
    if not url:
        return False
    try:
        payload = json.dumps({"msgtype": "text", "text": {"content": text}}).encode()
        req = urllib.request.Request(url, data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notify", action="store_true", help="推送到 ALERT_WEBHOOK")
    ap.add_argument("--days", type=int, default=7, help="统计窗口天数（默认 7）")
    args = ap.parse_args()

    env = load_env()
    now = datetime.now(timezone.utc)
    end_date = (now - timedelta(days=2)).date()      # GSC 数据延迟约 2 天
    start_date = end_date - timedelta(days=args.days - 1)
    s, e = start_date.isoformat(), end_date.isoformat()

    lines = []
    lines.append(f"=== {SITE} 每周统计报告 ===")
    lines.append(f"统计区间: {s} ~ {e}（UTC，GSC 数据延迟约2天）")
    lines.append("")

    # ---- GSC 部分 ----
    token, err = gsc_access_token(env)
    if err:
        lines.append(f"[GSC] 跳过：{err}")
    else:
        try:
            totals = gsc_query(token, s, e, [], row_limit=1)
            t = (totals.get("rows") or [{}])[0]
            clicks = t.get("clicks", 0)
            impressions = t.get("impressions", 0)
            ctr = t.get("ctr", 0)
            position = t.get("position", 0)
            lines.append("[Google Search Console]")
            lines.append(f"  展示量 Impressions : {impressions:,}")
            lines.append(f"  点击量 Clicks      : {clicks:,}")
            lines.append(f"  点击率 CTR         : {ctr*100:.2f}%")
            lines.append(f"  平均排名 Position  : {position:.1f}")

            urls = listed_urls(token, s, e)
            lines.append(f"  报告期内有展示的URL: {len(urls):,} 个（≈已被 Google 发现/索引）")

            top = gsc_query(token, s, e, ["query"], row_limit=10)
            rows = top.get("rows", [])
            if rows:
                lines.append("  Top 查询词:")
                for row in rows[:8]:
                    kw = row["keys"][0][:40]
                    lines.append(f"    - {kw}: {row.get('impressions',0)} 展示 / {row.get('clicks',0)} 点击")
        except Exception as ex:
            lines.append(f"[GSC] 查询失败: {str(ex)[:160]}")

    lines.append("")

    # ---- Cloudflare 访问量部分（可选） ----
    cf_token = env.get("CLOUDFLARE_ANALYTICS_TOKEN", "")
    if not cf_token:
        lines.append("[Cloudflare 访问量] 跳过：未配置 CLOUDFLARE_ANALYTICS_TOKEN")
        lines.append("  （在 Pages 项目启用 Web Analytics 后，可到 Dashboard 直接查看）")
    else:
        try:
            zid = cf_zone_id(cf_token)
            if not zid:
                lines.append("[Cloudflare] 跳过：未找到该域名的 zone")
            else:
                start_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)
                end_dt = datetime.combine(end_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
                reqs, byts, days = cf_requests(cf_token, zid, start_dt, end_dt)
                lines.append("[Cloudflare 访问量]")
                lines.append(f"  请求数 Requests    : {reqs:,}（约 {days} 天数据）")
                lines.append(f"  传输量 Bandwidth   : {byts/1024/1024:.1f} MB")
        except Exception as ex:
            lines.append(f"[Cloudflare] 查询失败: {str(ex)[:160]}")

    report = "\n".join(lines)
    print(report)

    if args.notify:
        ok = notify(env, report)
        print(f"\n[webhook] {'推送成功' if ok else '推送失败或未配置'}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
