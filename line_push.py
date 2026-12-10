"""
音圓亂價監控 - LINE 推播（Messaging API 版）
LINE Notify 已於 2025-03-31 停止服務，不能再用 Notify Token。
正式做法：開一個 LINE 官方帳號 -> 啟用 Messaging API
-> 取得 Channel Access Token -> 你加官方帳號好友 -> 取得你的 userId
-> 用 push API 發給你個人，或把官方帳號邀進群組發給群組。

GitHub Secrets 要設：
LINE_CHANNEL_ACCESS_TOKEN
LINE_TARGET_ID # 你的 userId（個人）或 groupId（群組）
"""
import json, os, sys, urllib.error, urllib.request
from pathlib import Path

BASE = Path(__file__).parent
DATA = BASE / "data" / "violations.json"
SEEN = BASE / "data" / "seen.json"

API = "https://api.line.me/v2/bot/message/push"

def load_seen():
    if SEEN.exists():
        return set(json.loads(SEEN.read_text(encoding="utf-8")))
    return set()

def save_seen(seen):
    SEEN.write_text(json.dumps(sorted(seen), ensure_ascii=False, indent=2), encoding="utf-8")

def format_message(v):
    return (
        "\n"
        f"商品：{v['product_name']}\n"
        f"平台：{v['platform']}\n"
        f"賣家：{v.get('seller','—')}\n"
        f"查到價格：${v['price']:,}\n"
        f"最低可賣價：${v['min_price']:,}（官方價 ${v['official_price']:,}）\n"
        f"低於門檻：${abs(v['diff']):,}（{v['diff_percent']}%）\n"
        f"發現時間：{v['found_at']}\n"
        f"連結：{v['url']}"
    )

def push(text, token, target_id):
    body = json.dumps({
        "to": target_id,
        "messages": [{"type": "text", "text": text}],
    }).encode("utf-8")
    req = urllib.request.Request(API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        # LINE 回傳的 JSON 裡有真正原因，一定要印出來，否則只看到 400
        try:
            detail = e.read().decode("utf-8", errors="replace")
        except Exception:
            detail = "(無法讀取錯誤內容)"
        print(f"LINE API 錯誤：HTTP {e.code}，回傳內容：{detail}")
        raise

def main():
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target = os.environ.get("LINE_TARGET_ID", "").strip()
    if not token or not target:
        print("未設定 LINE_CHANNEL_ACCESS_TOKEN / LINE_TARGET_ID，先跳過推播。")
        print("本機測試：設好這兩個環境變數再跑一次。")
        return

    # 只印目標開頭與長度，不印完整值（GitHub log 也會遮罩 Secret）
    print(f"推播目標檢查：開頭={target[:1]}，長度={len(target)}，Token 長度={len(token)}")
    if target[:1] not in ("U", "C", "R"):
        print("警告：LINE_TARGET_ID 應該是 U 開頭的 userId（個人）、C 開頭的 groupId（群組）或 R 開頭的 roomId，請檢查 Secret 是否貼成 @ 開頭的基本 ID 或其他值。")

    if not DATA.exists():
        print("找不到 data/violations.json，先跑 python scraper.py")
        return

    data = json.loads(DATA.read_text(encoding="utf-8"))
    seen = load_seen()
    new_count = 0
    fail_count = 0
    violations = data.get("violations", [])
    print(f"待推播違規共 {len(violations)} 筆，已推過 {len(seen)} 筆")

    for i, v in enumerate(violations, start=1):
        # 用 商品+平台+價格+連結 當作唯一鍵，避免同一筆重複推
        key = f"{v['product_id']}|{v['platform']}|{v['price']}|{v['url']}"
        if key in seen:
            continue
        print(f"正在推播第 {i}/{len(violations)} 筆：{v['product_name']} {v['platform']} ${v['price']:,}")
        try:
            status = push(format_message(v), token, target)
        except Exception as e:
            print(f"推播失敗第 {i} 筆：{v['product_name']} {v['platform']}，原因：{e}，繼續推下一筆")
            fail_count += 1
            continue
        print(f"已推播 {v['product_name']} {v['platform']} ${v['price']:,} -> HTTP {status}")
        seen.add(key)
        new_count += 1

    save_seen(seen)
    print(f"完成：本次新推播 {new_count} 則，失敗 {fail_count} 則")
    if fail_count:
        sys.exit(1)

if __name__ == "__main__":
    main()
