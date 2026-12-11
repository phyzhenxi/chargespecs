#!/usr/bin/env python3
"""EV 充电规格库 · 静态站点生成器
把 data/raw/ 的站点 JSON 变成：
  - 每站规格页 site/stations/<id>.html（表格化规格 + 独特数据模块）
  - 州索引页 site/index.html（按网络/接口分组的枢纽页）
  - 成本计算器 site/calculator.html（纯前端，电价由用户输入，不引入外部数据源）
内置护栏：
  - 每页 footer 自动生成归属行（来源 + 数据日期），只有"数据来源"，无背书词
  - 只发布有实质数据的页面（独特事实数 < 阈值则跳过 = 质量闸门）
  - 不做地图瓦片集成（见 ToS 判定表 #9）
"""
import json, os, glob, html, argparse, shutil

ROOT = os.path.dirname(__file__)
RAW_DIR = os.path.join(ROOT, "data", "raw")
SITE_DIR = os.path.join(ROOT, "site")
ASSETS_SRC = os.path.join(ROOT, "assets_src")  # 工具页/样式的源文件（不可被生成覆盖）
MIN_FACTS = 5  # 质量闸门：低于此独特事实数的站点不生成页面（防 thin pages）
MIN_PAGES = 1  # 熔断阈值：生成页数低于此值视为异常，不发布

CONNECTOR_LABEL = {
    "J1772": "J1772 (Level 2)", "J1772COMBO": "CCS Combo (DC Fast)",
    "CHADEMO": "CHAdeMO (DC Fast)", "TESLA": "Tesla", "J3271": "J3400/NACS",
    "NEMA515": "NEMA 5-15", "NEMA520": "NEMA 5-20", "NEMA1450": "NEMA 14-50",
}
BLACKLIST = ["official", "certified", "endorsed", "partnership", "官方", "认证", "推荐", "合作"]


def station_facts(s):
    """从原始记录抽取独特事实（可验证字段），返回 (facts_dict, count)."""
    facts = {}
    if s.get("station_name"): facts["站点名称"] = s["station_name"]
    if s.get("street_address") and s.get("city"):
        facts["位置"] = f"{s['street_address']}, {s['city']}, {s.get('state','')} {s.get('zip','')}"
    if s.get("ev_network"): facts["充电网络"] = s["ev_network"].replace("_", " ").title()
    # 接口与功率：从 ev_charging_units 汇总每个接口的 power_kw 与端口数
    connectors = {}
    for u in s.get("ev_charging_units", []):
        lvl = u.get("charging_level", "")
        for cname, cval in (u.get("connectors") or {}).items():
            kw = cval.get("power_kw")
            ports = cval.get("port_count", 0)
            if ports and ports > 0:
                key = CONNECTOR_LABEL.get(cname, cname)
                if key not in connectors or (kw and not connectors[key].get("kw")):
                    connectors[key] = {"kw": kw, "ports": ports, "level": lvl}
    if connectors: facts["接口与功率"] = connectors
    if s.get("access_days_time"): facts["开放时间/权限"] = s["access_days_time"]
    if s.get("date_last_confirmed"): facts["数据最后确认"] = s["date_last_confirmed"]
    if s.get("facility_type"): facts["场所类型"] = s["facility_type"].replace("_", " ").title()
    if s.get("status_code"): facts["状态"] = {"E":"可用","P":"规划中","T":"暂不可用"}.get(s["status_code"], s["status_code"])
    return facts, len(facts)


def site_header(current):
    """统一顶部导航。使用无扩展名绝对路径，避免 Cloudflare Pages 的 .html→308 跳转。
    current: 'stations' | 'calculator' | ''. """
    def mark(key):
        return ' aria-current="page"' if key == current else ''
    return f"""<header class="site-header"><div class="wrap header-inner">
<a class="brand" href="/">EV Specs<span class="brand-sub">Charging station database</span></a>
<nav class="main-nav" aria-label="Primary">
<a href="/"{mark('stations')}>Stations</a>
<a href="/calculator"{mark('calculator')}>Calculator</a>
<a href="/about">About</a>
<a href="/#data-source">Data source</a>
</nav></div></header>"""


LEGAL_NAV = ('<nav class="legal-nav" aria-label="Legal">'
             '<a href="/privacy">Privacy</a><a href="/about">About</a>'
             '<a href="/contact">Contact</a><a href="/terms">Terms</a></nav>')


def footer(meta):
    src = html.escape(meta.get("source_line", "Source: U.S. DOE Alternative Fuels Data Center."))
    date = meta.get("fetched_at", "")[:10]
    return (f'<footer class="src wrap" id="data-source">{LEGAL_NAV}'
            f'数据：AFDC（美国能源部开放数据，可用于任何目的） · '
            f'抓取日期 {html.escape(date)} · <span title="{src}">来源说明</span></footer>')


def guardrail_check(text):
    """护栏：正文不得出现背书/认证类措辞。"""
    low = text.lower()
    hits = [w for w in BLACKLIST if w.lower() in low]
    return hits


