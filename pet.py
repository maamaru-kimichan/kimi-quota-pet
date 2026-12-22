# -*- coding: utf-8 -*-
"""k3 团子：蹲在桌面角落的额度守财奴。

- 云端额度接口读数（复用 quota.py 的 fetch_cloud），几分钟自己刷一次
- 本地 Kimi Code 会话记录提供准实时 token 计量，云端掉线也能看
- 节奏落后（额度要花不完）→ 团子焦虑蹦跶；动了额外额度钱包 → 红温报警
- 每次读数记进 quota_history.jsonl 账本；刷新时间没变用量却暴跌 → 红温报警抓现行
- 左键点它：展开/收起详细算盘；按住拖：捏扁带走；右键：菜单
- 真·每像素透明分层窗口（UpdateLayeredWindow），圆球边缘不糊
"""
import math
import os
import random
import sys
import threading
import time
import ctypes
from ctypes import wintypes
import tkinter as tk
from datetime import datetime, timedelta

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from quota import fetch_cloud, parse_time, log_snapshot, detect_rollback  # noqa: E402
from token_feed import TokenFeed, format_tokens, input_total  # noqa: E402

STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "pet_state.json")
POLL_INTERVAL = 240.0

W, H = 220, 320
SS = 3                      # 超采样倍数，画大再缩，边缘才滑
BALL_D = 140                # 团子直径
BALL_CY = 240               # 团子圆心 y（静止时）
GROUND_Y = BALL_CY + BALL_D // 2 + 6

BLUE = (37, 110, 245)
BLUE_HI = (105, 160, 250)
BLUE_LO = (20, 70, 190)
RED = (228, 78, 78)
RED_HI = (245, 140, 140)
RED_LO = (170, 40, 40)
GREY = (150, 158, 170)
GREY_HI = (185, 192, 202)
GREY_LO = (110, 117, 128)
GOLD = (216, 168, 64)
WHITE = (255, 255, 255)

MOOD_COLORS = {
    "ok": (BLUE, BLUE_HI, BLUE_LO),
    "anxious": (BLUE, BLUE_HI, BLUE_LO),
    "done": (GREY, GREY_HI, GREY_LO),
    "alarm": (RED, RED_HI, RED_LO),
    "unknown": (GREY, GREY_HI, GREY_LO),
}

QUIPS = ["（揣手手）", "额度的事包在我身上", "今天也要使劲使唤我",
         "嗷呜？", "我盯着呢，你忙你的", "狐……不对，球口普查中"]


def font(size):
    return ImageFont.truetype("msyh.ttc", size * SS)


# ---------------------------------------------------------------- 额度数据

class QuotaFeed:
    def __init__(self):
        self.data = None
        self.alert = None          # {"msg": str, "ts": float} 额度回档报警
        self.lock = threading.Lock()
        self.stop = False
        self.refresh_event = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.stop:
            try:
                data = fetch_cloud()
            except Exception:
                data = None
            with self.lock:
                if data is not None:
                    msg = detect_rollback(self.data, data)
                    if msg:
                        self.alert = {"msg": msg, "ts": time.time()}
                    self.data = data
                    log_snapshot(data)
                elif self.data is None:
                    self.data = {}
            self.refresh_event.wait(POLL_INTERVAL)
            self.refresh_event.clear()

    def refresh_now(self):
        self.refresh_event.set()

    def snapshot(self):
        with self.lock:
            return self.data

    def active_alert(self, ttl=3 * 3600):
        with self.lock:
            if self.alert and time.time() - self.alert["ts"] < ttl:
                return self.alert["msg"]
            return None


