# -*- coding: utf-8 -*-
"""k3 的额度算盘：读 Kimi Code 官方额度接口，算这笔额度该怎么花。

数据源（按优先级）：
1. 云端接口 api.kimi.com/coding/v1/usages —— 只要 credentials 在就能查，
   不用开着 Kimi Code；token 过期了会自动用 refresh_token 续。
2. 本地 Kimi Code 服务的 /api/v1/oauth/usage —— 云端够不着时的备胎。

能查到：5 小时滚动窗口、7 天周额度、额外额度钱包。
月总额度接口里没有，只能去网页看（Kimi → 设置 → 订阅与订单 → 我的额度）。
"""
import glob
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

KIMI_HOME = os.path.expanduser(os.path.join("~", ".kimi-code"))
CLIENT_ID = "17e5f671-d194-4dfb-9706-5516cb48c098"
HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "quota_history.jsonl")

# 梯子不走系统代理也能直连 kimi，干脆绕开，免得 Clash 没开时算盘打不开
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def region_hosts():
    try:
        region = open(os.path.join(KIMI_HOME, "region"),
                      encoding="utf-8").read().strip()
    except OSError:
        region = "cn"
    if region in ("cn", "mainland-cn"):
        return "https://api.kimi.com/coding/v1", "https://auth.kimi.com"
    return "https://api.kimi.ai/coding/v1", "https://auth.kimi.ai"


def load_credentials():
    path = os.path.join(KIMI_HOME, "credentials", "kimi-code.json")
    return path, json.load(open(path, encoding="utf-8"))


def refresh_token(path, cred, auth_host):
    form = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": cred["refresh_token"],
    }).encode()
    req = urllib.request.Request(f"{auth_host}/api/oauth/token", data=form,
                                 headers={"Content-Type":
                                          "application/x-www-form-urlencoded"})
    with NO_PROXY_OPENER.open(req, timeout=10) as r:
        fresh = json.load(r)
    cred.update({
        "access_token": fresh["access_token"],
        "refresh_token": fresh.get("refresh_token", cred["refresh_token"]),
        "expires_at": int(time.time()) + int(fresh.get("expires_in", 3600)),
    })
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cred, f, ensure_ascii=False, indent=2)
    return cred


def fetch_cloud():
    """云端 /usages：周额度绝对值 + 5h 窗口 + 额外额度钱包。失败返回 None。"""
    try:
        path, cred = load_credentials()
        api_base, auth_host = region_hosts()
        if cred.get("expires_at", 0) < time.time() + 60:
            cred = refresh_token(path, cred, auth_host)
        req = urllib.request.Request(
            f"{api_base}/usages",
            headers={"Authorization": f"Bearer {cred['access_token']}",
                     "Accept": "application/json"})
        try:
            with NO_PROXY_OPENER.open(req, timeout=10) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            cred = refresh_token(path, cred, auth_host)
            req = urllib.request.Request(
                f"{api_base}/usages",
                headers={"Authorization": f"Bearer {cred['access_token']}",
                         "Accept": "application/json"})
            with NO_PROXY_OPENER.open(req, timeout=10) as r:
                return json.load(r)
    except Exception:
        return None


def find_live_server():
    """从实例登记里挑心跳最新的本地服务，能答话才算数。"""
    token_path = os.path.join(KIMI_HOME, "server.token")
    if not os.path.isfile(token_path):
        return None, None
    token = open(token_path, encoding="utf-8").read().strip()
    instances = []
    for path in glob.glob(os.path.join(KIMI_HOME, "server", "instances", "*.json")):
        try:
            instances.append(json.load(open(path, encoding="utf-8")))
        except Exception:
            continue
    instances.sort(key=lambda i: i.get("heartbeat_at", 0), reverse=True)
    for inst in instances:
        base = f"http://{inst['host']}:{inst['port']}"
        try:
            req = urllib.request.Request(
                base + "/api/v1/meta",
                headers={"Authorization": f"Bearer {token}"})
            with NO_PROXY_OPENER.open(req, timeout=3) as r:
                if r.status == 200:
                    return base, token
        except Exception:
            continue
    return None, None


