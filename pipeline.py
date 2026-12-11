#!/usr/bin/env python3
"""EV 充电规格库 · 无人值守编排层（AI 只做减法）

每次运行一个完整周期：
  1) 抓取到暂存区 data/staging（不碰线上）
  2) 数据健康闸门：站点数骤降 / 字段缺失率飙升 → 中止，保留线上
  3) 指纹对比：与上次相同 → 跳过生成（省资源、避免无意义重发）
  4) 生成到暂存站 site_staging
  5) 发布前闸门：页数过低 → 中止
  6) 原子替换发布（旧站备份到 site_prev）
  7) 任何异常 → 自动回滚到 site_prev，绝不发布坏数据

设计原则：AI 可自动"暂停/回滚/保留旧版"，绝不自动"恢复/解封/强发"。
人工只在 ToS 判定表的 3 项上确认，其余全自动。

用法:
  python pipeline.py --state CA,NV --pages 3
  python pipeline.py --state ALL --pages 120 --notify  # 需配置 webhook
退出码: 0=成功/无变化, 3=闸门拦下(保留旧站), 4=异常已回滚, 5=配置错误
"""
import argparse, json, os, shutil, subprocess, sys, hashlib
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "data", "raw")
STAGING = os.path.join(HERE, "data", "staging")
SITE = os.path.join(HERE, "site")
SITE_STAGING = os.path.join(HERE, "site_staging")
SITE_PREV = os.path.join(HERE, "site_prev")
STATE_FILE = os.path.join(HERE, "data", "pipeline_state.json")
LOG_FILE = os.path.join(HERE, "data", "pipeline.log")

# 闸门阈值（可按实际数据调优，写在这里便于审计）
MAX_DROP_RATIO = 0.20       # 站点数较上次跌幅 >20% 视为异常
MAX_FIELD_MISSING = 0.50    # 关键字段缺失率 >50% 视为异常
MIN_PAGES_RATIO = 0.30      # 生成本数较上次 <30% 视为异常
KEY_FIELDS = ("ev_connector_types", "ev_charging_units", "latitude", "longitude")


def log(msg, level="INFO"):
    line = f"{datetime.now(timezone.utc).isoformat()} [{level}] {msg}"
    print(line)
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


def read_meta(raw_dir):
    """读取暂存数据的 meta 与站点列表。"""
    files = [f for f in os.listdir(raw_dir) if f.startswith("stations_") and f.endswith(".json")]
    if not files:
        return None, []
    merged_meta, stations = {}, []
    for fn in files:
        with open(os.path.join(raw_dir, fn), encoding="utf-8") as f:
            d = json.load(f)
        merged_meta.update(d.get("_meta", {}))
        stations.extend(d.get("stations", []))
    return merged_meta, stations


def field_missing_ratio(stations):
    n = len(stations)
    if not n:
        return 1.0
    missing = sum(1 for s in stations
                  if not all(s.get(k) for k in KEY_FIELDS))
    return missing / n


def health_gate(meta, stations, state, current_scope="", force=False):
    """数据健康闸门。返回 (passed, reason)。

    force 仅跳过「数据无变化则跳过生成」这条省资源短路，
    不跳过任何安全护栏（空数据 / 字段缺失率 / 站点数跌幅）。
    """
    n = len(stations)
    if n == 0:
        return False, "no stations fetched"
    miss = field_missing_ratio(stations)
    if miss > MAX_FIELD_MISSING:
        return False, f"field missing ratio {miss:.2%} > {MAX_FIELD_MISSING:.0%}"
    # 抓取范围变化（换州）视为新基线，跳过跌幅比较；字段/指纹检查仍生效
    scope_changed = bool(current_scope) and state.get("state") and state.get("state") != current_scope
    if scope_changed:
        log(f"scope changed ({state.get('state')}->{current_scope}); reset drop baseline", "WARN")
    prev_count = None if scope_changed else state.get("station_count")
    if prev_count:
        drop = (prev_count - n) / prev_count
        if drop > MAX_DROP_RATIO:
            return False, (f"station count dropped {drop:.1%} "
                           f"({prev_count}->{n}) > {MAX_DROP_RATIO:.0%}")
    fp = meta.get("fingerprint", "")
    if not force and state.get("fingerprint") == fp:
        return True, "UNCHANGED"   # 特殊信号：跳过生成
    return True, "OK"


def _mask_key(text):
    """日志脱敏：把 40 字符的 API key 替换为前4后4，避免明文落盘。"""
    import re
    return re.sub(r'(--key\s+)(\S{20,})',
                  lambda m: m.group(1) + m.group(2)[:4] + "…" + m.group(2)[-4:],
                  text)


def run_cmd(cmd, desc):
    log(f"RUN {desc}: {_mask_key(' '.join(cmd))}")
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    for line in (r.stdout + r.stderr).splitlines():
        log("  | " + line)
    return r.returncode


def wipe(d):
    if os.path.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d, exist_ok=True)


def atomic_publish(staging_site, live_site, prev_site):
    """原子替换：旧站→prev，暂存→线上。失败可回滚。"""
    if os.path.isdir(prev_site):
        shutil.rmtree(prev_site)
    if os.path.isdir(live_site):
        os.rename(live_site, prev_site)
    os.rename(staging_site, live_site)


def rollback(prev_site, live_site):
    if os.path.isdir(prev_site):
        if os.path.isdir(live_site):
            shutil.rmtree(live_site)
        os.rename(prev_site, live_site)
        log("rolled back to previous site", "WARN")


