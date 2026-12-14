#!/usr/bin/env python3
"""EV 充电规格库 · 部署打包器

对已生成的静态站做 SEO/验证后处理，产出"可直接部署"的目录：
  - 每页注入 canonical + meta description + JSON-LD 结构化数据
    （城市聚合页用 CollectionPage/ItemList，通用页用普通描述）
  - 生成 sitemap.xml（全部页面 + lastmod）
  - 生成 robots.txt（Allow all + Sitemap 指向）
  - 生成 GSC 站点验证 HTML（提供 token 时）
  - 生成 _headers（Cloudflare Pages 缓存与安全头）

设计原则：
  - 幂等：重复运行会替换已注入区块，不叠加
  - 不编造：canonical/sitemap 用 BASE_URL；未配置则用占位符并醒目告警
  - 护栏：注入内容不含背书/认证词；JSON-LD 只用可验证字段

用法:
  BASE_URL=https://your.domain python deploy_pack.py --site-dir site
  python deploy_pack.py --site-dir site --base-url https://your.domain \
      --gsc-token YOUR_TOKEN --raw-dir data/raw
退出码: 0=成功, 2=缺站点目录, 5=配置错误
"""
import argparse, os, json, html, glob, sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PLACEHOLDER = "https://example.com"   # 必须替换，否则 canonical/sitemap 无效
BLACKLIST = ["official", "certified", "endorsed", "partnership", "官方", "认证", "推荐", "合作"]
MARK_S, MARK_E = "<!-- deploy-pack-start -->", "<!-- deploy-pack-end -->"


def slugify(text):
    import re
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "unknown"


def load_city_meta(raw_dir):
    """读取原始站点，按 (state, city-slug) 统计站点数，供城市页 JSON-LD 用。

    返回 dict: "<state-lower>-<city-slug>" -> {"city":..,"st":..,"n":..}
    跨快照按 station id 去重；按 slug 聚合，显示名取出现最多的写法——均与 build.py 一致。
    """
    import collections
    buckets = {}
    seen = set()
    for f in glob.glob(os.path.join(raw_dir, "stations_*.json")):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        for s in d.get("stations", []):
            sid = s.get("id")
            if sid in seen:
                continue
            seen.add(sid)
            st = (s.get("state") or "").strip().upper() or "NA"
            city = (s.get("city") or "").strip() or "Unknown"
            key = f"{st.lower()}-{slugify(city)}"
            b = buckets.setdefault(key, {"names": collections.Counter(), "st": st})
            b["names"][city] += 1
    return {k: {"city": b["names"].most_common(1)[0][0],
                "st": b["st"], "n": sum(b["names"].values())}
            for k, b in buckets.items()}


def clean_base(base):
    return (base or "").strip().rstrip("/")


def meta_desc_city(city, st, n):
    txt = (f"{n} EV charging stations in {city}, {st} with specifications "
           f"(connectors, power, access). Data: AFDC public dataset.").replace('"', " ")
    return txt[:155]


def city_block(canonical, desc, city, st, n):
    """城市聚合页 head 区块：canonical + description + CollectionPage JSON-LD。"""
    lines = [MARK_S, f'<link rel="canonical" href="{html.escape(canonical, quote=True)}">',
             f'<meta name="description" content="{html.escape(desc, quote=True)}">']
    ld = {"@context": "https://schema.org", "@type": "CollectionPage",
          "name": f"EV Charging Stations in {city}, {st}",
          "description": f"{n} charging stations with published specifications",
          "numberOfItems": n}
    payload = json.dumps(ld, ensure_ascii=False)
    if any(w.lower() in payload.lower() for w in BLACKLIST):
        lines.append(MARK_E)
        return "\n".join(lines)
    lines.append('<script type="application/ld+json">' + payload + '</script>')
    lines.append(MARK_E)
    return "\n".join(lines)


def generic_block(canonical, desc):
    return "\n".join([
        MARK_S,
        f'<link rel="canonical" href="{html.escape(canonical, quote=True)}">',
        f'<meta name="description" content="{html.escape(desc, quote=True)}">',
        MARK_E,
    ])


