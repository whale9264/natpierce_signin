# -*- coding: utf-8 -*-
"""
皎月连 (www.natpierce.cn) 自动签到 —— 图形界面版
=================================================
双击运行后弹出窗口：填写皎月连账号（手机号）和密码，自动登录、检测、签到，
全程在窗口内显示状态和日志。

账号密码不写死在程序里：
  - 首次运行请在窗口中填写账号与密码，点击「开始签到」；
  - 勾选「记住账号密码」后，密码会经 Windows DPAPI 加密后保存在本程序同目录的
    config.json 中（仅当前 Windows 用户可解密）；取消勾选并开始签到会清除已保存的凭据；
  - 也可通过环境变量 NATPIERCE_USERNAME / NATPIERCE_PASSWORD 提供初始值。
"""

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import sys
import threading
import time
import urllib.request
import urllib.parse
import http.cookiejar
import tkinter as tk
from tkinter import scrolledtext

BASE_URL = "https://www.natpierce.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 日志与配置：exe / 脚本 所在目录
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "signin.log")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

_app = None  # 全局 GUI 实例引用


def log(msg):
    """写日志文件，同时输出到窗口。"""
    line = "[{}] {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    if _app is not None:
        _app.ui_log(line)


# ---------------------- 本机凭据存储（DPAPI） ----------------------
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.c_void_p)]


def _protect(text):
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    crypt32.CryptProtectData.restype = wt.BOOL
    data = text.encode("utf-8")
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.c_void_p))
    blob_out = _DataBlob()
    ok = crypt32.CryptProtectData(ctypes.byref(blob_in), "natpierce", None, None, None, 0,
                                  ctypes.byref(blob_out))
    if not ok:
        raise OSError("CryptProtectData 失败")
    try:
        raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
    return base64.b64encode(raw).decode("ascii")


def _unprotect(b64_text):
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


def load_config():
    for path in (CONFIG_FILE, os.path.join(os.path.expanduser("~"), ".natpierce_signin_config.json")):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            continue
    return {}


def load_credentials():
    """返回已保存的 (username, password)；解不开密码时 password 为空。"""
    cfg = load_config()
    username = str(cfg.get("username") or "")
    password = ""
    enc = cfg.get("password_protected")
    if enc:
        try:
            password = _unprotect(enc)
        except Exception:
            password = ""
    return username, password


