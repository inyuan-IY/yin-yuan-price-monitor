"""
音圓亂價監控 - momo 真實抓取版
讀 products.json -> 用 Playwright 真實瀏覽器開 momo 搜尋頁 -> 比對 min_price
-> 寫出 data/violations.json（格式與 line_push.py 相容）

抓取策略（2026-12-10 實測結論）：
1. momo 有 Akamai 防護，curl / requests / node fetch 直接拿都是 HTTP 403
   Access Denied；本機沙箱連 Playwright 的 Chromium 都會被 egress proxy
   擋（ERR_TUNNEL_CONNECTION_FAILED，連 example.com 也一樣），所以本機
   無法直接驗證 Playwright 是否能過 Akamai。GitHub Actions 跑者是直接
   上網、沒有沙箱 proxy，Playwright 是目前不用付費第三方服務的前提下
   最有機會成功的做法，但「能不能過 Akamai」要以上傳後第一次 Actions
   執行結果為準，本檔案不假裝已經驗證成功。
2. 主路徑：Playwright 開搜尋頁（searchShop.jsp?keyword=...），用 JS 通用
   抓法掃所有 /product/<品號> 連結及其附近卡片文字，解析標題與促銷價。
   備援路徑：搜尋頁抓不到任何符合商品時，改開 products.json 裡的
   official_url 商品頁，讀 Open Graph product:price:amount（即促銷價）
   與 og:title；官方促銷價若跌破 min_price 本身就是違規訊號。
3. 只比 variant，不只比型號。同一型號的大全配 / 標配 / 單機 / 含觸控
   是不同商品，標題必須通過 VARIANT_RULES 才算數；組合包（JBL 喇叭、
   派對組、擴音等）與賣家自創的「標準版/超值版/豪華版」一律排除，
   改列進輸出 JSON 的 skipped，方便人工複核，不會誤報也不會默默丟掉。
4. momo 主要是平台自營／廠商出貨，搜尋卡片通常不顯示個別賣家名稱，
   seller 欄位統一寫「momo購物網」，這是平台限制，不是漏抓。
5. 遵守 momo 使用條款與 robots：每天只跑 3 次（Actions cron），每次
   搜尋之間隨機延遲 3-8 秒，不高頻轟炸。被擋時不重試硬闖，改寫
   platform_status=momo:blocked 並記錄 errors，讓儀表板與 log 看得出
   「沒抓到」和「抓到且無違規」的差別。

本機測試（不用真的連 momo）：
  python scraper.py --test-fixture /tmp/momo_fixture.json --out /tmp/out.json
fixture 格式：{"listings": [{"title": ..., "price": 69000,
  "url": "https://www.momoshop.com.tw/product/15921195"}, ...]}
只會測試 variant 比對、價格解析與違規判斷邏輯，不代表已連上 momo。

LINE 推播不在這支做，由 line_push.py 讀 violations.json 後發送。
"""
import argparse
import json
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

BASE = Path(__file__).parent
PRODUCTS = json.loads((BASE / "products.json").read_text(encoding="utf-8"))
DATA_DIR = BASE / "data"
DATA_DIR.mkdir(exist_ok=True)

TW = timezone(timedelta(hours=8))
MOMO_PLATFORM = "momo購物網"

SEARCH_URLS = {
    # momo：已實作（Playwright）
    "momo": "https://www.momoshop.com.tw/search/searchShop.jsp?keyword={kw}",
    # 以下平台尚未實作，留模板與註解，scraper 不會去抓，不要誤認已監控：
    "shopee": "https://shopee.tw/search?keyword={kw}",   # 未實作：未登入訪客看不到搜尋結果
    "pchome": "https://ecshweb.pchome.com.tw/search/v3.3/?q={kw}",  # 未實作
    "yahoo": "https://tw.search.buy.yahoo.com/search?p={kw}",       # 未實作
    "ruten": "https://find.ruten.com.tw/search?q={kw}",              # 未實作
}

