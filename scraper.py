"""
音圓亂價監控 - momo / Yahoo / 蝦皮 / 酷澎抓取版
讀 products.json -> 各平台搜尋/抓取 -> 比對 min_price
-> 寫出 data/violations.json（格式與 line_push.py 相容）

平台實作狀態（2026-12-10 實測結論，詳見 README）：
1. momo：Playwright 真實瀏覽器開搜尋頁。curl/requests 會被 Akamai 擋 403；
   GitHub Actions Run #2 也一樣被擋（platform_status=momo:blocked，錯誤 20 筆）。
   程式會寫 blocked + errors，不會把「沒抓到」假裝成「0 違規」。
2. Yahoo：requests 直接抓就通（HTTP 200），搜尋頁有 JSON-LD 結構化資料，
   每筆含 name / price / url / seller=Yahoo購物中心。搜尋網址是
   https://tw.buy.yahoo.com/search/product?p=...（舊的 tw.search.buy.yahoo.com
   已回 404）。JSON-LD 只含搜尋結果前 9-20 筆，超過就看不到。
   Yahoo 賣家版名和 momo 不同（豪華全配/標準全配/超值全配/無敵全配），
   用 YAHOO_RULES 對照（推測，需人工確認，見下方說明）。
3. 蝦皮：搜尋 API 被擋（api/v4/search/search_items 回 403 error 90309999，
   先開首頁拿 cookie 也一樣；搜尋頁 HTML 是空殼，完全無商品資料）。
   改用「指定商品連結」：products.json 裡 shopee_urls 列出的賣場，
   Playwright 開商品頁讀 JSON-LD（Product.offers.price）取價。
   新賣家不會自動被發現，要人工把連結加進 products.json。
4. 酷澎：搜尋頁、商品頁、API 用 curl/requests 全部回 403 Akamai，
   和 momo 一樣。改用「指定商品連結」：products.json 裡 coupang_urls，
   Playwright 開商品頁讀第一個 $ 金額取價（商品頁第一個 $ 金額就是售價）。
   Playwright 在 Actions 上能不能過 Akamai 尚未驗證，第一次跑請看
   platform_status 是 ok 還是 blocked。

只比 variant，不只比型號。同一型號的大全配 / 標配 / 單機 / 含觸控
是不同商品；組合包與賣家自創版名一律排除，改列進輸出 JSON 的 skipped，
方便人工複核，不會誤報也不會默默丟掉。

下單再折規則（陳秋 2026-12-11 決定）：momo「下單再折」算違規，
比價用折後實付價（例：58,000 x 91折 = 52,780，低於標配最低 55,000 即違規）。
官方商品本身是最低價基準，平台給它的下單再折不計，避免每個官方品
都因平台折扣被誤判；非官方賣家才用折後價比。

遵守各站 robots 與使用條款：每天只跑 3 次（Actions cron），每次請求間
隨機延遲，不要高頻轟炸。被擋時不重試硬闖，改寫 platform_status=blocked。

本機測試（不用真的連各站，只測比對邏輯）：
  python scraper.py --test-fixture /tmp/yahoo_fixture.json --platforms yahoo --out /tmp/out.json
  python scraper.py --test-fixture /tmp/tracked_fixture.json --platforms shopee,coupang --out /tmp/out2.json
fixture 格式：{"yahoo": {product_id: [listings]}, "shopee": {...}, ...}，
listing: {"title": ..., "price": 69000, "url": "...", "seller": "..."}。

只跑 Yahoo（requests，不需要瀏覽器）：
  python scraper.py --platforms yahoo --products PARTY7000-full,N2-800-full --out /tmp/yahoo_live.json

LINE 推播不在這支做，由 line_push.py 讀 violations.json 後發送。
"""
import argparse
import json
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
YAHOO_PLATFORM = "Yahoo購物"
SHOPEE_PLATFORM = "蝦皮購物"
COUPANG_PLATFORM = "酷澎"

SEARCH_URLS = {
    # momo：已實作（Playwright）。搜尋頁 + 官方商品頁都可能被 Akamai 擋。
    "momo": "https://www.momoshop.com.tw/search/searchShop.jsp?keyword={kw}",
    # Yahoo：已實作（requests + JSON-LD）。注意是 tw.buy.yahoo.com，舊網域已 404。
    "yahoo": "https://tw.buy.yahoo.com/search/product?p={kw}",
    # 蝦皮：搜尋 API/搜尋頁被擋，改用指定商品連結（見 products.json shopee_urls）。
    "shopee": "https://shopee.tw/search?keyword={kw}",   # 搜尋未實作：API 403、搜尋頁空殼
    # 酷澎：搜尋/API 被 Akamai 擋，改用指定商品連結（見 products.json coupang_urls）。
    "coupang": "https://www.tw.coupang.com/search?q={kw}",  # 搜尋未實作：403
    # 以下平台尚未實作，留模板與註解，scraper 不會去抓，不要誤認已監控：
    "pchome": "https://ecshweb.pchome.com.tw/search/v3.3/?q={kw}",  # 未實作
    "ruten": "https://find.ruten.com.tw/search?q={kw}",              # 未實作
}

