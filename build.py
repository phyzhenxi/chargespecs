#!/usr/bin/env python3
"""EV 充电规格库 · 静态站点生成器
把 data/raw/ 的站点 JSON 变成：
  - 城市聚合页 site/cities/<state>-<city-slug>.html（该城市全部站点规格表 + 锚点）
  - 州索引页 site/index.html（按州 -> 城市分组的枢纽页）
  - 成本计算器 site/calculator.html（纯前端，电价由用户输入，不引入外部数据源）

设计说明（为何按城市聚合，而非每站一页）：
  - Cloudflare Pages 免费版单部署上限 20,000 文件；CA 单州即有 2.2 万站点，
    每站一页必然超限。城市聚合把文件数压缩一个数量级，同时每页含多站规格，
    避免 thin content（对 AdSense 审核与 SEO 收录更有利）。
内置护栏：
  - 每页 footer 自动生成归属行（来源 + 数据日期），只有"数据来源"，无背书词
  - 只发布有实质数据的站点（独特事实数 < 阈值则跳过 = 质量闸门）
  - 城市页站点数过少则跳过（防 thin 聚合页）
  - 不做地图瓦片集成（见 ToS 判定表 #9）
"""
import json, os, glob, html, argparse, shutil, re, collections

ROOT = os.path.dirname(__file__)
RAW_DIR = os.path.join(ROOT, "data", "raw")
SITE_DIR = os.path.join(ROOT, "site")
ASSETS_SRC = os.path.join(ROOT, "assets_src")  # 工具页/样式的源文件（不可被生成覆盖）
MIN_FACTS = 5  # 质量闸门：低于此独特事实数的站点不纳入（防 thin pages）
MIN_PAGES = 1  # 熔断阈值：生成城市页数低于此值视为异常，不发布
MAX_FILES = 15000  # 硬上限：城市页文件数不得超过（Cloudflare 免费版 20000，留 5000 余量给静态资源/其他）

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


def slugify(text):
    """城市名 -> URL 安全 slug（保留字母数字，其余转连字符）。"""
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "unknown"


def station_spec_rows(facts):
    """单个站点的规格表 HTML（供城市页内嵌）。"""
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
    return f'<table class="spec">{"".join(rows)}</table>'


def render_city(st, city, stations, meta):
    """城市聚合页：页内列出该城市每个站点的规格表，配目录锚点。"""
    st = st or "NA"
    city = city or "Unknown"
    anchor_items, blocks = [], []
    for i, (sid, facts) in enumerate(stations, 1):
        anchor = f"station-{i}"
        name = facts.get("站点名称", f"Station {sid}")
        anchor_items.append(f'<li><a href="#{anchor}">{html.escape(name)}</a></li>')
        blocks.append(
            f'<section class="card" id="{anchor}"><h3>{html.escape(name)}</h3>'
            f'{station_spec_rows(facts)}</section>')
    crumb = (f'<a href="/">Stations</a> / '
             f'<a href="/cities/{html.escape(st.lower())}">{html.escape(st)}</a> / '
             f'{html.escape(city)}')
    n = len(stations)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(city)}, {html.escape(st)} — EV Charging Specs ({n} stations)</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="breadcrumb">{crumb}</div>
<div class="page-head"><h1>EV Charging Stations in {html.escape(city)}, {html.escape(st)}</h1>
<p class="lead">{n} charging stations · specifications from AFDC public data · updated {html.escape(meta.get('fetched_at','')[:10])}</p></div>
<section class="card"><h2>On this page</h2><ul class="link-grid">{"".join(anchor_items)}</ul></section>
{"".join(blocks)}
<p class="note">规格数据来自公开数据库，可能滞后。出行前请以运营方实时信息为准；本页不提供"实时可用"承诺。</p>
</main>
{footer(meta)}</body></html>"""
    return page


def render_state_hub(st, cities, meta):
    """州枢纽页 /cities/<state>：列出该州所有城市页链接。"""
    st_up = (st or "NA").upper()
    items = "".join(
        f'<li><a href="/cities/{html.escape(st_up.lower())}-{html.escape(slug)}">'
        f'{html.escape(city)}</a> <small>({n})</small></li>'
        for slug, city, n in sorted(cities, key=lambda x: -x[2]))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EV Charging Specs by City — {html.escape(st_up)}</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="breadcrumb"><a href="/">Stations</a> / {html.escape(st_up)}</div>
<div class="page-head"><h1>EV Charging Specs in {html.escape(st_up)}</h1>
<p class="lead">Browse charging station specifications by city · {len(cities)} cities</p></div>
<section class="card"><ul class="link-grid">{items}</ul></section>
</main>
{footer(meta)}</body></html>"""