def decide(feed, now):
    """返回 (mood, 短消息, 详情行, 5h提醒, 周额度剩余比例)。"""
    data = feed.snapshot()
    if data is None:
        return "unknown", "量体温中…", ["正在问云端要数据…"], None, None
    if not data:
        return "unknown", "接口没打通", ["云端没搭理我，",
                                      "检查下网络？本地算盘还能用。"], None, None

    usages = data.get("usages") or {}
    w5 = usages.get("limit_5h") or {}
    w7 = usages.get("limit_7d") or {}
    top = data.get("usage") or {}
    wallet = data.get("booster_wallet") or {}

    detail = []
    notice = None
    if w5:
        r5 = parse_time(w5["reset_time"])
        detail.append(f"5小时窗口 {w5['used_ratio']:.0%} · {r5:%H:%M} 恢复")
        if w5["used_ratio"] >= 0.8:
            notice = f"5小时窗口 {w5['used_ratio']:.0%} 了，让我喘口气（{r5:%H:%M} 恢复）"
    wu = wr = None
    if w7:
        wu = w7["used_ratio"]
        wr = parse_time(w7["reset_time"])
        pts = ""
        if top.get("limit"):
            pts = f"（{top.get('used', '?')}/{top['limit']} 点）"
        detail.append(f"周额度 {wu:.1%} {pts}")
        detail.append(f"{wr:%m-%d %H:%M} 刷新")
    wm = usages.get("limit_month_total") or {}
    if wm:
        rm = parse_time(wm["reset_time"])
        detail.append(f"月额度 {wm['used_ratio']:.1%} · {rm:%m-%d} 刷新")
        if wm["used_ratio"] >= 0.9:
            notice = f"月额度 {wm['used_ratio']:.0%} 了，水箱快见底，悠着点"
    mu = wallet.get("monthlyUsed") or {}
    ml = wallet.get("monthlyChargeLimit") or {}
    if ml.get("priceInCents") is not None:
        detail.append(f"钱包本月 ¥{int(mu.get('priceInCents', 0)) / 100:.2f}"
                      f" / 上限 ¥{int(ml['priceInCents']) / 100:.2f}")

    if mu.get("priceInCents") and int(mu["priceInCents"]) > 0:
        return "alarm", "动了你的真金白银！", detail, notice, None

    rollback = feed.active_alert()
    if rollback:
        detail.append("账本 quota_history.jsonl 已留证")
        return "alarm", rollback, detail, notice, None

    if not w7:
        return "unknown", "周额度没读到", detail, notice, None

    ring_frac = max(0.0, 1.0 - wu)
    elapsed = 1.0 - (wr - now) / timedelta(days=7)
    elapsed = min(1.0, max(0.0, elapsed))
    if wu >= 0.98:
        return "done", "本周吃干抹净，歇了", detail, notice, ring_frac
    if wu < elapsed - 0.20:
        left_h = (wr - now).total_seconds() / 3600
        msg = f"要花不完了！还剩 {1 - wu:.0%}" if left_h < 24 else "省过头啦，快使唤我"
        return "anxious", msg, detail, notice, ring_frac
    return "ok", random.choice(QUIPS), detail, notice, ring_frac


def token_detail_lines(data):
    if not data or not data.get("available"):
        return []
    model = (data.get("model") or "本地账本").split("/")[-1]
    context = (format_tokens(data["context_tokens"])
               if data.get("context_tokens") is not None else "—")
    lines = [f"{model} · 上下文 {context}"]
    turn = data.get("turn")
    if turn:
        lines.append(f"本轮 入{format_tokens(input_total(turn))}"
                     f" · 出{format_tokens(turn['output'])}")
    today = data.get("today") or {}
    lines.append(f"今日 入{format_tokens(input_total(today))}"
                 f" · 出{format_tokens(today.get('output', 0))}")
    return lines


def token_activity_bubble(data):
    if not data:
        return None
    speed = data.get("last_speed")
    now_ms = int(time.time() * 1000)
    fresh = (speed is not None
             and 0 <= now_ms - data.get("last_speed_time", 0) < 8000)
    if data.get("active"):
        if speed is not None:
            return f"生成中 · 最近 {speed:.1f} token/s"
        return "生成中，token 账本待命"
    if fresh:
        return (f"上一步 {format_tokens(data['last_output'])} token"
                f" · {speed:.1f}/s")
    return None


# ---------------------------------------------------------------- 透明分层窗口

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_APPWINDOW = 0x00040000
ULW_ALPHA = 2