def notify(title, body, enabled):
    """可选告警：配置 ALERT_WEBHOOK 环境变量（如企业微信/钉钉机器人）。"""
    if not enabled:
        return
    url = os.environ.get("ALERT_WEBHOOK", "")
    if not url:
        log("notify requested but ALERT_WEBHOOK unset", "WARN")
        return
    try:
        import urllib.request
        payload = json.dumps({"msgtype": "text", "text": {"content": f"{title}\n{body}"}}).encode()
        req = urllib.request.Request(url, data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10):
            log("notification sent")
    except Exception as e:
        log(f"notify failed: {str(e)[:100]}", "WARN")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default="CA")
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--key", default=os.environ.get("NLR_API_KEY", "DEMO_KEY"))
    ap.add_argument("--notify", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="skip the 'no data change' short-circuit; rebuild anyway (gates still enforced)")
    args = ap.parse_args()

    log(f"=== pipeline start state={args.state} pages={args.pages} ===")
    state = load_state()

    # 1) 抓取到暂存区
    wipe(STAGING)
    rc = run_cmd([sys.executable, os.path.join(HERE, "fetch.py"),
                  "--state", args.state, "--pages", str(args.pages),
                  "--key", args.key, "--out-dir", STAGING], "fetch")
    if rc != 0:
        log("fetch failed; keeping live site unchanged", "ERROR")
        notify("EV pipeline 抓取失败", "线上站点未改动", args.notify)
        return 4

    meta, stations = read_meta(STAGING)

    # 2) 健康闸门
    if args.force:
        log("force rebuild requested (gates still enforced)", "WARN")
    passed, reason = health_gate(meta, stations, state, current_scope=",".join(
        [s.strip().upper() for s in args.state.split(",") if s.strip()]),
        force=args.force)
    if not passed:
        log(f"HEALTH GATE BLOCKED: {reason}; keeping live site", "ERROR")
        notify("EV pipeline 闸门拦下", reason, args.notify)
        return 3
    if reason == "UNCHANGED":
        log("no data change; skip build & publish (live site untouched)")
        return 0

    # 3) 生成到暂存站
    wipe(SITE_STAGING)
    rc = run_cmd([sys.executable, os.path.join(HERE, "build.py"),
                  "--raw-dir", STAGING, "--site-dir", SITE_STAGING], "build")
    if rc != 0:
        log("build gate failed; keeping live site unchanged", "ERROR")
        notify("EV pipeline 生成失败", "线上站点未改动", args.notify)
        return 3

    # 3b) 部署打包：canonical / JSON-LD / sitemap / robots / GSC（在暂存站上做）
    dp = [sys.executable, os.path.join(HERE, "deploy_pack.py"),
          "--site-dir", SITE_STAGING, "--raw-dir", STAGING]
    if os.environ.get("BASE_URL"):
        dp += ["--base-url", os.environ["BASE_URL"]]
    if os.environ.get("GSC_TOKEN"):
        dp += ["--gsc-token", os.environ["GSC_TOKEN"]]
    rc = run_cmd(dp, "deploy-pack")
    if rc != 0:
        log("deploy-pack failed; keeping live site unchanged", "ERROR")
        return 3

    with open(os.path.join(SITE_STAGING, "_manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    # 范围切换时重置页数基线（州变了，页数自然会变）
    scope_now = ",".join([s.strip().upper() for s in args.state.split(",") if s.strip()])
    scope_switched = state.get("state") and state.get("state") != scope_now
    prev_pages = 0 if scope_switched else state.get("page_count", 0)
    if prev_pages and manifest["pages"] < prev_pages * MIN_PAGES_RATIO:
        log(f"PAGE GATE BLOCKED: {prev_pages}->{manifest['pages']} < "
            f"{MIN_PAGES_RATIO:.0%}; keeping live site", "ERROR")
        notify("EV pipeline 页数异常", f"{prev_pages}->{manifest['pages']}", args.notify)
        return 3

    # 4) 原子发布 + 备份
    try:
        atomic_publish(SITE_STAGING, SITE, SITE_PREV)
    except Exception as e:
        log(f"publish failed: {e}; attempting rollback", "ERROR")
        rollback(SITE_PREV, SITE)
        notify("EV pipeline 发布异常", str(e)[:200], args.notify)
        return 4

    # 5) 提交数据到 raw（线上已发布才算成功抓取）
    os.makedirs(RAW, exist_ok=True)
    for fn in os.listdir(STAGING):
        shutil.copy2(os.path.join(STAGING, fn), os.path.join(RAW, fn))

    # 6) 更新状态
    save_state({
        "fingerprint": meta.get("fingerprint", ""),
        "station_count": len(stations),
        "page_count": manifest["pages"],
        "last_run": datetime.now(timezone.utc).isoformat(),
        "last_source_fetched_at": meta.get("fetched_at", ""),
        "state": args.state,
    })
    # 标记本次真的发布了（供每日脚本判断是否需 wrangler 部署）
    with open(os.path.join(HERE, ".published"), "w", encoding="utf-8") as f:
        f.write(datetime.now(timezone.utc).isoformat())

    log(f"PUBLISHED {manifest['pages']} pages from {len(stations)} stations "
        f"(fp={meta.get('fingerprint','')[:12]})", "OK")
    notify("EV pipeline 发布成功",
           f"{manifest['pages']} pages / {len(stations)} stations", args.notify)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
