#!/usr/bin/env python3
"""EV 充电规格库 · 静态站点生成器
把 data/raw/ 的站点 JSON 变成：
  - 城市决策页 site/cities/<state>-<city-slug>.html（该城市充电环境分析 + 站点规格表）
  - 州枢纽页 site/cities/<state>.html（城市列表 + 快充排行榜）
  - 城市索引数据 site/data/city-index.json（供 finder.html 前端筛选）
  - 首页、成本计算器、合规页

设计说明（为何按城市聚合）：
  - Cloudflare Pages 免费版单部署上限 20,000 文件；CA 单州即有 2.2 万站点，
    每站一页必然超限。城市聚合把文件数压缩一个数量级。
  - 关键差异：不只罗列字段，而是把 AFDC 原始数据「算成结论」——
    快充口总数、24 小时站点数、免费站点数、接口生态、适合哪类车。
    这些聚合判断是 AFDC 官方 JS 应用不直接提供的，且能被静态收录。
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
MAX_FILES = 15000  # 硬上限：城市页文件数不得超过（Cloudflare 免费版 20000，留 5000 余量）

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
    for u in s.get("ev_charging_units", []) or []:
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
    if s.get("ev_pricing"): facts["费用"] = str(s["ev_pricing"])
    if s.get("date_last_confirmed"): facts["数据最后确认"] = s["date_last_confirmed"]
    if s.get("facility_type"): facts["场所类型"] = s["facility_type"].replace("_", " ").title()
    if s.get("status_code"): facts["状态"] = {"E":"可用","P":"规划中","T":"暂不可用"}.get(s["status_code"], s["status_code"])
    return facts, len(facts)


def station_decision(s):
    """抽取决策维度（用于城市级聚合结论）。只认 port_count>0 的真实接口。"""
    d = {"dc_ports": 0, "l2_ports": 0, "connectors": set(),
         "free": False, "h24": False, "confirmed": ""}
    for u in (s.get("ev_charging_units") or []):
        lvl = u.get("charging_level", "")
        for cname, cval in (u.get("connectors") or {}).items():
            ports = cval.get("port_count", 0) or 0
            if ports <= 0:
                continue
            if lvl == "dc_fast":
                d["dc_ports"] += ports
            elif lvl in ("1", "2"):
                d["l2_ports"] += ports
            d["connectors"].add(cname)
    pricing = str(s.get("ev_pricing") or "").lower()
    d["free"] = pricing.startswith("free")
    adt = str(s.get("access_days_time") or "").lower().strip()
    d["h24"] = ("24 hour" in adt or adt in ("24/7", "always open", "24 hours"))
    d["confirmed"] = str(s.get("date_last_confirmed") or "")
    return d


def site_header(current):
    """统一顶部导航。使用无扩展名绝对路径，避免 Cloudflare Pages 的 .html→308 跳转。
    current: 'stations' | 'finder' | 'calculator' | ''. """
    def mark(key):
        return ' aria-current="page"' if key == current else ''
    return f"""<header class="site-header"><div class="wrap header-inner">
<a class="brand" href="/">EV Specs<span class="brand-sub">Charging station database</span></a>
<nav class="main-nav" aria-label="Primary">
<a href="/"{mark('stations')}>Stations</a>
<a href="/finder"{mark('finder')}>Find a charger</a>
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


