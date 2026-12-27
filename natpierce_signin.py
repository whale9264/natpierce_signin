# -*- coding: utf-8 -*-
"""
皎月连 (www.natpierce.cn) 自动签到脚本（命令行 / 静默版）
========================================================

功能：
  1. 使用你自己的账号登录
  2. 读取「服务到期时间」「下次可签到时间」
  3. 检测当前是否可以签到（以服务端判定为准）
  4. 可签到则自动签到，并把结果写入 signin.log

账号密码不再写死在脚本里，运行时按以下优先级读取：
  1. 命令行参数 --username / --password
  2. 环境变量 NATPIERCE_USERNAME / NATPIERCE_PASSWORD
  3. 本脚本同目录 config.json（由图形界面版「记住账号密码」写入，密码经 Windows DPAPI 加密）

静默运行（不弹窗、不占前台）：
  - 用 pythonw.exe 启动本脚本，或直接双击同目录下的「静默签到.vbs」
  - 运行完自动退出，全程无窗口，结果记录在 signin.log 里
  - 静默运行前，请先打开一次图形界面版，填好账号密码并勾选「记住账号密码」
"""

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import sys
import time
import urllib.request
import urllib.parse
import http.cookiejar

BASE_URL = "https://www.natpierce.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

if getattr(sys, "frozen", False):
    # PyInstaller 打包成 exe 后：日志写在 exe 所在目录（避免写到临时解压目录）
    _BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    # 源码运行：日志写在脚本所在目录
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(_BASE_DIR, "signin.log")
CONFIG_FILE = os.path.join(_BASE_DIR, "config.json")


def log(msg):
    line = "[{}] {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------- 本机凭据读取 ----------------------
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.c_void_p)]


def _unprotect(b64_text):
    """用 Windows DPAPI 解密图形界面版保存的密码（仅当前 Windows 用户可解密）。"""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    crypt32.CryptUnprotectData.restype = wt.BOOL
    raw = base64.b64decode(b64_text)
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DataBlob(len(raw), ctypes.cast(buf, ctypes.c_void_p))
    blob_out = _DataBlob()
    ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0,
                                    ctypes.byref(blob_out))
    if not ok:
        raise OSError("CryptUnprotectData 失败")
    try:
        data = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
    return data.decode("utf-8")


def load_config_credentials():
    """读取 config.json 里的账号与（DPAPI 加密的）密码。"""
    cfg = None
    for path in (CONFIG_FILE, os.path.join(os.path.expanduser("~"), ".natpierce_signin_config.json")):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg = data
                break
        except Exception:
            continue
    if not isinstance(cfg, dict):
        return "", ""
    username = str(cfg.get("username") or "")
    password = ""
    enc = cfg.get("password_protected")
    if enc:
        try:
            password = _unprotect(enc)
        except Exception:
            password = ""
    return username, password


def resolve_credentials(argv):
    username = os.environ.get("NATPIERCE_USERNAME", "")
    password = os.environ.get("NATPIERCE_PASSWORD", "")
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--username", "-u") and i + 1 < len(argv):
            username = argv[i + 1]
            i += 1
        elif a in ("--password", "-p") and i + 1 < len(argv):
            password = argv[i + 1]
            i += 1
        elif a in ("-h", "--help"):
            print("用法: natpierce_signin.py [--username 账号] [--password 密码]")
            print("未指定时读取环境变量 NATPIERCE_USERNAME / NATPIERCE_PASSWORD，")
            print("再回落到同目录 config.json（由图形界面版保存）。")
            sys.exit(0)
        i += 1
    if not username or not password:
        cfg_user, cfg_pass = load_config_credentials()
        username = username or cfg_user
        password = password or cfg_pass
    return username, password


# ---------------------- 网络核心 ----------------------
def build_opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def http_req(opener, path, data=None, ajax=False, referer=None, retries=3):
    url = BASE_URL + path
    body = None
    headers = {"User-Agent": UA}
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    if referer:
        headers["Referer"] = BASE_URL + referer
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    last_err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with opener.open(req, timeout=30) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            last_err = e
            time.sleep(1 + i)
    raise last_err


def parse_json(text):
    try:
        return json.loads(text)
    except Exception:
        return None


def is_ok(j):
    return j is not None and (j.get("code") == 200 or str(j.get("code")) == "200")


def login(opener, username, password):
    """登录；返回 True/False"""
    http_req(opener, "/pc/login/login.html")  # 先访问登录页建立会话
    text = http_req(
        opener,
        "/pc/login/login.html",
        data={"username": username, "password": password},
        ajax=True,
        referer="/pc/login/login.html",
    )
    j = parse_json(text)
    if is_ok(j):
        log("登录成功：" + str(j.get("message")))
        return True
    log("登录失败：" + (str(j.get("message")) if j else text[:200]))
    return False


def get_sign_info(opener):
    """从签到页解析 服务到期时间 / 下次可签到时间"""
    html = http_req(opener, "/pc/sign/index.html")
    expiry = re.search(r"服务到期时间：(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", html)
    next_sign = re.search(r"下次可签到时间：(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", html)
    return (
        expiry.group(1) if expiry else None,
        next_sign.group(1) if next_sign else None,
    )


def main():
    username, password = resolve_credentials(sys.argv[1:])
    log("=" * 46)
    log("皎月连自动签到：开始")
    if not username or not password:
        log("未配置账号密码：请先打开图形界面版填写并勾选「记住账号密码」，")
        log("或设置环境变量 NATPIERCE_USERNAME / NATPIERCE_PASSWORD，")
        log("或使用 --username / --password 参数。")
        log("任务结束：未配置账号密码")
        return 2
    opener = build_opener()
    try:
        if not login(opener, username, password):
            log("任务结束：登录失败")
            return 1

        expiry, next_sign = get_sign_info(opener)
        if expiry:
            log("服务到期时间：" + expiry)
        if next_sign:
            log("下次可签到时间：" + next_sign)

        # —— 检测是否可以签到（服务端判定）——
        pre = http_req(opener, "/pc/sign/qiandao_bf.html", data={},
                       ajax=True, referer="/pc/sign/index.html")
        j_pre = parse_json(pre)

        if is_ok(j_pre):
            log("判定结果：当前可以签到，开始签到……")
            do = http_req(opener, "/pc/sign/qiandao.html", data={},
                          ajax=True, referer="/pc/sign/index.html")
            j_do = parse_json(do)
            if is_ok(j_do):
                log("签到成功：" + str(j_do.get("message")))
                expiry2, next_sign2 = get_sign_info(opener)
                if expiry2:
                    log("签到后服务到期时间：" + expiry2)
                if next_sign2:
                    log("签到后下次可签到时间：" + next_sign2)
                log("任务结束：签到成功")
                return 0
            else:
                log("签到失败：" + (str(j_do.get("message")) if j_do else do[:200]))
                log("任务结束：签到失败")
                return 1
        else:
            msg = str(j_pre.get("message")) if j_pre else pre[:200]
            log("判定结果：当前不可签到 —— " + msg)
            log("任务结束：本次无需签到")
            return 0
    except Exception as e:
        log("任务结束：发生异常 " + repr(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
