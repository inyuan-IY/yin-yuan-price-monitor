# 音圓亂價監控 — momo / Yahoo / 蝦皮 / 酷澎抓取版

針對音圓產品，去 momo、Yahoo、蝦皮、酷澎搜尋，低於最低可賣價就判定違規，自動推 LINE 給你，並附上商品連結。網頁儀表板用 GitHub Pages 呈現。

> 提醒：`products.json` 裡的 `min_price` 是範例門檻（取自 momo 促銷價），`data/violations.json` 前 3 筆是模擬違規，用來展示 LINE 訊息長相。正式用之前，請先改成你真正的最低價。PChome、露天尚未實作，`scraper.py` 不會去抓，不要誤認已監控。

## 架構

```
GitHub Actions（每天 09:00 / 15:00 / 21:00 台灣時間）
→ scraper.py 檢查各平台
→ 寫出 data/violations.json
→ line_push.py 只有「新違規」才推 LINE
→ commit 回 repo

GitHub Pages（index.html）
→ 讀 data/violations.json，顯示違規清單、價格、連結
```

單獨的 GitHub Pages 是靜態網頁，不會自己定時檢查，一定要配 GitHub Actions 才會自動跑。

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `products.json` | 產品清單：型號、 variant、官方價、最低價、關鍵字 |
| `scraper.py` | momo（Playwright 搜尋）、Yahoo（requests + JSON-LD 搜尋）、蝦皮/酷澎（指定商品連結 + Playwright）、variant 比對、比價、寫 violations.json |
| `line_push.py` | LINE Messaging API 推播，只推新違規，避免重複洗版 |
| `.github/workflows/monitor.yml` | 排程設定 |
| `data/violations.json` | 每次檢查的結果，儀表板就是讀這個 |
| `index.html` | GitHub Pages 儀表板 |

## 快速上線 5 步

### 1. 建 GitHub Repo
在 GitHub 建一個新的 repo（建議 Private），把這個資料夾全部上傳。

### 2. 開 GitHub Pages
Repo → Settings → Pages → Source 選 `Deploy from a branch`，Branch 選 `main`，資料夾選 `/ (root)`，存檔。等 1-2 分鐘就會有網址，例如 `https://你的帳號.github.io/音圓亂價監控/`。

### 3. 改你的產品和最低價
打開 `products.json`，改每一項的 `min_price`，variant 一定要分開：
- 大全配 / 標配 / 單機是不同價格，不能只用型號比
- 有觸控螢幕、沒觸控螢幕也要分開

### 4. 接 LINE（重要）
LINE Notify 已於 2025-03-31 停止服務，現在要用 LINE 官方帳號 + Messaging API：