# ---- variant 比對規則：每項產品 (require 至少含一個, forbid 一個都不能含) ----
# require 用「標題裡一定要出現的字」，forbid 用「出現就代表是別的 variant」。
VARIANT_RULES = {
    "PARTY7000-full": (["大全配"], ["標配"]),
    "PARTY7000-std": (["標配"], ["大全配"]),
    "N2-800-full": (["大全配"], ["標配"]),
    "N2-800-std": (["標配"], ["大全配"]),
    "S2001-STAR55-single": (["單機"], ["觸控"]),
    "S2001-STAR55-touch": (["觸控"], ["單機"]),
    "N2-350-single": (["單機"], ["觸控"]),
    "S2001-P268": (["2TB", "迷你"], ["觸控"]),
    "STAR15": (["STAR-15"], ["觸控"]),          # 無觸控的 STAR-15；forbid 觸控以區分含觸控版
    "S2001-STAR15-touch": (["觸控"], ["單機"]),
}

# ---- 組合包 / 賣家自創版名：標題含任一個就排除，改列 skipped，不算違規也不算 ok ----
BUNDLE_KEYWORDS = [
    "派對組", "狂歡派對", "JBL", "喇叭", "擴音", "音響設備",
    "MIPRO", "YAKO", "PartyBox", "PARTYBOX", "SUB-",
    "藍芽喇叭", "藍牙喇叭", "三腳架",
    "標準版", "超值版", "經濟版", "進階版", "豪華版", "尊榮版", "典藏版",
]


def _norm(text: str) -> str:
    """去空白、全形轉半形、大小寫統一，方便比對型號與 variant。"""
    if not text:
        return ""
    text = text.translate(str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－　",
                                        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz- "))
    return re.sub(r"\s+", "", text).upper()


def model_token(product) -> str:
    return _norm(product["model"])


def variant_match(title: str, product) -> tuple[bool, str]:
    """標題是否為該產品的同 variant。回傳 (是否符合, 原因)。"""
    t = _norm(title)
    if model_token(product) not in t:
        return False, "型號不符"
    for kw in BUNDLE_KEYWORDS:
        if _norm(kw) in t:
            return False, f"組合包/自創版名（含「{kw}」）"
    require, forbid = VARIANT_RULES.get(product["id"], ([], []))
    for kw in forbid:
        if _norm(kw) in t:
            return False, f"屬於別的 variant（含「{kw}」）"
    if require and not any(_norm(kw) in t for kw in require):
        return False, f"未含 variant 關鍵字（需含任一：{' / '.join(require)}）"
    return True, "符合"


def parse_price(card_text: str):
    """從卡片文字抓價格。優先抓「促銷價」後面的數字，其次「折後價」，最後第一個價格。"""
    if not card_text:
        return None
    text = card_text.replace("$", "").replace("元", "")
    for label in ("促銷價", "折後價", "特價", "售價"):
        m = re.search(label + r"[^0-9]{0,6}([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,6})", text)
        if m:
            return int(m.group(1).replace(",", ""))
    m = re.search(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,6})", text)
    return int(m.group(1).replace(",", "")) if m else None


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


# ---------------- Playwright：momo 搜尋頁 ----------------
# 用 JS 通用抓法，不綁死某個 class 名（momo 是 Next.js，DOM 常變）：
# 掃所有 /product/<數字> 連結，往上找最近含價格文字的祖先當卡片。
_EXTRACT_JS = """
() => {
  const seen = new Map();
  for (const a of document.querySelectorAll('a[href*="/product/"]')) {
    const m = a.href.match(/\\/product\\/(\\d+)/);
    if (!m) continue;
    const code = m[1];
    let el = a, cardText = '';
    for (let i = 0; i < 6 && el; i++) {
      const t = (el.innerText || '').trim();
      if (/[0-9]{1,3}(,[0-9]{3})+/.test(t) && t.length > 10) { cardText = t; break; }
      el = el.parentElement;
    }
    if (!cardText) cardText = (a.innerText || '').trim();
    if (!seen.has(code)) seen.set(code, {code, title: cardText.split('\\n')[0] || '', card_text: cardText});
  }
  return [...seen.values()];
}
"""


