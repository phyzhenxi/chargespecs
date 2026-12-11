#!/usr/bin/env python3
"""域名到手后一键绑定：把自定义域名挂到 Pages 项目 + 回填 BASE_URL 重新打包 + 部署 + 验证。

前提：域名已在 Cloudflare 账号下注册/转入（DNS 由 Cloudflare 托管）。
用法:
  python bind_domain.py chargespecs.com
  python bind_domain.py chargespecs.com --skip-deploy   # 只改本地文件+绑定，不部署
流程:
  1) 校验域名确实在本账号的 zone 列表里（防止域名没买就跑）
  2) Pages API 绑定自定义域名（含 www 子域）
  3) 回填 .env 的 BASE_URL
  4) build.py + deploy_pack.py 重新生成到 site_staging（canonical/sitemap 指向新域名）
  5) 原子替换 site，wrangler 部署
  6) 验证首页/新域名 HTTP 200
"""
import sys, os, re, json, urllib.request, urllib.error, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNT = "ebf03aa7c3a9567b4af742315e829390"
PROJECT = "ev-specs"
BASE_OLD = "https://ev-specs.pages.dev"
CFG = "C:/Users/phyzh/AppData/Roaming/xdg.config/.wrangler/config/default.toml"


def token():
    with open(CFG, encoding="utf-8") as f:
        m = re.search(r'oauth_token\s*=\s*"([^"]+)"', f.read())
    if not m:
        raise RuntimeError("wrangler oauth_token not found; run `wrangler login` first")
    return m.group(1)


def api(path, method="GET", body=None, retries=4):
    import time
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/{path}", data=data,
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json"},
        method=method)
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except (urllib.error.URLError, OSError) as e:
            if i == retries - 1:
                raise
            print(f"    retry {i+1}/{retries-1}: {str(e)[:60]}")
            time.sleep(2 * (i + 1))


def main():
    if len(sys.argv) < 2:
        print("usage: python bind_domain.py <domain> [--skip-deploy]"); return 2
    domain = sys.argv[1].strip().lower().lstrip("www.")
    skip = "--skip-deploy" in sys.argv
    base = "https://" + domain

    # 1) 校验域名在本账号 zone 列表
    print(f"[1/6] check zone {domain} ...")
    try:
        # 用全局 zones 端点（token 的 zone:read 授权挂在这里；
        # accounts/{id}/zones 对 wrangler oauth token 返回 404）
        zones = api(f"zones?name={domain}")
        found = zones.get("success") and zones.get("result")
    except urllib.error.HTTPError as e:
        found = False
    if not found:
        print(f"  FAIL: domain '{domain}' not found in account zones. "
              f"Buy/transfer it to this Cloudflare account first."); return 3
    print(f"  OK zone id={zones['result'][0]['id']}")

    # 2) 绑定自定义域名（apex + www）
    for host in (domain, "www." + domain):
        print(f"[2/6] bind {host} ...")
        try:
            r = api(f"accounts/{ACCOUNT}/pages/projects/{PROJECT}/domains",
                    method="POST", body={"name": host})
            print("  OK" if r.get("success") else f"  NOTE: {r.get('errors')}")
            # 绑定后核对状态：pending + "CNAME record not set" 说明还差 DNS 记录
            lst = api(f"accounts/{ACCOUNT}/pages/projects/{PROJECT}/domains")
            for d in lst.get("result", []):
                if d.get("name") == host:
                    vd = (d.get("verification_data") or {}).get("error_message") or ""
                    print(f"  status={d.get('status')}" + (f" ({vd})" if vd else ""))
        except urllib.error.HTTPError as e:
            b = e.read().decode()
            if "already" in b.lower() or e.code == 409:
                print("  already bound, skip")
            else:
                print(f"  ERROR {e.code}: {b[:200]}"); return 4

    # 3) 回填 BASE_URL
    print("[3/6] update .env BASE_URL ...")
    envp = os.path.join(HERE, ".env")
    with open(envp, encoding="utf-8") as f:
        txt = f.read()
    txt = re.sub(r'^BASE_URL=.*$', f'BASE_URL={base}', txt, flags=re.M)
    with open(envp, "w", encoding="utf-8") as f:
        f.write(txt)
    print(f"  BASE_URL={base}")

    # 4) 重新生成
    print("[4/6] rebuild canonical/sitemap ...")
    import shutil
    stg = os.path.join(HERE, "site_staging")
    if os.path.isdir(stg):
        shutil.rmtree(stg)  # 只在开头清一次，deploy_pack 依赖 build.py 的产物
    for cmd in (
        [sys.executable, "build.py", "--raw-dir", "data/raw", "--site-dir", "site_staging"],
        [sys.executable, "deploy_pack.py", "--site-dir", "site_staging", "--raw-dir", "data/raw",
         "--base-url", base],
    ):
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
        out = (r.stdout or r.stderr).strip()
        print("  " + (out.splitlines()[-1] if out else "ok"))
        if r.returncode != 0:
            print("  build failed:", r.stderr[:200]); return 5

    # 5) 原子替换 + 部署
    if not skip:
        print("[5/6] atomic publish + deploy ...")
        import shutil
        live = os.path.join(HERE, "site"); prev = os.path.join(HERE, "site_prev")
        stg = os.path.join(HERE, "site_staging")
        if os.path.isdir(prev): shutil.rmtree(prev)
        if os.path.isdir(live): os.rename(live, prev)
        os.rename(stg, live)
        r = subprocess.run(["npx", "--yes", "wrangler", "pages", "deploy", "site",
                            "--project-name", PROJECT, "--branch", "main"],
                           cwd=HERE, capture_output=True, text=True, shell=(os.name == "nt"))
        print("  " + (r.stdout + r.stderr).strip().splitlines()[-1])
        if r.returncode != 0:
            print("  deploy failed; rolling back")
            if os.path.isdir(prev):
                if os.path.isdir(live): shutil.rmtree(live)
                os.rename(prev, live)
            return 6
    else:
        print("[5/6] skip deploy (--skip-deploy)")

    # 6) 验证
    print(f"[6/6] verify {base} ...")
    try:
        req = urllib.request.Request(base, method="GET")
        with urllib.request.urlopen(req, timeout=25) as r:
            print(f"  homepage HTTP {r.status}")
    except Exception as e:
        print(f"  verify pending (DNS propagation): {str(e)[:80]}")
    print(f"DONE. canonical/sitemap now point to {base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
