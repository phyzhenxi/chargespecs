#!/usr/bin/env python3
"""统一 HTTP 请求工具：优先使用 Windows 系统代理，避开沙箱临时代理。

WorkBuddy 命令行环境里的 HTTPS_PROXY 是临时代理，访问 Google API 会 502；
浏览器和系统使用的是另一个代理（由 Windows Internet Settings 配置）。
这里用 curl 显式指定系统代理，保证 OAuth 与 GSC API 请求能走通。
"""
import json
import os
import subprocess


def system_proxy():
    """返回系统代理地址；可用 GSC_PROXY 环境变量覆盖。"""
    proxy = os.environ.get("GSC_PROXY") or os.environ.get("SYSTEM_PROXY")
    if proxy:
        return proxy
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        if enabled and server:
            return server if "://" in server else "http://" + server
    except Exception:
        pass
    return None


def request_json(url, payload=None, headers=None, timeout=60):
    """用 curl 发请求并解析 JSON。payload 为 dict/list/bytes/str 时按 POST 处理。"""
    cmd = ["curl", "-sS", "--max-time", str(timeout)]
    proxy = system_proxy()
    if proxy:
        cmd += ["-x", proxy]
    for key, value in (headers or {}).items():
        cmd += ["-H", f"{key}: {value}"]

    data = None
    if payload is not None:
        if isinstance(payload, bytes):
            data = payload.decode("utf-8")
        elif isinstance(payload, (dict, list)):
            data = json.dumps(payload, ensure_ascii=False)
        else:
            data = str(payload)
        cmd += ["-X", "POST", "-d", data, url]
    else:
        cmd += [url]

    last_error = ""
    for _ in range(5):
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8"
        )
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError:
                raise RuntimeError(proc.stdout[:200])
        last_error = (proc.stderr or proc.stdout or "curl failed").strip()[:200]
        # 系统代理偶发 TLS 握手失败，直接重试即可
        if "schannel" not in last_error and "502" not in last_error:
            break
    raise RuntimeError(last_error)
