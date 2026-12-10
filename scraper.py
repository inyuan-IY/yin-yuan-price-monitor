"""
音圓亂價監控 - 範例爬蟲
讀 products.json -> 去各平台搜尋 -> 比對 min_price -> 寫出 data/violations.json

注意：
1. 這是範例版骨架。momo / PChome 可用搜尋頁解析，蝦皮對未登入訪客
   已不顯示關鍵字搜尋結果，正式版要改用：指定賣場連結、官方 API、
   或 Apify / Playwright 等第三方工具補抓，否則會抓不到。
2. 請遵守各站 robots.txt 與使用條款，檢查頻率不要太高，
   範例是每天 3 次，每次間隔加隨機延遲。
3. LINE 推播不在這支做，由 line_push.py 讀 violations.json 後發送，
   這樣就算爬蟲失敗，也不會誤發。
"""
import json, re, time, random
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent
PRODUCTS = json.loads((BASE / "products.json").read_text(encoding="utf-8"))
DATA_DIR = BASE / "data"
DATA_DIR.mkdir(exist_ok=True)

TW = timezone(timedelta(hours=8))

# 各平台搜尋連結模板（正式版：把抓到的商品連結換成實際商品頁 URL）
SEARCH_URLS = {
    "shopee": "https://shopee.tw/search?keyword={kw}",
    "momo": "https://www.momoshop.com.tw/search/searchShop.jsp?keyword={kw}",
    "pchome": "https://ecshweb.pchome.com.tw/search/v3.3/?q={kw}",
    "yahoo": "https://tw.search.buy.yahoo.com/search?p={kw}",
    "ruten": "https://find.ruten.com.tw/search?q={kw}",
}

def parse_price(text: str):
    """從文字中抓第一個像 58,800 / 58800 的價格"""
    if not text:
        return None
    m = re.search(r"(\d{1,3}(?:,\d{3})+|\d{4,6})", text.replace("$", ""))
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None

def check_one(product, platform, price, seller, url):
    min_price = product["min_price"]
    return {
        "product_id": product["id"],
        "product_name": product["name"],
        "platform": platform,
        "seller": seller,
        "price": price,
        "min_price": min_price,
        "official_price": product["official_price"],
        "diff": price - min_price,
        "diff_percent": round((price - min_price) / min_price * 100, 1),
        "url": url,
        "found_at": datetime.now(TW).isoformat(timespec="seconds"),
        "status": "violation" if price < min_price else "ok",
    }

def main():
    # 範例版：先不真的對外爬蟲，避免在你還沒確認門檻前誤報。
    # 正式啟用時，把下面 SAMPLE 改成 requests / Playwright 實作，
    # 對 SEARCH_URLS 逐一抓取，並用 parse_price() 解析。
    # 這裡示範判斷邏輯：momo 官方價皆等於門檻，所以是 ok。
    print("載入產品:", len(PRODUCTS["products"]), "項")
    print("平台:", ", ".join(PRODUCTS["platforms"]))

    violations = []
    checked_ok = []

    # 範例：用 products.json 裡的 official_url 當作已查到的官方價
    # 實際價格請以當次爬蟲抓到的為準
    for p in PRODUCTS["products"]:
        # TODO: 在這裡呼叫各平台搜尋，取得 (platform, price, seller, url)
        # 範例先只記一筆 momo 官方價，證明流程會跑
        row = check_one(p, "momo購物網", p["min_price"], "官方賣場", p["official_url"])
        checked_ok.append(row)
        time.sleep(random.uniform(1, 2))

    out = {
        "generated_at": datetime.now(TW).isoformat(timespec="seconds"),
        "summary": {
            "total_checked": len(PRODUCTS["products"]),
            "violations": len(violations),
            "platforms_checked": PRODUCTS["platforms"],
        },
        "violations": violations,
        "checked_ok": checked_ok,
    }
    (DATA_DIR / "violations.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完成：違規 {len(violations)} 筆，已寫入 data/violations.json")
    print("下一步：python line_push.py  # 只有新違規才會推 LINE")

if __name__ == "__main__":
    main()
