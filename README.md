# 音圓亂價監控 — momo 真實抓取版

針對音圓產品，去 momo 搜尋，低於最低可賣價就判定違規，自動推 LINE 給你，並附上商品連結。網頁儀表板用 GitHub Pages 呈現。

> 提醒：`products.json` 裡的 `min_price` 是範例門檻（取自 momo 促銷價），`data/violations.json` 前 3 筆是模擬違規，用來展示 LINE 訊息長相。正式用之前，請先改成你真正的最低價。蝦皮、PChome、Yahoo、露天尚未實作，`scraper.py` 不會去抓，不要誤認已監控。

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
| `scraper.py` | momo 真實抓取：Playwright 開搜尋頁、variant 比對、比價、寫 violations.json |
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

## 已知限制，老實先說

- **Playwright 能不能過 momo 的 Akamai，尚未驗證**：curl / requests / node
  fetch 直接拿都是 HTTP 403；本機沙箱連 Playwright 的 Chromium 都會被
  egress proxy 擋（`ERR_TUNNEL_CONNECTION_FAILED`，連 example.com 也一樣），
  所以本機無法驗證。GitHub Actions 跑者是直接上網、沒有沙箱 proxy，
  Playwright 是不用付費第三方服務的前提下最有機會成功的做法，但要以上傳後
  第一次 Actions 執行結果為準——看 `platform_status` 是 `ok` 還是 `blocked`。
  若 Actions 也被擋，替代方案：改抓官方商品頁清單、或用搜尋頁公開資料、
  或接 Apify / Bright Data 等付費第三方服務。
- **蝦皮、PChome、Yahoo、露天尚未實作**：`scraper.py` 只抓 momo，其他平台
  只有搜尋連結模板與註解。蝦皮最難抓，對未登入訪客不顯示關鍵字搜尋結果。
- **momo 有防爬蟲**：抓太頻繁會被擋，每天只跑 3 次、每次搜尋間隨機延遲
  3-8 秒，不要改成每 10 分鐘。
- **官方價等於範例門檻**：`min_price` 是取自 momo 促銷價設的，所以官方品
  本身永遠不會違規；真正的違規要等第三方賣家或官方降價才會出現。請改成
  你真正的最低價再正式用。
- **組合包要人工確認**：賣家標題常寫「大全配」但內容是標配，第一次出現的
  違規建議你點連結人工確認一次，再去處理。被排除的商品都在
  `violations.json` 的 `skipped` 裡，可以自己看。
- **GitHub Actions 免費額度**：Private repo 每月 2000 分鐘，每天跑 3 次很夠用。Public repo 則不限分鐘，但程式碼和價格都會公開，建議用 Private。

## 下一步可以再做的

- 上傳後跑一次 Actions，看 `platform_status` 是 `ok` 還是 `blocked`
- 把蝦皮、PChome 接上（蝦皮需指定賣場連結或官方 API）
- 違規加上截圖存證
- 儀表板加上「已處理 / 忽略」按鈕
- 同一個賣家多次違規，LINE 合併成一則，不要一筆一則