def fetch_local(base, token):
    req = urllib.request.Request(
        base + "/api/v1/oauth/usage",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/json"})
    with NO_PROXY_OPENER.open(req, timeout=10) as r:
        payload = json.load(r)
    data = payload.get("data", {})
    if data.get("kind") != "ok":
        raise RuntimeError(f"接口说：{data}")
    return data["quota"]["usages"]


def log_snapshot(data):
    """把本次云端读数追加到本地账本，额度回退/补偿留证用。失败不吭声。"""
    if not data:
        return
    try:
        usages = data.get("usages") or {}
        w5 = usages.get("limit_5h") or {}
        w7 = usages.get("limit_7d") or {}
        top = data.get("usage") or {}
        wallet = data.get("booster_wallet") or {}
        rec = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "5h": w5.get("used_ratio"),
            "7d": w7.get("used_ratio"),
            "7d_reset": w7.get("reset_time"),
            "month": (usages.get("limit_month_total") or {}).get("used_ratio"),
            "month_reset":
                (usages.get("limit_month_total") or {}).get("reset_time"),
            "pts_used": top.get("used"),
            "pts_limit": top.get("limit"),
            "wallet_monthly_cents":
                (wallet.get("monthlyUsed") or {}).get("priceInCents"),
        }
        with open(HISTORY_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def detect_rollback(prev, curr, threshold=0.10):
    """刷新时间没变、周用量却暴跌 threshold 以上 → 官方动了手脚。返回报警文案。"""
    try:
        prev_w7 = (prev or {}).get("usages", {}).get("limit_7d") or {}
        curr_w7 = (curr or {}).get("usages", {}).get("limit_7d") or {}
        pu, cu = prev_w7.get("used_ratio"), curr_w7.get("used_ratio")
        if pu is None or cu is None:
            return None
        if prev_w7.get("reset_time") != curr_w7.get("reset_time"):
            return None  # 正常刷新了，不算回退
        if pu - cu >= threshold:
            return f"周额度回档了！{pu:.0%} → {cu:.0%}，刷新时间没变，官方动了手脚"
    except Exception:
        pass
    return None


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()


def bar(ratio, width=14):
    filled = round(ratio * width)
    return "▓" * filled + "░" * (width - filled)


def fmt_countdown(reset_at, now):
    secs = max(0, int((reset_at - now).total_seconds()))
    hours, rem = divmod(secs, 3600)
    minutes = rem // 60
    if hours >= 24:
        return f"{hours // 24} 天 {hours % 24} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分钟"


def week_verdict(used, reset_at, now):
    """按时间进度对账：花得比时间快就是冲，慢太多就是省过头。"""
    total = timedelta(days=7)
    left = reset_at - now
    elapsed_ratio = min(1.0, max(0.0, 1.0 - left / total))
    days_left = max(left.total_seconds() / 86400, 0.05)
    daily_budget = (1.0 - used) / days_left
    lines = []
    if used >= 0.999:
        lines.append("周额度见底了！刷新前只能靠 5 小时窗口的余量喘气。")
    elif used > elapsed_ratio + 0.20:
        lines.append(f"花得比时间快（时间过了 {elapsed_ratio:.0%}，额度用了 {used:.0%}），"
                     "后面几天稍微收着点。")
    elif used < elapsed_ratio - 0.20:
        lines.append(f"省过头啦！时间过了 {elapsed_ratio:.0%} 额度才用 {used:.0%}，"
                     "再用不完又要心疼刷新了。")
    else:
        lines.append("节奏正好，跟时间进度基本持平。")
    if used < 0.999:
        if days_left < 1:
            lines.append(f"剩下 {1 - used:.0%}，今天内随便花，过了刷新点就作废。")
        else:
            lines.append(f"剩下 {1 - used:.0%}，平均每天可以花 ≈{daily_budget:.0%}。")
    return lines


def show_5h(used_ratio, reset_at, now):
    print(f"  ⏱ 5 小时窗口  {bar(used_ratio)} {used_ratio:.1%}")
    print(f"     {reset_at:%H:%M} 恢复（还有 {fmt_countdown(reset_at, now)}）")
    print("     这个只是防连发的水龙头，关了就歇会儿，不用省。")
    print()


def show_7d(used_ratio, reset_at, now, absolute=None):
    detail = f"（{absolute}）" if absolute else ""
    print(f"  📅 周额度      {bar(used_ratio)} {used_ratio:.1%} {detail}")
    print(f"     {reset_at:%m-%d %H:%M} 刷新（还有 {fmt_countdown(reset_at, now)}）")
    for line in week_verdict(used_ratio, reset_at, now):
        print(f"     {line}")
    print()


def show_month(used_ratio, reset_at, now):
    print(f"  🗓 月额度      {bar(used_ratio)} {used_ratio:.1%}")
    print(f"     {reset_at:%m-%d %H:%M} 刷新（还有 {fmt_countdown(reset_at, now)}）")
    print("     这个才是水箱，周额度只是阀门。")
    print()


def show_wallet(wallet):
    if not wallet:
        return
    enabled = wallet.get("monthlyChargeLimitEnabled")
    limit = wallet.get("monthlyChargeLimit", {}).get("priceInCents")
    used = wallet.get("monthlyUsed", {}).get("priceInCents")
    if enabled and limit is not None:
        print(f"  💰 额外额度钱包  本月已用 ¥{int(used) / 100:.2f}"
              f" / 上限 ¥{int(limit) / 100:.2f}")
        print("     这里扣的是卡里的真金白银，不是订阅额度，悠着点。")
        print()


def main():
    now = datetime.now().astimezone()
    print()
    print("  🌙 k3 的额度算盘")
    print("  " + "━" * 34)

    cloud = fetch_cloud()
    if cloud:
        log_snapshot(cloud)
        usages = cloud.get("usages", {})
        w5 = usages.get("limit_5h")
        if w5:
            show_5h(w5["used_ratio"], parse_time(w5["reset_time"]), now)
        w7 = usages.get("limit_7d")
        top = cloud.get("usage") or {}
        absolute = None
        if top.get("limit") and top.get("used") is not None:
            absolute = f"已花 {top['used']}/{top['limit']} 点"
        if w7:
            show_7d(w7["used_ratio"], parse_time(w7["reset_time"]), now,
                    absolute)
        wm = usages.get("limit_month_total") or usages.get("limit_month_code")
        if wm:
            show_month(wm["used_ratio"], parse_time(wm["reset_time"]), now)
        show_wallet(cloud.get("booster_wallet"))
    else:
        base, token = find_live_server()
        if not base:
            print("  云端没打通，Kimi Code 也没在跑，算盘打不了。")
            print("  开个 Kimi Code 或者检查下网络再点我。")
            return 1
        try:
            usages = fetch_local(base, token)
        except Exception as e:
            print(f"  接口没打通：{e}")
            return 1
        w5 = usages.get("limit5h")
        if w5:
            show_5h(w5["usedRatio"], parse_time(w5["resetAt"]), now)
        w7 = usages.get("limit7d")
        if w7:
            show_7d(w7["usedRatio"], parse_time(w7["resetAt"]), now)
        wm = usages.get("limitMonthTotal") or usages.get("limit_month_total")
        if wm:
            show_month(wm.get("usedRatio", wm.get("used_ratio")),
                       parse_time(wm.get("resetAt", wm.get("reset_time"))), now)

    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