def search_momo_playwright(page, keyword):
    """回傳 (listings, status, error)。listings: [{title, price, url}]（未過 variant 篩選）。"""
    url = SEARCH_URLS["momo"].format(kw=quote(keyword))
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:  # noqa: BLE001 - 網路失敗要記下來，不要讓整個 run 炸掉
        return [], "blocked", f"搜尋頁載入失敗：{type(e).__name__}: {e}"[:300]
    try:
        page.wait_for_timeout(8000)
        body = page.inner_text("body") or ""
    except Exception as e:  # noqa: BLE001
        return [], "blocked", f"讀取頁面文字失敗：{e}"[:300]
    if "Access Denied" in body or "access denied" in body.lower():
        return [], "blocked", f"被 Akamai 擋下（Access Denied），HTTP {resp.status if resp else '?'}"
    if resp is not None and resp.status >= 400:
        return [], "blocked", f"搜尋頁 HTTP {resp.status}"
    try:
        raw = page.evaluate(EXTRACT_JS)
    except Exception as e:  # noqa: BLE001
        return [], "blocked", f"解析商品卡片失敗：{e}"[:300]
    listings = []
    for item in raw:
        title = (item.get("card_text") or item.get("title") or "").strip()
        price = parse_price(item.get("card_text") or "")
        if not title or price is None:
            continue
        listings.append({
            "title": title.split("\n")[0][:120],
            "price": price,
            "url": f"https://www.momoshop.com.tw/product/{item['code']}",
        })
    status = "ok" if listings else "empty"
    err = "" if listings else "搜尋頁無商品卡片（可能版面改變或被擋）"
    return listings, status, err


