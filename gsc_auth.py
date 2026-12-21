#!/usr/bin/env python3
"""GSC OAuth 授权助手（零第三方依赖，仅用标准库）

作用：一次性完成 Google OAuth 授权，把 refresh_token 写入本地 .env。
之后 report_weekly.py 用 refresh_token 自动续期 access_token，无需再授权。

用法：
    python gsc_auth.py --client-secret "下载的 client_secret_xxx.json"
    python gsc_auth.py   # 不传文件时，交互式询问 Client ID 与 Client Secret

前置：先在 Google Cloud Console 建 OAuth 客户端（桌面应用），并下载 JSON。
"""
import argparse
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import urllib.parse
import webbrowser

import netutil

PORT = 8090
REDIRECT_URI = f"http://localhost:{PORT}/callback"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def main():
    print("=== GSC OAuth 授权助手 ===\n")

    parser = argparse.ArgumentParser(description="GSC OAuth 授权助手")
    parser.add_argument(
        "--client-secret",
        help="Google Cloud 下载的 client_secret_*.json 路径",
    )
    parser.add_argument(
        "--code",
        help="浏览器地址栏里的授权码（回调失败时手动粘贴）",
    )
    args = parser.parse_args()

    if args.client_secret:
        try:
            with open(args.client_secret, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception as e:
            print(f"读取 OAuth 客户端文件失败：{e}")
            return 1
        cfg = cfg.get("installed") or cfg.get("web") or {}
        cid = cfg.get("client_id", "").strip()
        secret = cfg.get("client_secret", "").strip()
        if not cid or not secret:
            print("OAuth 客户端文件缺少 client_id 或 client_secret。")
            return 1
        print(f"已从客户端文件读取配置：{args.client_secret}")
    else:
        cid = input("粘贴 OAuth Client ID: ").strip()
        secret = input("粘贴 OAuth Client Secret: ").strip()

    if not cid or not secret:
        print("缺少 Client ID 或 Client Secret，退出。")
        return 1

    params = {
        "client_id": cid,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    }
    url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    print("\n请在浏览器完成授权。若未自动打开，复制下面链接到浏览器：\n")
    print(url + "\n")

    holder = {}

    if args.code:
        holder["code"] = args.code.strip()
        print("使用手动提供的授权码。")
    else:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if "code" in q:
                    holder["code"] = q["code"][0]
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"<h2>Authorization OK. Close this window.</h2>")
                elif "error" in q:
                    holder["error"] = q["error"][0]
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b"<h2>Authorization failed.</h2>")
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *inner_args):
                pass

        try:
            server = socketserver.TCPServer(("127.0.0.1", PORT), Handler)
        except OSError as e:
            print(f"端口 {PORT} 被占用，请先关闭占用程序再试：{e}")
            return 1

        with server:
            try:
                webbrowser.open(url)
            except Exception:
                pass
            print("等待浏览器回调（最多 10 分钟）...")
            threading.Thread(target=server.serve_forever, daemon=True).start()
            for _ in range(600):
                if holder:
                    break
                time.sleep(1)
            server.shutdown()

        if "error" in holder:
            print("授权被拒绝：", holder["error"])
            return 1
        if not holder.get("code"):
            print("未收到授权码（超时）。可用 --code 手动粘贴地址栏里的 code。")
            return 1

    code = holder.get("code")

    data = urllib.parse.urlencode({
        "code": code,
        "client_id": cid,
        "client_secret": secret,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    }).encode()
    try:
        tok = netutil.request_json(
            TOKEN_URL, data,
            {"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
    except Exception as e:
        print("换取 token 失败：", e)
        return 1
    if "error" in tok:
        print("换取 token 失败：", tok)
        return 1

    refresh = tok.get("refresh_token")
    if not refresh:
        print("响应里没有 refresh_token：", json.dumps(tok)[:500])
        return 1

    # 写入 .env（不提交）
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    lines = []
    if os.path.exists(env_path):
        lines = open(env_path, encoding="utf-8").read().splitlines()
    keep = [l for l in lines if not l.startswith(
        ("GSC_CLIENT_ID=", "GSC_CLIENT_SECRET=", "GSC_REFRESH_TOKEN="))]
    keep += [
        f"GSC_CLIENT_ID={cid}",
        f"GSC_CLIENT_SECRET={secret}",
        f"GSC_REFRESH_TOKEN={refresh}",
    ]
    open(env_path, "w", encoding="utf-8").write("\n".join(keep) + "\n")
    print("\n✅ 授权成功！GSC 凭证已写入 .env（已在 .gitignore，不会提交到 GitHub）。")
    print("access_token 有效期 1 小时，周报脚本会自动用 refresh_token 续期。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