class SIZE_(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class POINT_(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", wintypes.DWORD * 3)]


def setup_layered(hwnd):
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
    style = (style | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) \
        & ~WS_EX_APPWINDOW
    user32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, style)


def push_pixels(hwnd, img):
    """img: RGBA PIL Image，尺寸即窗口尺寸。"""
    arr = np.asarray(img, dtype=np.uint8).astype(np.float32)
    arr[..., :3] *= arr[..., 3:4] / 255.0          # 预乘 alpha
    bgra = arr[..., [2, 1, 0, 3]].astype(np.uint8).tobytes()

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateDIBSection.restype = ctypes.c_void_p
    user32.GetDC.restype = ctypes.c_void_p

    w, h = img.size
    hdc_screen = user32.GetDC(None)
    hdc_src = gdi32.CreateCompatibleDC(ctypes.c_void_p(hdc_screen))
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h                       # 顶朝下
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    ppv = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(ctypes.c_void_p(hdc_screen), ctypes.byref(bmi),
                                  0, ctypes.byref(ppv), None, 0)
    ctypes.memmove(ppv, bgra, len(bgra))
    gdi32.SelectObject(ctypes.c_void_p(hdc_src), ctypes.c_void_p(hbmp))
    blend = BLENDFUNCTION(0, 0, 255, 1)               # AC_SRC_OVER, AC_SRC_ALPHA
    ok = user32.UpdateLayeredWindow(
        ctypes.c_void_p(hwnd), ctypes.c_void_p(hdc_screen), None,
        ctypes.byref(SIZE_(w, h)), ctypes.c_void_p(hdc_src),
        ctypes.byref(POINT_(0, 0)), 0, ctypes.byref(blend), ULW_ALPHA)
    gdi32.DeleteObject(ctypes.c_void_p(hbmp))
    gdi32.DeleteDC(ctypes.c_void_p(hdc_src))
    user32.ReleaseDC(None, ctypes.c_void_p(hdc_screen))
    return ok


# ---------------------------------------------------------------- 画画


def draw_bubble(d, lines, tail_x):
    """顶部气泡，返回气泡底边 y。lines 已按宽度折好。"""
    f = font(12)
    pad, lh = 10 * SS, 18 * SS
    widths = []
    for ln in lines:
        box = f.getbbox(ln)
        widths.append(box[2] - box[0])
    bw = min(max(widths) + pad * 2, (W - 12) * SS)
    bh = lh * len(lines) + pad * 2
    x0, y0 = 6 * SS, 4 * SS
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=10 * SS,
                        fill=(255, 255, 255, 235), outline=(60, 60, 70, 255),
                        width=SS)
    tx = tail_x * SS
    d.polygon([(tx - 7 * SS, y0 + bh - SS), (tx + 7 * SS, y0 + bh - SS),
               (tx, y0 + bh + 10 * SS)], fill=(255, 255, 255, 235))
    for i, ln in enumerate(lines):
        d.text((x0 + pad, y0 + pad + i * lh), ln, font=f,
               fill=(40, 40, 50, 255))
    return (y0 + bh) / SS


