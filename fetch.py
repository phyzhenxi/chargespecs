#!/usr/bin/env python3
"""EV 充电规格库 · 数据接入层（自动化版）

从 NLR Developer Network 拉取 AFDC 站点数据。
设计要点：
- 正式 key 从环境变量 NLR_API_KEY 读取；缺失则回退 DEMO_KEY 并告警
- 分页抓取（单次 limit<=200），429/5xx 指数退避重试
- 数据指纹（sha256）写入 _meta，供编排层做"无变化跳过生成"判定
- 数据落盘即打时间戳与来源，不含任何背书措辞
- 原子写入（先写 .tmp 再 replace），避免半截文件

用法:
  python fetch.py --state CA,NV --pages 3
  NLR_API_KEY=xxxx python fetch.py --state ALL --pages 120
  python fetch.py --state CA --pages 3 --out-dir data/raw
"""
import argparse, json, time, os, hashlib, sys
from datetime import datetime, timezone
import urllib.request, urllib.error, urllib.parse

API = "https://developer.nlr.gov/api/alt-fuel-stations/v1.json"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RAW_DIR = os.path.join(HERE, "data", "raw")
SOURCE_LINE = "Source: U.S. DOE Alternative Fuels Data Center (public data; any purpose whatsoever)."
UA = "EVPoCSpecSite/0.2 (automated OPC pipeline; contact via site)"


def fetch_page(api_key, state, fuel, limit, offset, retries=4):
    """抓一页，遇 429/5xx 指数退避。返回 (data, rate_headers)。"""
    params = {"api_key": api_key, "fuel_type": fuel,
              "limit": str(limit), "offset": str(offset)}
    if state.upper() != "ALL":
        params["state"] = state
    url = API + "?" + urllib.parse.urlencode(params)
    delay = 2.0
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
                h = {k.lower(): v for k, v in r.headers.items()}
                return data, h
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                ra = e.headers.get("Retry-After")
                wait = int(ra) if ra and ra.isdigit() else delay
                print(f"  HTTP {e.code}, backoff {wait}s (attempt {attempt+1}/{retries})",
                      file=sys.stderr)
                time.sleep(wait)
                delay *= 2
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                print(f"  network err, backoff {delay:.0f}s: {str(e)[:80]}", file=sys.stderr)
                time.sleep(delay)
                delay *= 2
                continue
            raise


def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default=os.environ.get("NLR_API_KEY", "DEMO_KEY"))
    ap.add_argument("--state", default="CA", help="comma-separated state codes, or ALL")
    ap.add_argument("--fuel", default="ELEC")
    ap.add_argument("--pages", type=int, default=3, help="max pages (200 records each) per state")
    ap.add_argument("--out-dir", default=DEFAULT_RAW_DIR)
    ap.add_argument("--sleep", type=float, default=0.4, help="inter-page sleep seconds")
    args = ap.parse_args()

    key_kind = "DEMO_KEY" if args.key == "DEMO_KEY" else "registered"
    if key_kind == "DEMO_KEY":
        print("WARN: using DEMO_KEY (strict rate limit). Set NLR_API_KEY for unattended runs.",
              file=sys.stderr)

    states = [s.strip().upper() for s in args.state.split(",") if s.strip()]
    os.makedirs(args.out_dir, exist_ok=True)
    all_stations, rate_info = [], {}

    for state in states:
        state_stations, total = [], None
        for page in range(args.pages):
            offset = page * 200
            data, h = fetch_page(args.key, state, args.fuel, 200, offset)
            total = data.get("total_results", total)
            batch = data.get("fuel_stations", [])
            state_stations.extend(batch)
            rate_info = {k: v for k, v in h.items()
                         if "ratelimit" in k or "remaining" in k}
            print(f"  {state} page {page+1}: +{len(batch)} (have {len(state_stations)}/{total})")
            if len(batch) < 200:      # 最后一页
                break
            if total and len(state_stations) >= total:
                break
            time.sleep(args.sleep)
        all_stations.extend(state_stations)

    # 指纹：只按站点 id + 关键可变字段计算，避免时间戳造成的伪变化
    fingerprint_src = [
        {"id": s.get("id"),
         "updated": s.get("updated_at"),
         "confirmed": s.get("date_last_confirmed"),
         "status": s.get("status_code")}
        for s in all_stations
    ]
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_src, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    out = {
        "_meta": {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "api": "NLR Developer Network / alt-fuel-stations v1",
            "source_line": SOURCE_LINE,
            "state": ",".join(states), "fuel": args.fuel,
            "api_key_kind": key_kind,
            "total_available": total, "fetched": len(all_stations),
            "fingerprint": fingerprint,
            "rate_limit": rate_info,
        },
        "stations": all_stations,
    }
    path = os.path.join(args.out_dir, f"stations_{'_'.join(states)}_{args.fuel}.json")
    atomic_write_json(path, out)
    print(f"saved {path} ({len(all_stations)} stations, fp={fingerprint[:12]})")


if __name__ == "__main__":
    main()