# ---- variant 比對規則（momo 用）：每項產品 (require 至少含一個, forbid 一個都不能含) ----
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

# ---- Yahoo 版名對照（推測，需人工確認）----
# Yahoo 賣家不寫「大全配/標配」，而寫「豪華全配/標準全配/超值全配/無敵全配」。
# 對照假設：豪華全配 ≈ 大全配（最高階全配）、標準全配 ≈ 標配。
# 「超值全配」無法確定對應哪個 variant（價格介於兩者之間），一律 skipped 人工判斷。
# 「無敵全配」在 Yahoo 實測中永遠是「+麥克風/喇叭」的組合包，視為組合包排除。
# 單機/無觸控版：Yahoo 標題常完全不寫 variant（例如「鏡面美型…26cm小巧機身」），
# 只要標題不含任何 variant 字樣且不含觸控，就推定為單機（無觸控）版，並加註提醒人工確認。
YAHOO_RULES = {
    "PARTY7000-full": (["大全配", "豪華全配"], ["標配", "標準全配", "標準配", "單機", "超值全配", "無敵全配"]),
    "PARTY7000-std": (["標配", "標準全配", "標準配"], ["大全配", "豪華全配", "無敵全配", "超值全配"]),
    "N2-800-full": (["大全配", "豪華全配"], ["標配", "標準全配", "標準配", "單機", "超值全配", "無敵全配"]),
    "N2-800-std": (["標配", "標準全配", "標準配"], ["大全配", "豪華全配", "無敵全配", "超值全配"]),
    "S2001-STAR55-single": (["單機"], ["觸控"]),
    "S2001-STAR55-touch": (["觸控"], ["單機"]),
    "N2-350-single": (["單機"], ["觸控"]),
    "S2001-P268": (["2TB", "迷你"], ["觸控", "4TB"]),
    "STAR15": ([], ["觸控"]),
    "S2001-STAR15-touch": (["觸控"], ["單機"]),
}
# 標題完全無 variant 字樣時，可推定為單機/無觸控版的產品（Yahoo 標題常省略 variant）。
YAHOO_BARE_OK = {"S2001-STAR55-single", "N2-350-single", "STAR15"}
# Yahoo 標題出現任一即視為組合包（「/音響設備」只是 Yahoo 的分類後綴，不是組合包，不要列入）。
YAHOO_BUNDLE_KEYWORDS = [
    "一起購", "無敵全配",
    "JBL", "PARTYBOX", "BMB", "KONEKO", "JSONG", "J-SONG", "MIPRO", "YAKO",
    "史密斯", "SMITH", "金嗓", "JCT", "POISE",
]
# 「+」本身不是組合包：Yahoo 觸控版標題寫「+含大型點歌觸控螢幕(落地長支架)」，
# 那是觸控版自己的配件。只有「+」後面接麥克風/喇叭品牌時才是加購組合包。
YAHOO_PLUS_BUNDLE_WORDS = ["麥克風", "喇叭", "JBL", "BMB", "KONEKO", "JSONG", "MIPRO", "YAKO"]
# 「超值型機種」是 Yahoo 對基本款的通用寫法，不是版名；只有「超值全配」才是無法對應的版名。
YAHOO_VARIANT_WORDS = ["全配", "大全配", "標配", "標準", "豪華", "超值全配", "無敵", "單機", "觸控"]
YAHOO_NOTE = "Yahoo 版名為推測對照（豪華全配≈大全配、標準全配≈標配），請點連結人工確認"

# ---- 蝦皮/酷澎指定連結的 variant 規則 ----
# 蝦皮、酷澎賣家寫「全配/標配」，不寫「大全配」；「全配」視為大全配的同義寫法。
# 「標配豪華版」「全配豪華版」等含「豪華版」且另含喇叭/麥克風的，一律視為組合包。
TRACKED_RULES = {
    "PARTY7000-full": (["大全配", "全配"], ["標配", "標準全配", "單機"]),
    "PARTY7000-std": (["標配"], ["大全配", "全配"]),
    "N2-800-full": (["大全配", "全配"], ["標配", "標準全配", "單機"]),
    "N2-800-std": (["標配"], ["大全配", "全配"]),
    "S2001-STAR55-single": (["單機"], ["觸控"]),
    "S2001-STAR55-touch": (["觸控"], ["單機"]),
    "N2-350-single": (["單機"], ["觸控"]),
    "S2001-P268": (["2TB", "迷你"], ["觸控", "4TB"]),
    "STAR15": (["STAR-15"], ["觸控"]),
    "S2001-STAR15-touch": (["觸控"], ["單機"]),
}
TRACKED_BUNDLE_KEYWORDS = [
    "派對組", "狂歡派對", "JBL", "喇叭", "擴音", "音響設備",
    "MIPRO", "YAKO", "PARTYBOX", "PARTYBOX", "SUB-",
    "藍芽喇叭", "藍牙喇叭", "三腳架", "史密斯", "SMITH", "Smith", "金嗓",
    "豪華版", "標準版", "超值版", "經濟版", "進階版", "典藏版", "尊榮版",
    "+", "組合",
]