def wrap_text(draw, text, f, max_w):
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=f) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def draw_frame(mood, sx, sy, hop_y, eye_scale, shake_x, bubble_lines,
               now_mono, ring_frac=None, mono_oy=0.0):
    img = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if bubble_lines:
        draw_bubble(d, bubble_lines, W // 2)

    base, hi, lo = MOOD_COLORS[mood]
    cx = (W // 2 + shake_x) * SS
    cy = (BALL_CY + hop_y) * SS
    rx = BALL_D / 2 * sx * SS
    ry = BALL_D / 2 * sy * SS

    # 额度环：贴着球外圈，整圈=周额度全须全尾，随消耗变细变短
    if ring_frac is not None:
        ring_r = BALL_D / 2 + 8
        if ring_frac > 0.5:
            ring_c = GOLD
        elif ring_frac > 0.2:
            ring_c = (240, 170, 60)
        else:
            ring_c = (228, 78, 78)
        box = [cx - ring_r * SS, cy - ring_r * SS,
               cx + ring_r * SS, cy + ring_r * SS]
        d.arc(box, 0, 360, fill=ring_c + (60,), width=3 * SS)
        if ring_frac > 0.005:
            d.arc(box, -90, -90 + 360 * ring_frac, fill=ring_c + (230,),
                  width=3 * SS)

    # 地面影子
    sh_rx = BALL_D * 0.36 * sx * SS
    sh_a = int(60 * min(1.0, max(0.3, sy)))
    d.ellipse([cx - sh_rx, (GROUND_Y - 4) * SS, cx + sh_rx, (GROUND_Y + 6) * SS],
              fill=(30, 35, 50, sh_a))

    # 球体：底色 + 高光 + 底部暗边
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=base + (255,))
    hxr, hyr = rx * 0.42, ry * 0.3
    d.ellipse([cx - rx * 0.62, cy - ry * 0.72, cx - rx * 0.62 + hxr,
               cy - ry * 0.72 + hyr], fill=hi + (110,))
    d.ellipse([cx - rx * 0.85, cy + ry * 0.68, cx + rx * 0.85, cy + ry],
              fill=lo + (70,))

    # 眼睛：两条白色竖杠（logo 同款），眨眼 = 压扁
    ew, eh = 13 * SS, 32 * SS * eye_scale
    for ex in (-29, 29):
        exs = cx + ex * sx * SS
        eys = cy - 6 * sy * SS
        d.rounded_rectangle([exs - ew / 2, eys - eh / 2,
                             exs + ew / 2, eys + eh / 2],
                            radius=ew / 2, fill=WHITE + (255,))

    # 单片眼镜：金圈套右眼 + 垂链；蹦跶时会滞后晃动
    mx = cx + 29 * sx * SS
    my = cy - 6 * sy * SS + mono_oy * SS
    mr = 30 * SS
    d.ellipse([mx - mr, my - mr, mx + mr, my + mr],
              outline=GOLD + (255,), width=4 * SS)
    for i in range(3):
        chx = mx + mr * 0.72 + i * 3 * SS
        chy = my + mr * 0.72 + (i * 11) * SS
        d.ellipse([chx - 3 * SS, chy - 3 * SS, chx + 3 * SS, chy + 3 * SS],
                  outline=GOLD + (255,), width=2 * SS)

    return img.resize((W, H), Image.LANCZOS)


# ---------------------------------------------------------------- 开机自启

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "k3团子"


def autostart_get():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, AUTOSTART_NAME)
            return bool(val)
    except OSError:
        return False


def autostart_set(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ,
                              f'pythonw.exe "{os.path.abspath(__file__)}"')
        else:
            try:
                winreg.DeleteValue(k, AUTOSTART_NAME)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------- 主程序