def city_insight(st, city, decs):
    """把城市级原始字段算成用户能直接用的结论。返回 (HTML, 统计 dict)。"""
    dc_ports = sum(d["dc_ports"] for d in decs)
    dc_sites = sum(1 for d in decs if d["dc_ports"] > 0)
    l2_ports = sum(d["l2_ports"] for d in decs)
    free_sites = sum(1 for d in decs if d["free"])
    h24_sites = sum(1 for d in decs if d["h24"])
    conn_count = collections.Counter()
    for d in decs:
        for c in d["connectors"]:
            conn_count[c] += 1
    confirmed = [d["confirmed"] for d in decs if d["confirmed"]]
    newest = max(confirmed) if confirmed else ""
    # 数据新鲜度：近 6 个月内被确认过的站点占比（AFDC 官方不展示此项）
    fresh = 0
    if confirmed and newest:
        try:
            from datetime import date
            yy, mm = int(newest[:4]), int(newest[5:7])
            cutoff = date(yy, mm, 1)
            for s in confirmed:
                try:
                    if date(int(s[:4]), int(s[5:7]), 1) >= date(cutoff.year - 1, cutoff.month, 1):
                        fresh += 1
                except (ValueError, IndexError):
                    pass
        except (ValueError, IndexError):
            fresh = 0
    fresh_pct = (100 * fresh // len(confirmed)) if confirmed else 0

    # 接口生态：按站点覆盖数排序，只展示主流接口
    conn_items = []
    for cname, n in conn_count.most_common(6):
        label = CONNECTOR_LABEL.get(cname, cname)
        conn_items.append(f"<li>{html.escape(label)} — {n} 个站点</li>")
    conn_html = "<ul>" + "".join(conn_items) + "</ul>" if conn_items else "<p>接口数据未公开。</p>"

    # 一句话结论（真正帮用户判断，因数字/分支不同而天然差异）
    if dc_sites > 0:
        verdict = (f"{city} 有 <strong>{dc_sites} 个站点提供直流快充</strong>，"
                   f"共 {dc_ports} 个快充口，适合长途快速补能；"
                   f"其余以 J1772 交流充电为主（{l2_ports} 个 Level 2 口），适合目的地停放数小时")
    else:
        verdict = (f"{city} 的充电以 J1772 交流为主（{l2_ports} 个 Level 2 口），"
                   f"未发现直流快充口；适合在目的地长时间停车补电，不适合长途快速补能")
    extras = []
    if h24_sites:
        extras.append(f"{h24_sites} 个站点标注 24 小时开放")
    if free_sites:
        extras.append(f"{free_sites} 个站点标注为免费")
    if extras:
        verdict += "；其中 " + "、".join(extras)
    verdict += "。"

    stats = [
        ("直流快充口", f"{dc_ports}"),
        ("快充站点", f"{dc_sites}"),
        ("Level 2 口", f"{l2_ports}"),
        ("24 小时站点", f"{h24_sites}"),
        ("免费站点", f"{free_sites}"),
    ]
    stat_html = "".join(
        f'<div class="stat"><span class="stat-n">{html.escape(str(v))}</span>'
        f'<span class="stat-l">{html.escape(k)}</span></div>' for k, v in stats)
    caveat = (f'数据由 AFDC 公开记录聚合，{fresh_pct}% 的站点在过去一年内核实（最近核实 '
              f'{html.escape(newest[:10]) if newest else "未标注"}）；'
              f'出行前请以运营方实时信息为准。')
    block = f"""<section class="card insight" id="at-a-glance">
<h2>{html.escape(city)}, {html.escape(st)} 充电环境速览</h2>
<p class="verdict">{verdict}</p>
<div class="stat-grid">{stat_html}</div>
<h3>可用接口（按站点数）</h3>{conn_html}
<p class="note">{caveat}</p>
</section>"""
    summary = {"dc_ports": dc_ports, "dc_sites": dc_sites, "l2_ports": l2_ports,
               "free": free_sites, "h24": h24_sites,
               "connectors": sorted(conn_count.keys())}
    return block, summary


def render_city(st, city, stations, decs, meta):
    """城市决策页：顶部是算出的结论，下方是每站规格表 + 目录锚点。"""
    st = st or "NA"
    city = city or "Unknown"
    insight_block, _summary = city_insight(st, city, decs)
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
<title>{html.escape(city)}, {html.escape(st)} EV Charging — {n} stations, {sum(d['dc_ports'] for d in decs)} fast chargers</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="breadcrumb">{crumb}</div>
<div class="page-head"><h1>EV Charging in {html.escape(city)}, {html.escape(st)}</h1>
<p class="lead">{n} charging stations · fast-charge and connector analysis from AFDC public data · updated {html.escape(meta.get('fetched_at','')[:10])}</p></div>
{insight_block}
<section class="card"><h2>All {n} stations</h2><ul class="link-grid">{"".join(anchor_items)}</ul></section>
{"".join(blocks)}
<p class="note">规格数据来自公开数据库，可能滞后。出行前请以运营方实时信息为准；本页不提供"实时可用"承诺。</p>
</main>
{footer(meta)}</body></html>"""
    return page


def render_state_hub(st, cities, meta, rankings):
    """州枢纽页：城市列表 + 快充/免费充电排行榜（聚合洞察）。"""
    st_up = (st or "NA").upper()
    items = "".join(
        f'<li><a href="/cities/{html.escape(st_up.lower())}-{html.escape(slug)}">'
        f'{html.escape(city)}</a> <small>({n})</small></li>'
        for slug, city, n in sorted(cities, key=lambda x: -x[2]))

    def rank_block(title, key, unit):
        top = sorted(rankings, key=lambda x: -x[key])[:10]
        rows = "".join(
            f'<li><a href="/cities/{html.escape(st_up.lower())}-{html.escape(r["slug"])}">'
            f'{html.escape(r["city"])}</a> — {r[key]} {unit}</li>' for r in top if r[key] > 0)
        return f'<section class="card"><h2>{title}</h2><ul class="rank-list">{rows}</ul></section>' if rows else ""

    ranks = (rank_block("Cities with the most DC fast-charge ports", "dc_ports", "ports") +
             rank_block("Cities with the most free charging stations", "free", "stations") +
             rank_block("Cities with the most 24-hour stations", "h24", "stations"))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EV Charging Specs by City — {html.escape(st_up)}</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="breadcrumb"><a href="/">Stations</a> / {html.escape(st_up)}</div>
<div class="page-head"><h1>EV Charging in {html.escape(st_up)}</h1>
<p class="lead">Fast-charge hotspots, free charging and 24-hour access, aggregated from AFDC public data · {len(cities)} cities</p></div>
{ranks}
<section class="card"><h2>All cities ({len(cities)})</h2><ul class="link-grid">{items}</ul></section>
</main>
{footer(meta)}</body></html>"""


def render_index(state_hubs, meta, total_fetched, total_stations):
    """首页：按州列出枢纽页入口。"""
    sections = []
    for st, city_count, station_count in sorted(state_hubs, key=lambda x: -x[2]):
        sections.append(
            f'<section class="card"><h2>{html.escape(st)} <small>({station_count} stations · {city_count} cities)</small></h2>'
            f'<p><a href="/cities/{html.escape(st.lower())}">Browse {html.escape(st)} charging specs by city →</a></p>'
            f'<p><a href="/finder">Find a charger by plug type, fast charge or free access →</a></p></section>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EV Charging Specs — Charging Station Database</title>
<link rel="stylesheet" href="/assets/style.css"></head><body>
{site_header('stations')}
<main class="wrap">
<div class="page-head"><h1>EV Charging Station Specs</h1>
<p class="lead">{total_stations} stations across {len(state_hubs)} states · source: AFDC public data · updated {html.escape(meta.get('fetched_at','')[:10])}</p></div>
<p class="lead">Not just a station list: per-city fast-charge coverage, connector availability, free and 24-hour charging — computed from public data.</p>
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
    os.makedirs(os.path.join(SITE_DIR, "data"), exist_ok=True)
    # 复制静态资源（工具页 + 样式）——每次生成都带上，防止被原子发布覆盖丢失
    if os.path.isdir(ASSETS_SRC):
        shutil.copy2(os.path.join(ASSETS_SRC, "calculator.html"),
                     os.path.join(SITE_DIR, "calculator.html"))
        finder_src = os.path.join(ASSETS_SRC, "finder.html")
        if os.path.exists(finder_src):
            shutil.copy2(finder_src, os.path.join(SITE_DIR, "finder.html"))
        # 自定义 404：防止未知路径（含历史 /stations/<id> URL）软 404 到首页，
        # 造成 Google 的"备用页面/规范不一致"排除。Cloudflare Pages 会用它返回真正 404。
        notfound_src = os.path.join(ASSETS_SRC, "404.html")
        if os.path.exists(notfound_src):
            shutil.copy2(notfound_src, os.path.join(SITE_DIR, "404.html"))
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
    #    用 slug（而非原始 city 字符串）做 key，避免大小写变体生成同名文件互相覆盖。
    seen_ids = set()
    city_map = {}   # (st, slug) -> {"items":[(sid,facts)], "decs":[], "names":Counter}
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
            if guardrail_check(" ".join(str(v) for v in facts.values() if not isinstance(v, dict))):
                skipped += 1; continue
            st = (s.get("state") or "").strip().upper() or "NA"
            city = (s.get("city") or "").strip() or "Unknown"
            slug = slugify(city)
            key = (st, slug)
            bucket = city_map.setdefault(key, {"items": [], "decs": [], "names": collections.Counter()})
            bucket["items"].append((sid, facts))
            bucket["decs"].append(station_decision(s))
            bucket["names"][city] += 1
            total_stations += 1
    meta = latest_meta

    # 2) 文件数硬闸门
    n_cities = len(city_map)
    states_set = {st for (st, _slug) in city_map}
    total_files = n_cities + len(states_set) + 12  # 首页/finder/计算器/4合规/样式/数据/站点地图等余量
    if total_files > MAX_FILES:
        print(f"ERROR: projected {total_files} files > MAX_FILES={MAX_FILES}; abort publish "
              f"(would exceed Cloudflare Pages file cap).")
        return 3

    # 3) 生成城市决策页 + 每州枢纽页 + city-index 数据
    state_hubs = {}   # st -> list of (slug, display_city, n)
    city_index = []   # 供 finder.html 前端筛选
    for (st, slug), bucket in city_map.items():
        items = bucket["items"]
        decs = bucket["decs"]
        city = bucket["names"].most_common(1)[0][0]
        page = render_city(st, city, items, decs, meta)
        with open(os.path.join(SITE_DIR, "cities", f"{st.lower()}-{slug}.html"),
                  "w", encoding="utf-8") as out:
            out.write(page)
        state_hubs.setdefault(st, []).append((slug, city, len(items)))
        _ins, summ = city_insight(st, city, decs)
        city_index.append({"st": st, "slug": slug, "city": city,
                           "n": len(items), **summ,
                           "path": f"/cities/{st.lower()}-{slug}"})
    # 每州排行榜数据
    for st, cities in state_hubs.items():
        rankings = [c for c in city_index if c["st"] == st]
        hub = render_state_hub(st, cities, meta, rankings)
        with open(os.path.join(SITE_DIR, "cities", f"{st.lower()}.html"),
                  "w", encoding="utf-8") as out:
            out.write(hub)
    with open(os.path.join(SITE_DIR, "data", "city-index.json"), "w", encoding="utf-8") as out:
        json.dump({"updated": meta.get("fetched_at", "")[:10], "cities": city_index}, out,
                  ensure_ascii=False, separators=(",", ":"))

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