# ---- 組合包 / 賣家自創版名（momo 用）：標題含任一個就排除，改列 skipped ----
BUNDLE_KEYWORDS = [
    "派對組", "狂歡派對", "JBL", "喇叭", "擴音", "音響設備",
    "MIPRO", "YAKO", "PARTYBOX", "PARTYBOX", "SUB-",
    "藍芽喇叭", "藍牙喇叭", "三腳架",
    "標準版", "超值版", "經濟版", "進階版", "豪華版", "尊榮版", "典藏版",
]


def _norm(text: str) -> str:
    """去空白、全形轉半形、大小寫統一，方便比對型號與 variant。"""
    if not text:
        return ""
    text = text.translate(str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－　",
                                        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz- "))
    # 連字號也去掉：Yahoo 標題寫「PARTY-7000」，products.json 的 model 寫「PARTY7000」，
    # 兩邊都去掉才比得上（N2-800 / STAR-55 等同理）。
    return re.sub(r"\s+", "", text).replace("-", "").replace("‐", "").upper()


def model_token(product) -> str:
    return _norm(product["model"])


def variant_match(title: str, product) -> tuple[bool, str]:
    """momo 用：標題是否為該產品的同 variant。回傳 (是否符合, 原因)。"""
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


def variant_match_yahoo(title: str, product) -> tuple[bool, str, str]:
    """Yahoo 用。回傳 (是否符合, 原因, 備註)。備註寫進 violations 的 note 欄位供人工確認。"""
    t = _norm(title)
    if model_token(product) not in t:
        return False, "型號不符", ""
    for kw in YAHOO_BUNDLE_KEYWORDS:
        if _norm(kw) in t:
            return False, f"組合包（含「{kw}」）", ""
    if "+" in title:
        after_plus = _norm(title.split("+", 1)[1])
        if any(_norm(w) in after_plus for w in YAHOO_PLUS_BUNDLE_WORDS):
            return False, "組合包（「+」後面接麥克風/喇叭加購）", ""
    require, forbid = YAHOO_RULES.get(product["id"], ([], []))
    for kw in forbid:
        if _norm(kw) in t:
            if _norm(kw) == _norm("超值全配"):
                return False, "版名無法確定對應 variant（超值全配），需人工判斷", ""
            return False, f"屬於別的 variant（含「{kw}」）", ""
    if require and any(_norm(kw) in t for kw in require):
        return True, "符合（Yahoo 版名對照）", YAHOO_NOTE
    if require:
        # 單機類產品：標題完全無 variant 字樣時推定為單機（無觸控）版
        if product["id"] in YAHOO_BARE_OK and not any(_norm(w) in t for w in YAHOO_VARIANT_WORDS):
            return True, "符合（標題無 variant 字樣，推定為單機版）", "標題無 variant 字樣，依無觸控/無全配推定為單機版，請點連結人工確認"
        return False, f"未含 variant 關鍵字（需含任一：{' / '.join(require)}）", ""
    # require 為空（STAR15 無觸控版）：無 variant 字樣即符合
    if any(_norm(w) in t for w in YAHOO_VARIANT_WORDS):
        return False, "版名無法確定（標題含全配類字樣但無法對應 variant）", ""
    return True, "符合（標題無 variant 字樣，推定為無觸控版）", "標題無 variant 字樣，依無觸控推定為無觸控版，請點連結人工確認"


def variant_match_tracked(title: str, product) -> tuple[bool, str]:
    """蝦皮/酷澎指定連結用。回傳 (是否符合, 原因)。"""
    t = _norm(title)
    if model_token(product) not in t:
        return False, "型號不符"
    for kw in TRACKED_BUNDLE_KEYWORDS:
        if _norm(kw) in t:
            return False, f"組合包/自創版名（含「{kw}」）"
    require, forbid = TRACKED_RULES.get(product["id"], ([], []))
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


def parse_post_order_discount(card_text: str):
    """從卡片文字抓「下單再折」折扣率，回傳 0.9 / 0.91 這類小數，沒找到回 None。

    規則（陳秋 2026-12-11 決定）：下單再折算違規，比價用折後實付價。
    只認「下單再折」附近的折扣，例如「滿1件享91折（下單再折）」-> 0.91、
    「滿1件享9折」-> 0.9。單獨出現的「9折」若無「下單再折」字樣不認，
    避免把「限時折後價」等已折價誤算兩次。
    """
    if not card_text or "下單再折" not in card_text:
        return None
    # 找「享91折」「享9折」這類寫法
    m = re.search(r"享\s*(\d{1,2}(?:\.\d+)?)\s*折", card_text)
    if not m:
        m = re.search(r"(\d{1,2}(?:\.\d+)?)\s*折", card_text)
    if not m:
        return None
    v = float(m.group(1))
    if v < 1 or v >= 100:
        return None
    rate = v / 10 if v < 10 else v / 100
    return rate if 0.5 <= rate < 1 else None


def effective_price(list_price: int, card_text: str):
    """回傳 (比價用價格, 折扣率, 折後價說明)。無下單再折時比價用價格就是原價。"""
    rate = parse_post_order_discount(card_text or "")
    if rate is None:
        return list_price, None, ""
    discounted = int(round(list_price * rate))
    # 9折顯示「9折」，91折顯示「91折」
    label = f"{rate * 10:g}" if float(rate * 10).is_integer() else f"{rate * 100:g}"
    return discounted, rate, f"下單再折{label}折，折後 ${discounted:,}"


def check_one(product, platform, price, seller, url, note=""):
    min_price = product["min_price"]
    row = {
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
    if note:
        row["note"] = note
    return row


def _dedupe_lowest(rows):
    best = {}
    for r in rows:
        key = (r["product_id"], r["url"])
        if key not in best or r["price"] < best[key]["price"]:
            best[key] = r
    return list(best.values())


def _dedupe_url(listings):
    seen, out = set(), []
    for item in listings:
        if item.get("url") in seen:
            continue
        seen.add(item.get("url"))
        out.append(item)
    return out



# ---------------- Yahoo：requests + JSON-LD（不用瀏覽器） ----------------
def search_yahoo_requests(keyword):
    """回傳 (listings, status, error)。listings: [{title, price, url, seller}]。"""
    import requests

    url = SEARCH_URLS["yahoo"].format(kw=quote(keyword))
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
        "Accept-Language": "zh-TW,zh;q=0.9",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=30)
    except Exception as e:  # noqa: BLE001
        return [], "blocked", f"Yahoo 請求失敗：{type(e).__name__}: {e}"[:300]
    if resp.status_code >= 400:
        return [], "blocked", f"Yahoo 搜尋頁 HTTP {resp.status_code}"
    html = resp.text
    listings = []
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(m.group(1))
        except Exception:  # noqa: BLE001 - 某段 JSON-LD 壞掉就跳過，不要整頁放棄
            continue
        blocks = data if isinstance(data, list) else [data]
        for block in blocks:
            if not isinstance(block, dict) or block.get("@type") != "ItemList":
                continue
            for li in block.get("itemListElement", []) or []:
                item = (li or {}).get("item") or {}
                offers = item.get("offers") or {}
                try:
                    price = int(float(str(offers.get("price", "")).replace(",", "")))
                except (TypeError, ValueError):
                    continue
                seller = ((offers.get("seller") or {}).get("name") or "Yahoo購物中心")
                listings.append({
                    "title": (item.get("name") or "").strip(),
                    "price": price,
                    "url": offers.get("url") or "",
                    "seller": seller,
                })
    listings = _dedupe_url([x for x in listings if x["title"] and x["price"] and x["url"]])
    if not listings:
        return [], "empty", "Yahoo 搜尋頁無 JSON-LD 商品資料（可能版面改變或被擋）"
    return listings, "ok", ""


def run_yahoo(products):
    """用 requests 跑 Yahoo。回傳 (violations, checked_ok, skipped, errors, status)。"""
    violations, checked_ok, skipped, errors = [], [], [], []
    overall = "ok"
    cache = {}  # 同一個關鍵字只查一次（PARTY7000-full/std 共用「音圓 PARTY7000」）
    for product in products:
        keyword = product["keywords"][0] if product.get("keywords") else product["model"]
        if keyword not in cache:
            print(f"[{product['id']}] Yahoo 搜尋：{keyword}")
            cache[keyword] = search_yahoo_requests(keyword)
            time.sleep(random.uniform(2, 4))  # 每次搜尋間隨機延遲，別轟炸
        listings, status, err = cache[keyword]
        if status != "ok":
            overall = "blocked" if status == "blocked" else ("partial" if overall == "ok" else overall)
            errors.append({"product_id": product["id"], "platform": "yahoo",
                           "stage": "search", "error": err})
            print(f"  ! Yahoo：{err}")
            continue
        matched_any = False
        for item in listings:
            ok, reason, note = variant_match_yahoo(item["title"], product)
            if not ok:
                skipped.append({"product_id": product["id"], "platform": "yahoo",
                                "title": item["title"], "price": item["price"],
                                "url": item["url"], "reason": reason})
                continue
            matched_any = True
            row = check_one(product, YAHOO_PLATFORM, item["price"], item["seller"],
                            item["url"], note=note)
            (violations if row["status"] == "violation" else checked_ok).append(row)
            print(f"  {'違規' if row['status'] == 'violation' else '正常'}："
                  f"{item['title'][:40]} ${item['price']:,}")
        if not matched_any:
            errors.append({"product_id": product["id"], "platform": "yahoo",
                           "stage": "no_match",
                           "error": "搜尋結果無符合 variant 的商品（Yahoo 可能無上架此型號）"})
            print("  （Yahoo 搜尋結果皆非同 variant 或皆為組合包，已列入 skipped）")
    return _dedupe_lowest(violations), _dedupe_lowest(checked_ok), skipped, errors, overall


# ---------------- Playwright：momo 搜尋頁 ----------------
# 用 JS 通用抓法，不綁死某個 class 名（momo 是 Next.js，DOM 常變）：
# 掃所有 /product/<數字> 連結，往上找最近含價格文字的祖先當卡片。
EXTRACT_JS = """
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
        # 下單再折算違規：比價用折後價，list_price 保留原促銷價備查
        eff_price, rate, disc_note = effective_price(price, item.get("card_text") or "")
        listings.append({
            "title": title.split("\n")[0][:120],
            "price": eff_price,
            "list_price": price,
            "discount_rate": rate,
            "discount_note": disc_note,
            "url": f"https://www.momoshop.com.tw/product/{item['code']}",
        })
    status = "ok" if listings else "empty"
    err = "" if listings else "搜尋頁無商品卡片（可能版面改變或被擋）"
    return listings, status, err


def official_page_playwright(page, product):
    """備援：開官方商品頁，讀 OG 價格。回傳 (title, price, error)。"""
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


# ---------------- Playwright：蝦皮 / 酷澎指定商品連結 ----------------
def _ld_json_products(page):
    """從頁面所有 JSON-LD 抓 @type=Product 的 dict。"""
    try:
        scripts = page.evaluate(
            "() => [...document.querySelectorAll('script[type=\"application/ld+json\"]')]"
            ".map(s => s.textContent || '')")
    except Exception:  # noqa: BLE001
        return []
    out = []
    for text in scripts:
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001
            continue
        blocks = data if isinstance(data, list) else [data]
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("@type") == "Product":
                out.append(b)
            for g in (b.get("@graph") or []):
                if isinstance(g, dict) and g.get("@type") == "Product":
                    out.append(g)
    return out


def extract_shopee_product(page, url):
    """開蝦皮商品頁。回傳 (title, price, is_range, seller_hint, status, error)。

    蝦皮商品頁用 curl 只拿到空殼（JS 渲染），但搜尋引擎爬蟲拿得到 JSON-LD；
    Playwright 真實瀏覽器渲染後，JSON-LD 應在 DOM 內。先抓 JSON-LD，
    沒有再用頁面文字第一個 $ 金額。價格區間（lowPrice/highPrice）代表
    多規格賣場，無法對應單一 variant，回傳 is_range=True 交給呼叫端 skipped。
    """
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        body = page.inner_text("body") or ""
    except Exception as e:  # noqa: BLE001
        return None, None, False, "", "blocked", f"商品頁載入失敗：{type(e).__name__}: {e}"[:300]
    if resp is not None and resp.status >= 400:
        return None, None, False, "", "blocked", f"商品頁 HTTP {resp.status}"
    if "Access Denied" in body:
        return None, None, False, "", "blocked", "被擋下（Access Denied）"
    title, price, is_range = None, None, False
    for prod in _ld_json_products(page):
        offers = prod.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        title = prod.get("name") or title
        low, high = offers.get("lowPrice"), offers.get("highPrice")
        if low is not None and high is not None and float(low) != float(high):
            is_range = True
            price = int(float(low))  # 僅供記錄，呼叫端會因 is_range 改列 skipped
        elif offers.get("price") is not None:
            try:
                price = int(float(str(offers["price"]).replace(",", "")))
            except (TypeError, ValueError):
                price = None
        if title and (price is not None or is_range):
            break
    if price is None and not is_range:
        m = re.search(r"\$\s*([0-9]{1,3}(?:,[0-9]{3})+)", body)
        if m:
            price = int(m.group(1).replace(",", ""))
    if not title:
        try:
            title = page.evaluate(
                "() => (document.querySelector('meta[property=\"og:title\"]')||{}).content || "
                "(document.querySelector('h1')||{}).innerText || ''")
        except Exception:  # noqa: BLE001
            title = ""
    if price is None and not is_range:
        return None, None, False, "", "empty", "商品頁無價格（可能被擋或版面改變）"
    if not is_range and re.search(r"\$\s*[0-9,]+\s*[-~–]\s*\$?\s*[0-9,]+", body or ""):
        is_range = True
    return (title or "").strip(), price, is_range, "", "ok", ""


def extract_coupang_product(page, url):
    """開酷澎商品頁。回傳 (title, price, status, error)。

    酷澎商品頁第一個 $ 金額就是售價（搜尋引擎快取頁實測：$66,000 緊接標題之後）。
    curl/requests 會被 Akamai 擋 403，Playwright 在 Actions 上能否通過尚未驗證。
    """
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        body = page.inner_text("body") or ""
    except Exception as e:  # noqa: BLE001
        return None, None, "blocked", f"商品頁載入失敗：{type(e).__name__}: {e}"[:300]
    if resp is not None and resp.status >= 400:
        return None, None, "blocked", f"商品頁 HTTP {resp.status}"
    if "Access Denied" in body:
        return None, None, "blocked", "被 Akamai 擋下（Access Denied）"
    title = ""
    try:
        title = page.evaluate(
            "() => (document.querySelector('meta[property=\"og:title\"]')||{}).content || "
            "(document.querySelector('h1')||{}).innerText || ''")
    except Exception:  # noqa: BLE001
        title = ""
    m = re.search(r"\$\s*([0-9]{1,3}(?:,[0-9]{3})+)", body or "")
    price = int(m.group(1).replace(",", "")) if m else None
    if price is None:
        return (title or "").strip() or None, None, "empty", "商品頁無價格（可能被擋或版面改變）"
    return (title or "").strip(), price, "ok", ""


def run_momo_playwright(page, products):
    """用已開好的 Playwright page 跑 momo。回傳 (violations, checked_ok, skipped, errors, status)。"""
    violations, checked_ok, skipped, errors = [], [], [], []
    overall = "ok"
    for product in products:
        keyword = product["keywords"][-1] if product.get("keywords") else product["model"]
        print(f"[{product['id']}] momo 搜尋：{keyword}")
        listings, status, err = search_momo_playwright(page, keyword)
        if status in ("blocked", "empty"):
            if status == "blocked":
                overall = "blocked"
            else:
                overall = "partial" if overall == "ok" else overall
            errors.append({"product_id": product["id"], "platform": "momo",
                           "stage": "search", "error": err})
            print(f"  ! {err}，改試官方商品頁")
            title, price, err2 = official_page_playwright(page, product)
            if price is not None and title:
                listings = [{"title": title, "price": price, "url": product["official_url"]}]
                if overall == "blocked":
                    overall = "partial"
                print(f"  官方頁：{title[:40]} ${price:,}")
            else:
                errors.append({"product_id": product["id"], "platform": "momo",
                               "stage": "official_page",
                               "error": err2 or "官方商品頁無價格"})
                print(f"  ! 官方商品頁也失敗：{err2}")
        matched_any = False
        for item in listings:
            ok, reason = variant_match(item["title"], product)
            if not ok:
                skipped.append({"product_id": product["id"], "platform": "momo",
                                "title": item["title"], "price": item["price"],
                                "url": item["url"], "reason": reason})
                continue
            matched_any = True
            # 官方商品本身是最低價基準，平台給它的下單再折不算賣家違規，
            # 否則每個官方品都會因平台折扣被誤判；非官方賣家才用折後價比。
            is_official = item["url"] == product.get("official_url")
            price = item.get("list_price", item["price"]) if is_official else item["price"]
            note = "" if is_official else item.get("discount_note", "")
            if is_official and item.get("discount_rate"):
                note = f"官方品不計下單再折（原折後 ${item['price']:,}）"
            row = check_one(product, MOMO_PLATFORM, price, MOMO_PLATFORM, item["url"], note=note)
            if item.get("list_price") is not None:
                row["list_price"] = item["list_price"]
            if item.get("discount_rate"):
                row["discount_rate"] = item["discount_rate"]
            (violations if row["status"] == "violation" else checked_ok).append(row)
            print(f"  {'違規' if row['status'] == 'violation' else '正常'}：{item['title'][:40]} ${price:,}{' ' + note if note else ''}")
        if listings and not matched_any:
            print("  （搜尋結果皆非同 variant，已列入 skipped）")
        time.sleep(random.uniform(3, 8))
    return _dedupe_lowest(violations), _dedupe_lowest(checked_ok), skipped, errors, overall


def run_tracked_playwright(page, products, platform, url_field, platform_name):
    """跑蝦皮/酷澎指定商品連結。回傳 (violations, checked_ok, skipped, errors, status)。"""
    violations, checked_ok, skipped, errors = [], [], [], []
    overall = "ok"
    any_url = False
    for product in products:
        if not product.get(url_field):
            # 沒有收錄指定連結的產品：留一筆記錄（覆蓋缺口，不是抓取失敗）
            errors.append({"product_id": product["id"], "platform": platform,
                           "stage": "not_covered",
                           "error": f"未設定 {url_field}，尚未收錄指定賣場連結"})
            continue
        for entry in product.get(url_field, []) or []:
            any_url = True
            url = entry.get("url", "")
            seller_hint = entry.get("seller", "")
            print(f"[{product['id']}] {platform_name}：{url[:70]}")
            if platform == "shopee":
                title, price, is_range, _, status, err = extract_shopee_product(page, url)
            else:
                title, price, status, err = extract_coupang_product(page, url)
                is_range = False
            if status != "ok":
                overall = "blocked" if status == "blocked" else overall
                errors.append({"product_id": product["id"], "platform": platform,
                               "stage": "product_page", "url": url, "error": err})
                print(f"  ! {platform_name}：{err}")
                continue
            if is_range:
                skipped.append({"product_id": product["id"], "platform": platform,
                                "title": title or "", "price": price, "url": url,
                                "reason": "多規格價格區間，無法對應單一 variant"})
                print(f"  排除（價格區間）：{title[:40] if title else url[:40]}")
                continue
            seller = seller_hint
            if not seller and title:
                m = re.search(r"【([^】]{2,12})】", title)
                seller = m.group(1) if m else f"{platform_name}賣家"
            ok, reason = variant_match_tracked(title or "", product)
            if not ok:
                skipped.append({"product_id": product["id"], "platform": platform,
                                "title": title or "", "price": price, "url": url,
                                "reason": reason})
                print(f"  排除：{reason}：{(title or '')[:40]}")
                continue
            row = check_one(product, platform_name, price, seller or f"{platform_name}賣家", url)
            (violations if row["status"] == "violation" else checked_ok).append(row)
            print(f"  {'違規' if row['status'] == 'violation' else '正常'}：{(title or '')[:40]} ${price:,}")
            time.sleep(random.uniform(3, 6))
    if not any_url:
        overall = "empty"
        errors.append({"product_id": "*", "platform": platform, "stage": "config",
                       "error": f"products.json 未設定任何 {url_field}，無指定連結可抓"})
    return _dedupe_lowest(violations), _dedupe_lowest(checked_ok), skipped, errors, overall


def run_with_playwright(products, platforms):
    """用 Playwright 跑 momo / 蝦皮 / 酷澎。回傳 dict: platform -> (violations, checked_ok, skipped, errors, status)。"""
    from playwright.sync_api import sync_playwright

    results = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
            locale="zh-TW",
            viewport={"width": 1280, "height": 900},
        )
        ctx.route("**/*.{png,jpg,jpeg,webp,gif,svg,woff,woff2,ttf}", lambda r: r.abort())
        page = ctx.new_page()
        try:
            if "momo" in platforms:
                results["momo"] = run_momo_playwright(page, products)
            if "shopee" in platforms:
                results["shopee"] = run_tracked_playwright(
                    page, products, "shopee", "shopee_urls", SHOPEE_PLATFORM)
            if "coupang" in platforms:
                results["coupang"] = run_tracked_playwright(
                    page, products, "coupang", "coupang_urls", COUPANG_PLATFORM)
        finally:
            browser.close()
    return results


# ---------------- 本機測試：fixture（不連網） ----------------
def run_with_fixture(products, fixture, platform):
    """用事先抓好的真實標題/價格測試某平台的比對邏輯。

    fixture: {"yahoo": {product_id: [listings]}, "shopee": {...}, ...}
    或舊格式 {"listings": [...]}（視為 momo）。
    listing: {"title": ..., "price": ..., "url": ..., "seller": ...}。
    """
    per_product = {}
    if isinstance(fixture, dict) and platform in fixture:
        per_product = fixture[platform] or {}
    elif isinstance(fixture, dict) and "listings" in fixture:
        per_product = {p["id"]: fixture["listings"] for p in products}
    violations, checked_ok, skipped, errors = [], [], [], []
    matchers = {
        "yahoo": variant_match_yahoo,
        "shopee": variant_match_tracked,
        "coupang": variant_match_tracked,
        "momo": variant_match,
    }
    platform_names = {"yahoo": YAHOO_PLATFORM, "shopee": SHOPEE_PLATFORM,
                      "coupang": COUPANG_PLATFORM, "momo": MOMO_PLATFORM}
    matcher = matchers[platform]
    for product in products:
        listings = per_product.get(product["id"], []) or []
        matched_any = False
        for item in listings:
            if platform == "yahoo":
                ok, reason, note = matcher(item.get("title", ""), product)
            else:
                ok, reason = matcher(item.get("title", ""), product)
                note = ""
            if not ok:
                skipped.append({"product_id": product["id"], "platform": platform,
                                "title": item.get("title", ""), "price": item.get("price"),
                                "url": item.get("url", ""), "reason": reason})
                continue
            matched_any = True
            row = check_one(product, platform_names[platform], item["price"],
                            item.get("seller") or platform_names[platform],
                            item.get("url", ""), note=note)
            (violations if row["status"] == "violation" else checked_ok).append(row)
            print(f"[{product['id']}] {platform} {'違規' if row['status'] == 'violation' else '正常'}："
                  f"{item['title'][:40]} ${item['price']:,}")
        if not matched_any:
            errors.append({"product_id": product["id"], "platform": platform, "stage": "fixture",
                           "error": "fixture 內無符合 variant 的商品"})
    return _dedupe_lowest(violations), _dedupe_lowest(checked_ok), skipped, errors, "fixture"


def main():
    ap = argparse.ArgumentParser(description="音圓亂價監控 - momo / Yahoo / 蝦皮 / 酷澎")
    ap.add_argument("--test-fixture", default="", help="本機測試用 fixture JSON，不連網")
    ap.add_argument("--products", default="", help="只跑指定 product_id（逗號分隔），本機測試用")
    ap.add_argument("--platforms", default="momo,yahoo,shopee,coupang",
                    help="要跑的平台（逗號分隔），預設 momo,yahoo,shopee,coupang")
    ap.add_argument("--out", default="", help="輸出路徑，預設 data/violations.json")
    args = ap.parse_args()

    products = PRODUCTS["products"]
    if args.products:
        want = {x.strip() for x in args.products.split(",") if x.strip()}
        products = [p for p in products if p["id"] in want]
    platforms = [x.strip() for x in args.platforms.split(",") if x.strip()]
    print("載入產品:", len(products), "項")
    print("平台:", ", ".join(platforms), "（pchome / ruten 尚未實作）")

    violations, checked_ok, skipped, errors = [], [], [], []
    platform_status = {}
    fixture = None
    if args.test_fixture:
        fixture = json.loads(Path(args.test_fixture).read_text(encoding="utf-8"))
        print(f"測試模式：使用 fixture {args.test_fixture}，不連網")
        for platform in platforms:
            v, ok, sk, er, st = run_with_fixture(products, fixture, platform)
            violations += v; checked_ok += ok; skipped += sk; errors += er
            platform_status[platform] = st
    else:
        # Yahoo 用 requests，不需要瀏覽器，先跑；失敗也不影響其他平台
        if "yahoo" in platforms:
            v, ok, sk, er, st = run_yahoo(products)
            violations += v; checked_ok += ok; skipped += sk; errors += er
            platform_status["yahoo"] = st
        pw_platforms = [p for p in platforms if p in ("momo", "shopee", "coupang")]
        if pw_platforms:
            try:
                results = run_with_playwright(products, pw_platforms)
                for platform, (v, ok, sk, er, st) in results.items():
                    violations += v; checked_ok += ok; skipped += sk; errors += er
                    platform_status[platform] = st
            except ImportError:
                print("錯誤：找不到 playwright，請先 pip install playwright 並執行")
                print("  python -m playwright install chromium")
                raise SystemExit(2)
            except Exception as e:  # noqa: BLE001 - 瀏覽器失敗也要寫出帶 errors 的結果檔
                print(f"Playwright 執行失敗：{type(e).__name__}: {e}")
                for platform in pw_platforms:
                    platform_status[platform] = "blocked"
                    errors.append({"product_id": "*", "platform": platform, "stage": "playwright",
                                   "error": f"{type(e).__name__}: {e}"[:300]})

    out = {
        "generated_at": datetime.now(TW).isoformat(timespec="seconds"),
        "summary": {
            "total_checked": len(products),
            "violations": len(violations),
            "platforms_checked": platforms,
            "platform_status": platform_status,
            "note": "momo：Playwright；Yahoo：requests+JSON-LD；蝦皮/酷澎：指定商品連結+Playwright；pchome / ruten 尚未實作。",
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
          f"排除 {len(skipped)} 筆，錯誤 {len(errors)} 筆")
    print(f"平台狀態：{platform_status}")
    print(f"已寫入 {out_path}")
    print("下一步：python line_push.py  # 只有新違規才會推 LINE")


if __name__ == "__main__":
    main()