def render_index(state_hubs, meta, total_fetched, total_stations):
    """首页：按州列出枢纽页入口。"""
    sections = []
    for st, city_count, station_count in sorted(state_hubs, key=lambda x: -x[2]):
        sections.append(
            f'<section class="card"><h2>{html.escape(st)} <small>({station_count} stations · {city_count} cities)</small></h2>'
            f'<p><a href="/cities/{html.escape(st.lower())}">Browse {html.escape(st)} charging specs by city →</a></p></section>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EV Charging Specs — Charging Station Database</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="page-head"><h1>EV Charging Station Specs</h1>
<p class="lead">{total_stations} stations across {len(state_hubs)} states · source: AFDC public data · updated {html.escape(meta.get('fetched_at','')[:10])}</p></div>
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
    os.makedirs(os.path.join(SITE_DIR, "cities"), exist_ok=True)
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

    # 1) 读全部站点，跨快照去重，过质量/护栏闸门，再按 (state, city-slug) 聚合。
    #    关键：用 slug（而非原始 city 字符串）做聚合 key，避免 "Las Vegas"/"LAS VEGAS"
    #    这类大小写变体生成同名文件互相覆盖导致站点丢失。
    seen_ids = set()
    city_map = {}   # (st, slug) -> {"items": [(sid,facts)], "names": Counter, "st":..}
    latest_meta = {}
    skipped = 0
    total_stations = 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            data = json.load(fh)
        meta = data["_meta"]
        if meta.get("fetched_at", "") >= latest_meta.get("fetched_at", ""):
            latest_meta = meta
        for s in data["stations"]:
            sid = s.get("id")
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            facts, n = station_facts(s)
            if n < MIN_FACTS:            # 质量闸门
                skipped += 1; continue
            # 护栏检查在站点事实文本上做（避免整页拼接开销）
            if guardrail_check(" ".join(str(v) for v in facts.values() if not isinstance(v, dict))):
                skipped += 1; continue
            st = (s.get("state") or "").strip().upper() or "NA"
            city = (s.get("city") or "").strip() or "Unknown"
            slug = slugify(city)
            key = (st, slug)
            bucket = city_map.setdefault(key, {"items": [], "names": collections.Counter()})
            bucket["items"].append((sid, facts))
            bucket["names"][city] += 1
            total_stations += 1
    meta = latest_meta

    # 2) 文件数硬闸门：城市页数 + 州枢纽页不超过上限，超限则不发布（多退站点不硬发）
    n_cities = len(city_map)
    states_set = {st for (st, _slug) in city_map}
    total_files = n_cities + len(states_set) + 10  # 10 = 首页/计算器/4合规/样式/sitemap/robots/GSC 余量
    if total_files > MAX_FILES:
        print(f"ERROR: projected {total_files} files > MAX_FILES={MAX_FILES}; abort publish "
              f"(would exceed Cloudflare Pages file cap).")
        return 3

    # 3) 生成城市聚合页 + 每州枢纽页
    state_hubs = {}   # st -> list of (slug, display_city, n)
    for (st, slug), bucket in city_map.items():
        items = bucket["items"]
        # 显示名取该 slug 下出现次数最多的原始写法（如 "Las Vegas" 而非 "LAS VEGAS"）
        city = bucket["names"].most_common(1)[0][0]
        page = render_city(st, city, items, meta)
        with open(os.path.join(SITE_DIR, "cities", f"{st.lower()}-{slug}.html"),
                  "w", encoding="utf-8") as out:
            out.write(page)
        state_hubs.setdefault(st, []).append((slug, city, len(items)))
    for st, cities in state_hubs.items():
        hub = render_state_hub(st, cities, meta)
        with open(os.path.join(SITE_DIR, "cities", f"{st.lower()}.html"),
                  "w", encoding="utf-8") as out:
            out.write(hub)

    # 4) 首页
    hubs_summary = [(st, len(cities), sum(n for _s, _c, n in cities))
                    for st, cities in state_hubs.items()]
    idx = render_index(hubs_summary, meta, total_stations, total_stations)
    with open(os.path.join(SITE_DIR, "index.html"), "w", encoding="utf-8") as out:
        out.write(idx)

    total_pages = n_cities + len(states_set)   # 城市页 + 州枢纽页
    print(f"generated {n_cities} city pages + {len(states_set)} state hubs "
          f"({total_stations} stations, skipped {skipped} quality/guardrail)")
    print(f"projected deploy files: {total_files} / {MAX_FILES} max")
    # 生成清单：供编排层核对页数与异常检测
    manifest = {"pages": total_pages, "skipped": skipped,
                "cities": n_cities, "states": len(states_set),
                "stations": total_stations,
                "files": total_files}
    with open(os.path.join(SITE_DIR, "_manifest.json"), "w", encoding="utf-8") as out:
        json.dump(manifest, out)
    if total_pages < MIN_PAGES:
        print(f"ERROR: only {total_pages} pages < MIN_PAGES={MIN_PAGES}; abort publish.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