def render_station(s, facts, meta):
    rows = []
    for k, v in facts.items():
        if k == "接口与功率":
            items = []
            for name, d in v.items():
                kw = f"{d['kw']} kW" if d.get("kw") else "功率未公开"
                items.append(f"<li>{html.escape(name)}：{html.escape(kw)} · {d['ports']} 口 · {html.escape(d.get('level',''))}</li>")
            val = "<ul>" + "".join(items) + "</ul>"
        else:
            val = html.escape(str(v))
        rows.append(f"<tr><th>{html.escape(k)}</th><td>{val}</td></tr>")
    net = facts.get("充电网络", "")
    crumb = f'<a href="/">Stations</a> / {html.escape(net)}' if net else '<a href="/">Stations</a>'
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(facts.get('站点名称','Station'))} — EV Charging Specs</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('')}
<main class="wrap">
<div class="breadcrumb">{crumb}</div>
<div class="page-head"><h1>{html.escape(facts.get('站点名称','Station'))}</h1></div>
<section class="card"><table class="spec">{"".join(rows)}</table></section>
<p class="note">规格数据来自公开数据库，可能滞后。出行前请以运营方实时信息为准；本页不提供"实时可用"承诺。</p>
</main>
{footer(meta)}</body></html>"""
    return page


def render_index(groups, meta, total_fetched):
    sections = []
    for gname, urls in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        links = "".join(f'<li><a href="/stations/{u}">{html.escape(n)}</a></li>' for u, n in urls[:50])
        sections.append(f'<section class="card"><h2>{html.escape(gname)} <small>({len(urls)})</small></h2><ul class="link-grid">{links}</ul></section>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EV Charging Specs — {html.escape(meta.get('state',''))}</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="page-head"><h1>EV Charging Station Specs</h1>
<p class="lead">{total_fetched} stations · source: AFDC public data · updated {html.escape(meta.get('fetched_at','')[:10])}</p></div>
{"".join(sections)}
</main>
{footer(meta)}</body></html>"""


def main():
    global RAW_DIR, SITE_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=RAW_DIR)
    ap.add_argument("--site-dir", default=SITE_DIR)
    args = ap.parse_args()
    RAW_DIR, SITE_DIR = args.raw_dir, args.site_dir

    files = glob.glob(os.path.join(RAW_DIR, "stations_*.json"))
    if not files:
        print("ERROR: no raw data in", RAW_DIR); return 2
    os.makedirs(os.path.join(SITE_DIR, "stations"), exist_ok=True)
    os.makedirs(os.path.join(SITE_DIR, "assets"), exist_ok=True)
    # 复制静态资源（工具页 + 样式）——每次生成都带上，防止被原子发布覆盖丢失
    if os.path.isdir(ASSETS_SRC):
        shutil.copy2(os.path.join(ASSETS_SRC, "calculator.html"),
                     os.path.join(SITE_DIR, "calculator.html"))
        shutil.copy2(os.path.join(ASSETS_SRC, "style.css"),
                     os.path.join(SITE_DIR, "assets", "style.css"))
        # 合规页面（AdSense 审核要求：隐私政策为硬性，关于/联系/条款为宜备）
        legal_src = os.path.join(ASSETS_SRC, "legal")
        if os.path.isdir(legal_src):
            for name in ("privacy.html", "about.html", "contact.html", "terms.html"):
                shutil.copy2(os.path.join(legal_src, name),
                             os.path.join(SITE_DIR, name))
        else:
            print("WARN: legal assets missing; compliance pages not copied")
    else:
        print("WARN: assets_src missing; calculator/style not copied")
    total_pages, skipped, groups = 0, 0, {}
    seen_ids = set()   # 跨快照去重（data/raw 可能同时存在 CA 与 CA_NV 等重叠快照）
    for f in files:
        with open(f, encoding="utf-8") as fh:
            data = json.load(fh)
        meta = data["_meta"]
        for s in data["stations"]:
            sid = s.get("id")
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            facts, n = station_facts(s)
            if n < MIN_FACTS:      # 质量闸门
                skipped += 1; continue
            page = render_station(s, facts, meta)
            hits = guardrail_check(page)
            if hits:
                skipped += 1; continue
            with open(os.path.join(SITE_DIR, "stations", f"{s['id']}.html"), "w", encoding="utf-8") as out:
                out.write(page)
            total_pages += 1
            net = facts.get("充电网络", "Unknown")
            groups.setdefault(net, []).append((s["id"], facts.get("站点名称", str(s["id"]))))
    idx = render_index(groups, meta, total_pages)
    with open(os.path.join(SITE_DIR, "index.html"), "w", encoding="utf-8") as out:
        out.write(idx)
    print(f"generated {total_pages} station pages, skipped {skipped} (quality/guardrail)")
    print(f"index groups: {len(groups)} networks")
    # 生成清单：供编排层核对页数与异常检测
    manifest = {"pages": total_pages, "skipped": skipped,
                "networks": len(groups)}
    with open(os.path.join(SITE_DIR, "_manifest.json"), "w", encoding="utf-8") as out:
        json.dump(manifest, out)
    if total_pages < MIN_PAGES:
        print(f"ERROR: only {total_pages} pages < MIN_PAGES={MIN_PAGES}; abort publish.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