def save_credentials(username, password, remember):
    """按用户选择保存或清除本机凭据。"""
    if remember:
        cfg = {"username": username, "password_protected": _protect(password) if password else ""}
    else:
        cfg = {"username": "", "password_protected": ""}
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        # 程序目录可能不可写（例如放在 Program Files），尝试写到用户目录
        alt = os.path.join(os.path.expanduser("~"), ".natpierce_signin_config.json")
        with open(alt, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        raise OSError("程序目录不可写，已尝试写入 %s" % alt)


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
    http_req(opener, "/pc/login/login.html")  # 访问登录页，建立会话
    text = http_req(opener, "/pc/login/login.html",
                    data={"username": username, "password": password},
                    ajax=True, referer="/pc/login/login.html")
    j = parse_json(text)
    if is_ok(j):
        log("登录成功：" + str(j.get("message")))
        return True
    log("登录失败：" + (str(j.get("message")) if j else text[:200]))
    return False


def get_sign_info(opener):
    html = http_req(opener, "/pc/sign/index.html")
    expiry = re.search(r"服务到期时间：(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", html)
    next_sign = re.search(r"下次可签到时间：(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", html)
    return (expiry.group(1) if expiry else None,
            next_sign.group(1) if next_sign else None)


def do_signin(opener, username, password):
    """执行完整签到流程，返回 (退出码, 结果描述)。"""
    log("=" * 46)
    log("开始执行签到流程")
    if not login(opener, username, password):
        return 1, "登录失败"

    expiry, next_sign = get_sign_info(opener)
    if expiry:
        log("服务到期时间：" + expiry)
    if next_sign:
        log("下次可签到时间：" + next_sign)

    pre = http_req(opener, "/pc/sign/qiandao_bf.html", data={},
                   ajax=True, referer="/pc/sign/index.html")
    j_pre = parse_json(pre)

    if is_ok(j_pre):
        log("判定结果：当前可以签到，开始签到…")
        do = http_req(opener, "/pc/sign/qiandao.html", data={},
                      ajax=True, referer="/pc/sign/index.html")
        j_do = parse_json(do)
        if is_ok(j_do):
            log("签到成功：" + str(j_do.get("message")))
            e2, n2 = get_sign_info(opener)
            if e2:
                log("签到后服务到期时间：" + e2)
            if n2:
                log("签到后下次可签到时间：" + n2)
            return 0, "签到成功"
        log("签到失败：" + (str(j_do.get("message")) if j_do else do[:200]))
        return 1, "签到失败"

    msg = str(j_pre.get("message")) if j_pre else pre[:200]
    log("判定结果：当前不可签到 —— " + msg)
    return 0, "本次无需签到"


# ---------------------- 图形界面 ----------------------
class SignApp:
    def __init__(self, root, auto_close=False):
        global _app
        _app = self
        self.root = root
        self.auto_close = auto_close
        self.busy = False

        root.title("皎月连自动签到")
        root.geometry("660x520")
        root.minsize(560, 420)

        top = tk.Frame(root)
        top.pack(fill="x", padx=12, pady=(12, 0))
        tk.Label(top, text="皎月连自动签到", font=("微软雅黑", 15, "bold")).pack(side="left")
        tk.Label(top, text="www.natpierce.cn", fg="#888",
                 font=("微软雅黑", 9)).pack(side="right")

        form = tk.Frame(root)
        form.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(form, text="账号", font=("微软雅黑", 9)).grid(row=0, column=0, sticky="w")
        self.user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        self.user_entry = tk.Entry(form, textvariable=self.user_var, width=20,
                                   font=("微软雅黑", 10))
        self.user_entry.grid(row=0, column=1, padx=(6, 14), sticky="w")
        tk.Label(form, text="密码", font=("微软雅黑", 9)).grid(row=0, column=2, sticky="w")
        self.pass_entry = tk.Entry(form, textvariable=self.pass_var, width=20, show="*",
                                   font=("微软雅黑", 10))
        self.pass_entry.grid(row=0, column=3, padx=(6, 0), sticky="w")

        self.remember_var = tk.BooleanVar(value=True)
        tk.Checkbutton(root,
                       text="记住账号密码（本机加密保存，仅当前 Windows 用户可解密）",
                       variable=self.remember_var,
                       font=("微软雅黑", 9)).pack(anchor="w", padx=12, pady=(6, 0))

        # 预填：config.json 里保存的凭据，或环境变量
        saved_user, saved_pass = load_credentials()
        self.user_var.set(os.environ.get("NATPIERCE_USERNAME", saved_user))
        self.pass_var.set(os.environ.get("NATPIERCE_PASSWORD", saved_pass))

        self.status_var = tk.StringVar(value="准备就绪")
        tk.Label(root, textvariable=self.status_var, fg="#0a7",
                 font=("微软雅黑", 10)).pack(anchor="w", padx=14, pady=(8, 0))

        self.text = scrolledtext.ScrolledText(root, wrap="word",
                                              font=("Consolas", 9), bg="#f7f7f7")
        self.text.pack(fill="both", expand=True, padx=12, pady=8)
        self.text.configure(state="disabled")

        bar = tk.Frame(root)
        bar.pack(fill="x", padx=12, pady=(0, 12))
        self.btn_sign = tk.Button(bar, text="开始签到", width=12, command=self.start,
                                  font=("微软雅黑", 10))
        self.btn_sign.pack(side="left", padx=(0, 8))
        self.auto_var = tk.BooleanVar(value=bool(auto_close))
        tk.Checkbutton(bar, text="完成后自动关闭窗口", variable=self.auto_var,
                       font=("微软雅黑", 9)).pack(side="left", padx=8)
        tk.Button(bar, text="退出", width=8, command=root.destroy,
                  font=("微软雅黑", 10)).pack(side="right")

        # 打开后：如果已经有账号密码就自动执行一次，否则等待用户填写
        root.after(300, self._auto_start)

    def _auto_start(self):
        if self.user_var.get().strip() and self.pass_var.get():
            self.start()
        else:
            self.set_status("请填写账号和密码，然后点击“开始签到”")

    def ui_log(self, line):
        def _insert():
            self.text.configure(state="normal")
            self.text.insert("end", line + "\n")
            self.text.see("end")
            self.text.configure(state="disabled")
        try:
            self.root.after(0, _insert)
        except Exception:
            pass

    def set_status(self, s):
        try:
            self.root.after(0, lambda: self.status_var.set(s))
        except Exception:
            pass

    def start(self):
        if self.busy:
            return
        username = self.user_var.get().strip()
        password = self.pass_var.get()
        if not username or not password:
            self.set_status("请先填写账号和密码")
            return
        try:
            save_credentials(username, password, self.remember_var.get())
        except Exception as e:
            log("保存本机凭据失败：" + repr(e))
        self.busy = True
        self.btn_sign.configure(state="disabled")
        threading.Thread(target=self._work, args=(username, password), daemon=True).start()

    def _work(self, username, password):
        try:
            self.set_status("正在执行签到流程…")
            opener = build_opener()
            code, result = do_signin(opener, username, password)
            self.set_status("完成：" + result)
            self._finish(code)
        except Exception as e:
            log("发生异常：" + repr(e))
            self.set_status("发生异常")
            self._finish(1)

    def _finish(self, code):
        self.busy = False

        def _enable():
            self.btn_sign.configure(state="normal")
        try:
            self.root.after(0, _enable)
            if self.auto_var.get():
                self.root.after(1500, self.root.destroy)
        except Exception:
            pass


def main():
    auto_close = "--auto-close" in sys.argv
    root = tk.Tk()
    SignApp(root, auto_close=auto_close)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