class Pet:
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#010203")
        self.root.title("k3团子")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        st = {}
        try:
            st = eval(open(STATE_PATH, encoding="utf-8").read())
        except Exception:
            pass
        self.scale = max(0.6, min(1.6, float(st.get("scale", 1.0))))
        self.cur_w = int(W * self.scale)
        self.cur_h = int(H * self.scale)
        x = int(st.get("x", sw - self.cur_w - 60))
        y = int(st.get("y", sh - self.cur_h - 90))
        self.root.geometry(f"{self.cur_w}x{self.cur_h}+{x}+{y}")
        self.root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) \
            or self.root.winfo_id()
        self.hwnd = int(hwnd)
        setup_layered(self.hwnd)

        self.feed = QuotaFeed()
        self.token_feed = TokenFeed()
        self.token_data = None
        self.mood = "unknown"
        self.msg = "量体温中…"
        self.detail = []
        self.notice = None
        self.ring_frac = None
        self.show_detail = False
        self.last_refresh = 0.0
        self.mono_oy = 0.0

        self.start = time.monotonic()
        self.next_blink = self.start + 2.0
        self.blink_until = 0.0
        self.next_hop = self.start + 3.0
        self.hop_start = None
        self.release_at = None

        self.dragging = False
        self.drag_origin = (0, 0)
        self.win_origin = (0, 0)
        self.last_drag_x = 0.0
        self.drag_v = 0.0
        self.moved = False
        self.snap_target = None

        self.root.bind("<Button-1>", self.on_press)
        self.root.bind("<B1-Motion>", self.on_drag)
        self.root.bind("<ButtonRelease-1>", self.on_release)
        self.root.bind("<Button-3>", self.on_menu)
        self.root.bind("<MouseWheel>", self.on_wheel)

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="详细算盘", command=self.toggle_detail)
        self.menu.add_command(label="刷新数据", command=self.refresh_data)
        self.menu.add_command(label="变大", command=lambda: self.set_scale(self.scale + 0.15))
        self.menu.add_command(label="变小", command=lambda: self.set_scale(self.scale - 0.15))
        self.autostart_var = tk.BooleanVar(value=autostart_get())
        self.menu.add_checkbutton(label="开机自启", variable=self.autostart_var,
                                  command=self.on_autostart_toggle)
        self.menu.add_separator()
        self.menu.add_command(label="退出", command=self.quit)

    def on_autostart_toggle(self):
        try:
            autostart_set(self.autostart_var.get())
        except OSError:
            self.autostart_var.set(autostart_get())

    # ---- 交互 ----
    def on_press(self, e):
        self.dragging = True
        self.moved = False
        self.snap_target = None
        self.drag_origin = (e.x_root, e.y_root)
        geo = self.root.geometry().split("+")
        self.win_origin = (int(geo[1]), int(geo[2]))
        self.last_drag_x = float(e.x_root)

    def on_drag(self, e):
        if not self.dragging:
            return
        dx = e.x_root - self.drag_origin[0]
        dy = e.y_root - self.drag_origin[1]
        if abs(dx) + abs(dy) > 4:
            self.moved = True
        self.drag_v = 0.7 * self.drag_v + 0.3 * (e.x_root - self.last_drag_x)
        self.last_drag_x = float(e.x_root)
        self.root.geometry(f"+{self.win_origin[0] + dx}"
                           f"+{self.win_origin[1] + dy}")

    def on_release(self, e):
        if self.dragging and not self.moved:
            self.toggle_detail()
        self.dragging = False
        self.drag_v = 0.0
        self.release_at = time.monotonic()
        geo = self.root.geometry().split("+")
        if self.moved:
            self.snap_target = self.edge_snap(int(geo[1]), int(geo[2]))
        else:
            self.save_state(int(geo[1]), int(geo[2]))

    def edge_snap(self, x, y):
        """松手时离屏幕边缘 40px 以内就吸上去。"""
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        SNAP = 40
        if x < SNAP:
            x = 0
        elif sw - (x + self.cur_w) < SNAP:
            x = sw - self.cur_w
        if y < SNAP:
            y = 0
        elif sh - (y + self.cur_h) < SNAP:
            y = sh - self.cur_h
        return (x, y)

    def save_state(self, x=None, y=None):
        if x is None or y is None:
            geo = self.root.geometry().split("+")
            x, y = int(geo[1]), int(geo[2])
        try:
            with open(STATE_PATH, "w", encoding="utf-8") as f:
                f.write(repr({"x": x, "y": y, "scale": self.scale}))
        except Exception:
            pass

    def set_scale(self, s):
        s = max(0.6, min(1.6, s))
        if abs(s - self.scale) < 1e-6:
            return
        geo = self.root.geometry().split("+")
        cx = int(geo[1]) + self.cur_w // 2
        cy = int(geo[2]) + self.cur_h // 2
        self.scale = s
        self.cur_w = int(W * s)
        self.cur_h = int(H * s)
        self.root.geometry(f"{self.cur_w}x{self.cur_h}"
                           f"+{cx - self.cur_w // 2}+{cy - self.cur_h // 2}")
        self.save_state()

    def on_wheel(self, e):
        self.set_scale(self.scale + (0.15 if e.delta > 0 else -0.15))

    def on_menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def toggle_detail(self):
        self.show_detail = not self.show_detail

    def refresh_data(self):
        self.feed.refresh_now()
        self.token_feed.refresh_now()

    def quit(self):
        self.feed.stop = True
        self.feed.refresh_event.set()
        self.token_feed.stop = True
        self.token_feed.refresh_event.set()
        self.root.destroy()

    # ---- 动画 ----
    def tick(self):
        now = datetime.now().astimezone()
        t = time.monotonic() - self.start

        # 贴边吸附：松手后滑过去
        if self.snap_target is not None and not self.dragging:
            geo = self.root.geometry().split("+")
            x, y = int(geo[1]), int(geo[2])
            tx, ty = self.snap_target
            nx, ny = x + (tx - x) * 0.35, y + (ty - y) * 0.35
            if abs(tx - nx) < 1.5 and abs(ty - ny) < 1.5:
                self.root.geometry(f"+{tx}+{ty}")
                self.snap_target = None
                self.save_state(tx, ty)
            else:
                self.root.geometry(f"+{int(nx)}+{int(ny)}")

        if time.monotonic() - self.last_refresh > 1.0:
            (self.mood, self.msg, self.detail,
             self.notice, self.ring_frac) = decide(self.feed, now)
            self.token_data = self.token_feed.snapshot()
            self.last_refresh = time.monotonic()

        period, amp = {"ok": (2.6, 0.035), "anxious": (1.0, 0.065),
                       "alarm": (0.7, 0.05), "done": (4.0, 0.02),
                       "unknown": (4.0, 0.02)}[self.mood]
        breath = math.sin(t * 2 * math.pi / period) * amp
        sx, sy = 1.0 + breath * 0.6, 1.0 - breath
        hop_y, shake_x = 0.0, 0.0

        # 焦虑蹦跶
        if self.mood == "anxious":
            if self.hop_start is None and time.monotonic() > self.next_hop:
                self.hop_start = time.monotonic()
            if self.hop_start is not None:
                p = (time.monotonic() - self.hop_start) / 0.55
                if p >= 1.0:
                    self.hop_start = None
                    self.next_hop = time.monotonic() + random.uniform(1.8, 3.5)
                else:
                    hop_y = -26 * 4 * p * (1 - p)
                    squash = 0.16 * math.exp(-((p - 0.02) ** 2) / 0.002) \
                        + 0.16 * math.exp(-((p - 0.98) ** 2) / 0.002)
                    sy *= 1 - squash
                    sx *= 1 + squash * 0.7

        # 报警抖动
        if self.mood == "alarm":
            shake_x = math.sin(t * 28) * 3

        # 拖拽捏扁 + 松手回弹
        if self.dragging:
            s = max(0.78, min(1.25, 1.0 + self.drag_v * 0.012))
            sx, sy = s, 1.0 / (s ** 0.8)
        elif self.release_at is not None:
            rt = time.monotonic() - self.release_at
            if rt < 0.7:
                e = math.exp(-7 * rt) * math.cos(18 * rt) * 0.12
                sx *= 1 + e
                sy *= 1 - e

        # 眨眼
        eye = 1.0
        if time.monotonic() > self.next_blink:
            self.blink_until = time.monotonic() + 0.13
            self.next_blink = time.monotonic() + random.uniform(2.5, 6.0)
        if time.monotonic() < self.blink_until:
            eye = 0.12

        # 气泡内容
        measurer = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        activity_bubble = token_activity_bubble(self.token_data)
        if self.show_detail:
            lines = []
            for ln in self.detail + token_detail_lines(self.token_data):
                lines.extend(wrap_text(measurer, ln, font(12),
                                       (W - 40) * SS))
            bubble = lines or self.msg
        elif self.mood in ("anxious", "alarm"):
            bubble = wrap_text(measurer, self.msg, font(12), (W - 40) * SS)
        elif self.notice and int(t) % 180 < 12:
            # 5h 窗口预警：每 3 分钟冒 12 秒泡，不常驻吵人
            bubble = wrap_text(measurer, self.notice, font(12), (W - 40) * SS)
        elif activity_bubble:
            bubble = wrap_text(measurer, activity_bubble, font(12),
                               (W - 40) * SS)
        elif self.mood == "unknown":
            bubble = wrap_text(measurer, self.msg, font(12), (W - 40) * SS)
        else:
            bubble = None

        # 单片眼镜果冻滞后：球跳它慢半拍
        self.mono_oy += ((-hop_y * 0.15) - self.mono_oy) * 0.2

        img = draw_frame(self.mood, sx, sy, hop_y, eye, shake_x, bubble, t,
                         ring_frac=self.ring_frac, mono_oy=self.mono_oy)
        if self.scale != 1.0:
            img = img.resize((self.cur_w, self.cur_h), Image.LANCZOS)
        push_pixels(self.hwnd, img)
        self.root.after(33, self.tick)

    def run(self):
        self.root.after(0, self.tick)
        self.root.mainloop()


if __name__ == "__main__":
    Pet().run()