def official_page_playwright(page, product):
    """備援：開官方商品頁，讀 OG 價格。回傳 (title, price) 或 (None, None)。"""
    try:
        resp = page.goto(product["official_url"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        if resp is not None and resp.status >= 400:
            return None, None, f"官方商品頁 HTTP {resp.status}"
        og_price = page.evaluate(
            "() => (document.querySelector('meta[property=\"product:price:amount\"]')||{}).content || ''")
        og_title = page.evaluate(
            "() => (document.querySelector('meta[property=\"og:title\"]')||{}).content || ''")
        price = int(float(og_price)) if og_price else None
        return og_title or None, price, ""
    except Exception as e:  # noqa: BLE001
        return None, None, f"官方商品頁失敗：{type(e).__name__}: {e}"[:300]


def run_with_playwright(products):
    """用 Playwright 跑全部產品。回傳 (violations, checked_ok, skipped, errors, status)。"""
    from playwright.sync_api import sync_playwright

    violations, checked_ok, skipped, errors = [], [], [], []
    overall = "ok"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
            locale="zh-TW",
            viewport={"width": 1280, "height": 900},
        )
        # 擋掉圖片/字體以省流量與時間，不影響價格文字
        ctx.route("**/*.{png,jpg,jpeg,webp,gif,svg,woff,woff2,ttf}", lambda r: r.abort())
        page = ctx.new_page()
        try:
            for product in products:
                keyword = product["keywords"][-1] if product.get("keywords") else product["model"]
                print(f"[{product['id']}] momo 搜尋：{keyword}")
                listings, status, err = search_momo_playwright(page, keyword)
                if status in ("blocked", "empty"):
                    # 搜尋頁被擋或無結果時，都改試官方商品頁（商品頁不一定跟搜尋頁一起被擋）
                    if status == "blocked":
                        overall = "blocked"
                    else:
                        overall = "partial" if overall == "ok" else overall
                    errors.append({"product_id": product["id"], "stage": "search", "error": err})
                    print(f"  ! {err}，改試官方商品頁")
                    title, price, err2 = official_page_playwright(page, product)
                    if price is not None and title:
                        listings = [{"title": title, "price": price, "url": product["official_url"]}]
                        if overall == "blocked":
                            overall = "partial"  # 官方頁成功，至少不是全擋
                        print(f"  官方頁：{title[:40]} ${price:,}")
                    else:
                        errors.append({"product_id": product["id"], "stage": "official_page",
                                       "error": err2 or "官方商品頁無價格"})
                        print(f"  ! 官方商品頁也失敗：{err2}")
                matched_any = False
                for item in listings:
                    ok, reason = variant_match(item["title"], product)
                    if not ok:
                        skipped.append({"product_id": product["id"], "title": item["title"],
                                        "price": item["price"], "url": item["url"], "reason": reason})
                        continue
                    matched_any = True
                    row = check_one(product, MOMO_PLATFORM, item["price"], MOMO_PLATFORM, item["url"])
                    (violations if row["status"] == "violation" else checked_ok).append(row)
                    print(f"  {'違規' if row['status'] == 'violation' else '正常'}：{item['title'][:40]} ${item['price']:,}")
                if listings and not matched_any:
                    print("  （搜尋結果皆非同 variant，已列入 skipped）")
                time.sleep(random.uniform(3, 8))  # 每次搜尋間隨機延遲，別轟炸
        finally:
            browser.close()
    # 同一商品同一連結只留最低價
    violations = _dedupe_lowest(violations)
    checked_ok = _dedupe_lowest(checked_ok)
    return violations, checked_ok, skipped, errors, overall


def _dedupe_lowest(rows):
    best = {}
    for r in rows:
        key = (r["product_id"], r["url"])
        if key not in best or r["price"] < best[key]["price"]:
            best[key] = r
    return list(best.values())


# ---------------- 本機測試：fixture（不連網） ----------------
def run_with_fixture(products, fixture_path):
    """用事先抓好的真實標題/價格測試比對邏輯。fixture: {product_id: [listings]} 或 {"listings": [...]}。"""
    fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    violations, checked_ok, skipped, errors = [], [], [], []
    for product in products:
        if isinstance(fixture, dict) and product["id"] in fixture:
            listings = fixture[product["id"]]
        elif isinstance(fixture, dict) and "listings" in fixture:
            listings = fixture["listings"]
        else:
            listings = []
        matched_any = False
        for item in listings:
            ok, reason = variant_match(item.get("title", ""), product)
            if not ok:
                skipped.append({"product_id": product["id"], "title": item.get("title", ""),
                                "price": item.get("price"), "url": item.get("url", ""), "reason": reason})
                continue
            matched_any = True
            row = check_one(product, MOMO_PLATFORM, item["price"], MOMO_PLATFORM, item["url"])
            (violations if row["status"] == "violation" else checked_ok).append(row)
            print(f"[{product['id']}] {'違規' if row['status'] == 'violation' else '正常'}："
                  f"{item['title'][:40]} ${item['price']:,}")
        if not matched_any:
            errors.append({"product_id": product["id"], "stage": "fixture",
                           "error": "fixture 內無符合 variant 的商品"})
    return _dedupe_lowest(violations), _dedupe_lowest(checked_ok), skipped, errors, "fixture"


def main():
    ap = argparse.ArgumentParser(description="音圓亂價監控 - momo 真實抓取")
    ap.add_argument("--test-fixture", default="", help="本機測試用 fixture JSON，不連網")
    ap.add_argument("--products", default="", help="只跑指定 product_id（逗號分隔），本機測試用")
    ap.add_argument("--out", default="", help="輸出路徑，預設 data/violations.json")
    args = ap.parse_args()

    products = PRODUCTS["products"]
    if args.products:
        want = {x.strip() for x in args.products.split(",") if x.strip()}
        products = [p for p in products if p["id"] in want]
    print("載入產品:", len(products), "項")
    print("平台: momo（shopee / pchome / yahoo / ruten 尚未實作）")

    if args.test_fixture:
        print(f"測試模式：使用 fixture {args.test_fixture}，不連網")
        violations, checked_ok, skipped, errors, status = run_with_fixture(products, args.test_fixture)
    else:
        try:
            violations, checked_ok, skipped, errors, status = run_with_playwright(products)
        except ImportError:
            print("錯誤：找不到 playwright，請先 pip install playwright 並執行")
            print("  python -m playwright install chromium")
            raise SystemExit(2)
        except Exception as e:  # noqa: BLE001 - 抓取失敗也要寫出帶 errors 的結果檔，不要讓 Actions 靜默成功
            print(f"Playwright 執行失敗：{type(e).__name__}: {e}")
            violations, checked_ok, skipped, errors, status = [], [], [], [
                {"product_id": "*", "stage": "playwright", "error": f"{type(e).__name__}: {e}"[:300]}], "blocked"

    out = {
        "generated_at": datetime.now(TW).isoformat(timespec="seconds"),
        "summary": {
            "total_checked": len(products),
            "violations": len(violations),
            "platforms_checked": ["momo"],
            "platform_status": {"momo": status},
            "note": "momo 已實作；shopee / pchome / yahoo / ruten 尚未實作。",
        },
        "violations": violations,
        "checked_ok": checked_ok,
        "skipped": skipped,
        "errors": errors,
    }
    out_path = Path(args.out) if args.out else (DATA_DIR / "violations.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成：違規 {len(violations)} 筆，正常 {len(checked_ok)} 筆，"
          f"排除 {len(skipped)} 筆，錯誤 {len(errors)} 筆，momo 狀態：{status}")
    print(f"已寫入 {out_path}")
    print("下一步：python line_push.py  # 只有新違規才會推 LINE")


if __name__ == "__main__":
    main()