1. 到 [LINE Official Account Manager](https://manager.line.biz/) 開一個官方帳號（建議開一個內部專用的，不要用對客人的那個）
2. 到 [LINE Developers Console](https://developers.line.biz/console/) 開一個 Provider → 開 Channel（Messaging API），把官方帳號綁上去
3. 在 Channel 的 Messaging API 頁面，複製 `Channel access token`
4. 你先加這個官方帳號好友，第一次發訊息給它，後台 Webhook 會收到你的 `userId`
- 要推到群組：把官方帳號邀進群組，群組 ID 就是 `groupId`，後台要先打開「允許加入群組」設定
5. 回到 GitHub Repo → Settings → Secrets and variables → Actions → New repository secret，設兩個：
- `LINE_CHANNEL_ACCESS_TOKEN`
- `LINE_TARGET_ID`（你的 userId 或 groupId）

### 5. 測試
到 Repo → Actions → 音圓亂價監控 → Run workflow，手動跑一次。
有新違規就會收到 LINE，格式像這樣：

```

商品：PARTY7000 旗艦版 移動攜帶式點歌機 大全配
平台：蝦皮購物
賣家：範例賣家 A
查到價格：$58,800
最低可賣價：$69,000（官方價 $79,900）
低於門檻：$10,200（-14.8%）
發現時間：2026-12-10T15:02:00+08:00
連結：https://shopee.tw/...
```

## momo 抓取方式（2026-12-10 實測）

1. **主路徑**：Playwright 開 Chromium 真實瀏覽器，進 momo 搜尋頁
   `searchShop.jsp?keyword=...`，用 JS 通用抓法掃所有 `/product/<品號>`
   連結與附近卡片文字，解析標題與促銷價（優先抓「促銷價」後面的數字）。
   不綁死某個 class 名，因為 momo 是 Next.js，DOM 常變。
2. **備援路徑**：搜尋頁被擋或無結果時，改開 `products.json` 的
   `official_url` 商品頁，讀 Open Graph `product:price:amount`（即促銷價）
   與 `og:title`。官方促銷價若跌破 `min_price` 本身就是違規訊號。
3. **只比 variant，不只比型號**：標題必須通過 `scraper.py` 裡的
   `VARIANT_RULES`（例如大全配要含「大全配」且不能含「標配」），組合包
   （JBL 喇叭、派對組、擴音等）與賣家自創的「標準版／超值版／豪華版」
   一律排除，改列進 `data/violations.json` 的 `skipped`，方便人工複核，
   不會誤報也不會默默丟掉。
4. **momo 賣家欄位**：momo 主要是平台自營／廠商出貨，搜尋卡片通常不顯示
   個別賣家名稱，`seller` 統一寫「momo購物網」，這是平台限制。
5. **被擋不硬闖**：抓不到時寫 `summary.platform_status.momo = blocked`
   並記錄 `errors`，違規 0 筆就只是「這次沒抓到」，不是「市場沒亂價」。

### 本機測試（不用真的連 momo）
```bash
python scraper.py --test-fixture /tmp/momo_fixture.json --products PARTY7000-full,PARTY7000-std,N2-800-full --out /tmp/out.json
```
只測試 variant 比對、價格解析與違規判斷邏輯。2026-12-10 實測：用當天從 momo
實際查到的標題與價格（PARTY7000 大全配 69,000、標配組 62,000、N2-800 大全配
64,200，皆等於範例門檻、未違規），3 筆官方品正確判為正常，9 筆組合包／別的
variant 正確排除（包含一個 68,352 元的 JBL 組合包，若只比型號會誤報為違規）；
另以一筆假設的 58,800 元大全配驗證違規流程，`line_push.py` 訊息格式正確。

## Yahoo 抓取方式（2026-12-10 實測，真的抓得到）

1. **不用瀏覽器**：`requests` 直接抓 `https://tw.buy.yahoo.com/search/product?p=...`
   就回 HTTP 200（舊的 `tw.search.buy.yahoo.com` 已回 404，不要再用）。
   搜尋頁有 JSON-LD 結構化資料，每筆含 name / price / url / seller（Yahoo購物中心）。
   JSON-LD 只含搜尋結果前 9-20 筆，超過就看不到。
2. **版名對照是推測的**：Yahoo 賣家不寫「大全配/標配」，寫「豪華全配/標準全配/
   超值全配/無敵全配」。程式假設豪華全配 ≈ 大全配、標準全配 ≈ 標配；
   「超值全配」無法確定對應哪個 variant，一律 skipped 人工判斷；
   「無敵全配」在實測中永遠是「+麥克風/喇叭」的組合包，直接排除。
   單機/無觸控版標題常完全不寫 variant，程式用「無觸控、無全配字樣」推定，
   違規記錄會加 `note` 提醒人工確認。**Yahoo 抓到的違規，第一次請務必點連結
   人工確認版名對不對，再去處理。**
3. **實測結果（2026-12-10 當天真實 Yahoo 資料，10 項產品全測）**：
   違規 13 筆，正常 0 筆。PARTY7000 豪華全配A 68,875、豪華全配B 67,640、
   標準全配 58,900；N2-800 豪華全配A 58,950、豪華全配B 57,780、標準全配
   49,500；STAR-55 單機 48,355、含觸控 55,946；P-268 2TB 38,475；
   STAR-15 單機 37,905、含觸控 42,655（以上價格皆低於範例門檻）。
   N2-350 在 Yahoo 查無上架，記為錯誤而非違規。組合包與別的 variant
   共排除 109 筆，包含 20 筆無敵全配、17 筆「超值一起購」組合包。

### 只跑 Yahoo（本機可直接驗證，不用瀏覽器）
```bash
python scraper.py --platforms yahoo --products PARTY7000-full,N2-800-full --out /tmp/yahoo_live.json
```
2026-12-10 實測：4 項產品跑出 6 筆違規，`platform_status: yahoo=ok`，
`line_push.py` 訊息格式驗證正確。

## 蝦皮抓取方式（2026-12-10 實測：搜尋被擋，改用指定連結）

1. **搜尋走不通**：`api/v4/search/search_items` 回 403 error 90309999，
   先開首頁拿 cookie 也一樣；搜尋頁 HTML 是空殼，完全無商品資料。
   所以蝦皮不做全站搜尋，改用 `products.json` 的 `shopee_urls` 指定賣場。
2. **指定連結怎麼抓**：Playwright 開商品頁讀 JSON-LD（Product.offers.price）。
   搜尋引擎爬蟲拿得到同一頁的 JSON-LD，實測大旺音響 PARTY-7000 全配版
   70,500 元有完整 JSON-LD。價格區間（例如 $62,000 - $71,500）的多規格賣場
   無法對應單一 variant，改列 skipped，不硬判。
3. **已收錄的連結**：PARTY7000 大全配 9 個（大旺、泉聲、榮哥音響等）、
   標配 2 個、N2-800 標配 3 個，共 14 個，寫在 `products.json`。
   其餘產品（N2-800 大全配、STAR-55、STAR-15、P-268、N2-350）尚未收錄，
   會在 `errors` 留 `not_covered` 記錄。新賣家出現時，請把商品連結加進
   `products.json` 的 `shopee_urls` 即可，不用改程式。
4. **本機測試**：用搜尋結果的真實標題/價格測比對邏輯，
   全配大優惠 66,000 元判違規、標配 61,000 元判違規、標配 65,000 元判正常，
   組合包（YAKO、JBL、派對組）正確排除。Playwright 開商品頁本身在本機
   沙箱測不了（proxy 擋 Chromium），要以上傳後 Actions 結果為準。

## 酷澎抓取方式（2026-12-10 實測：搜尋被擋，改用指定連結）

1. **搜尋走不通**：搜尋頁、商品頁、API 用 curl/requests 全部回 403 Akamai，
   和 momo 同一個防護。改用 `products.json` 的 `coupang_urls` 指定商品連結，
   Playwright 開商品頁讀第一個 `$` 金額（商品頁第一個 $ 金額就是售價，
   搜尋引擎快取頁實測：全配版 $66,000，賣家大旺國際股份有限公司）。
2. **已收錄的連結**：PARTY7000 全配版 3 個、N2-800 標配 1 個，共 4 個。
   酷澎 Playwright 在 Actions 上能不能過 Akamai 尚未驗證，第一次跑請看
   `platform_status` 是 `ok` 還是 `blocked`。若也被擋，替代方案是付費
   第三方抓取服務（Apify / Bright Data 等）。
3. **本機測試**：用搜尋結果的真實標題/價格測比對邏輯，全配版 66,000 元判違規，
   無 variant 字樣的 59,000 元正確排除（不硬判），含史密斯藍芽音響的
   87,000 元組合包正確排除。

## 已知限制，老實先說

- **momo 仍被擋**：GitHub Actions Run #2（2026-12-10 23:22）證實，
  Playwright 在 Actions 上也被 Akamai 擋 403，`platform_status=momo:blocked`、
  錯誤 20 筆。本機沙箱連 Playwright 的 Chromium 都會被 egress proxy 擋
  （`ERR_TUNNEL_CONNECTION_FAILED`，連 example.com 也一樣），所以本機
  無法驗證任何 Playwright 路徑。
- **Yahoo 是目前唯一本機驗證過、且不需要瀏覽器就能抓的平台**，但版名對照
  是推測的，違規請人工確認；JSON-LD 只含前 9-20 筆搜尋結果。
- **蝦皮、酷澎只抓指定連結**：新賣家不會自動被發現，要人工加連結；
  Playwright 在 Actions 上能否通過兩站的防護尚未驗證。
- **PChome、露天尚未實作**。
- **抓太頻繁會被擋**：每天只跑 3 次、每次請求間隨機延遲，不要改成每 10 分鐘。
- **官方價等於範例門檻**：`min_price` 是取自 momo 促銷價設的，所以官方品
  本身永遠不會違規；真正的違規要等第三方賣家或官方降價才會出現。請改成
  你真正的最低價再正式用。
- **組合包要人工確認**：賣家標題常寫「大全配」但內容是標配，第一次出現的
  違規建議你點連結人工確認一次，再去處理。被排除的商品都在
  `violations.json` 的 `skipped` 裡，可以自己看。
- **GitHub Actions 免費額度**：Private repo 每月 2000 分鐘，每天跑 3 次很夠用。Public repo 則不限分鐘，但程式碼和價格都會公開，建議用 Private。

## 下一步可以再做的

- 上傳後跑一次 Actions，看各平台 `platform_status` 是 `ok` 還是 `blocked`
  （Yahoo 預期是 ok；momo 已知是 blocked；蝦皮/酷澎待驗證）
- 把 PChome、露天接上；幫蝦皮/酷澎還沒收錄的產品補指定連結
- 違規加上截圖存證
- 儀表板加上「已處理 / 忽略」按鈕
- 同一個賣家多次違規，LINE 合併成一則，不要一筆一則