def inject(path, block):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if "</head>" not in text:
        return False
    # 移除旧注入区块（幂等）
    while MARK_S in text and MARK_E in text:
        i = text.index(MARK_S)
        j = text.index(MARK_E) + len(MARK_E)
        text = text[:i] + text[j:]
    text = text.replace("</head>", "  " + block + "\n</head>", 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def build_sitemap(site_dir, base, fetched_date):
    urls = []
    # 无扩展名 URL：与 Cloudflare Pages 的 .html→308 规范路径一致，避免跳转
    for rel, pri in [("", "1.0"), ("finder", "0.9"), ("calculator", "0.9"),
                     ("privacy", "0.3"), ("about", "0.3"),
                     ("contact", "0.3"), ("terms", "0.3")]:
        loc = base + "/" + rel if rel else base + "/"
        urls.append((loc, fetched_date, pri))
    # 城市聚合页与州枢纽页（无扩展名 URL，与 Cloudflare 规范路径一致）
    for f in sorted(glob.glob(os.path.join(site_dir, "cities", "*.html"))):
        slug = os.path.splitext(os.path.basename(f))[0]
        # 州枢纽页（如 ca）优先级略高于城市页（如 ca-los-angeles）
        pri = "0.8" if "-" not in slug else "0.7"
        urls.append((f"{base}/cities/{slug}", fetched_date, pri))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, pri in urls:
        lines.append(f"  <url><loc>{html.escape(loc)}</loc>"
                     f"<lastmod>{lastmod}</lastmod><priority>{pri}</priority></url>")
    lines.append("</urlset>")
    with open(os.path.join(site_dir, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return len(urls)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", default=os.path.join(HERE, "site"))
    ap.add_argument("--raw-dir", default=os.path.join(HERE, "data", "raw"))
    ap.add_argument("--base-url", default=os.environ.get("BASE_URL", PLACEHOLDER))
    ap.add_argument("--gsc-token", default=os.environ.get("GSC_TOKEN", ""))
    args = ap.parse_args()

    if not os.path.isdir(args.site_dir):
        print("ERROR: site dir not found:", args.site_dir); return 2
    base = clean_base(args.base_url)
    using_placeholder = base == PLACEHOLDER
    if using_placeholder:
        print("=" * 60, file=sys.stderr)
        print("WARN: BASE_URL not set — using placeholder", PLACEHOLDER, file=sys.stderr)
        print("canonical/sitemap will be INVALID until you set the real domain and re-run.", file=sys.stderr)
        print("=" * 60, file=sys.stderr)

    cities = load_city_meta(args.raw_dir)
    # 抓取日期从原始数据取（与 build.py 一致）
    fetched = ""
    for f in glob.glob(os.path.join(args.raw_dir, "stations_*.json")):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        fetched = d.get("_meta", {}).get("fetched_at", "")[:10] or fetched
    date = fetched or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # 1) 城市聚合页注入（canonical + description + CollectionPage JSON-LD）
    n_city = 0
    for f in glob.glob(os.path.join(args.site_dir, "cities", "*.html")):
        slug = os.path.splitext(os.path.basename(f))[0]
        if "-" in slug:   # 城市页 ca-los-angeles；州枢纽页 ca 单独按通用页处理
            info = cities.get(slug, {})
            city = info.get("city", slug.split("-", 1)[-1].replace("-", " ").title())
            st = info.get("st", slug.split("-", 1)[0].upper())
            n = info.get("n", 0)
            block = city_block(f"{base}/cities/{slug}",
                               meta_desc_city(city, st, n), city, st, n)
        else:             # 州枢纽页
            st = slug.upper()
            block = generic_block(f"{base}/cities/{slug}",
                                  f"Browse EV charging station specifications by city in {st}.")
        if inject(f, block):
            n_city += 1

    # 2) 通用页注入
    inject(os.path.join(args.site_dir, "index.html"),
           generic_block(base + "/", "EV charging station specs: fast-charge coverage, connector availability, free and 24-hour charging by city, compiled from AFDC public data."))
    finder = os.path.join(args.site_dir, "finder.html")
    if os.path.exists(finder):
        inject(finder, generic_block(base + "/finder",
               "Find EV charging by connector type, DC fast charging, free access and 24-hour availability across cities."))
    calc = os.path.join(args.site_dir, "calculator.html")
    if os.path.exists(calc):
        inject(calc, generic_block(base + "/calculator",
               "Estimate EV charging cost and time. You enter the electricity price; no external price data."))
    for name, desc in [
        ("privacy.html", "How this site handles data and advertising cookies."),
        ("about.html", "About EV Specs and its public AFDC data source."),
        ("contact.html", "Contact EV Specs to report data errors or send feedback."),
        ("terms.html", "Terms of use and data accuracy disclaimer for EV Specs."),
    ]:
        p = os.path.join(args.site_dir, name)
        if os.path.exists(p):
            inject(p, generic_block(base + "/" + os.path.splitext(name)[0], desc))

    # 3) sitemap / robots
    n_urls = build_sitemap(args.site_dir, base, date)
    with open(os.path.join(args.site_dir, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n")

    # 4) GSC 验证文件
    if args.gsc_token:
        token = args.gsc_token.strip()
        if token.startswith("google") and token.endswith(".html"):
            vname = token
        else:
            vname = "google" + token + ".html"
        with open(os.path.join(args.site_dir, vname), "w", encoding="utf-8") as f:
            f.write("google-site-verification: " + vname + "\n")
        print("GSC verification file:", vname)

    # 5) Cloudflare Pages 头（缓存 + 安全）
    with open(os.path.join(args.site_dir, "_headers"), "w", encoding="utf-8") as f:
        f.write("""/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
/assets/*
  Cache-Control: public, max-age=86400
/data/*
  Cache-Control: public, max-age=3600
/cities/*
  Cache-Control: public, max-age=3600
""")

    print(f"deploy pack OK: {n_city} pages injected, sitemap {n_urls} URLs, base={base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
