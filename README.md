# 音圓亂價監控 — 範例版

針對音圓產品，去蝦皮、momo、PChome、Yahoo、露天搜尋，低於最低可賣價就判定違規，自動推 LINE 給你，並附上商品連結。網頁儀表板用 GitHub Pages 呈現。

> 範例版提醒：`products.json` 裡的 `min_price` 是範例門檻，`data/violations.json` 前 3 筆是模擬違規，用來展示 LINE 訊息長相。正式用之前，請先改成你真正的最低價。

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
| `scraper.py` | 檢查骨架：讀產品、比價、寫 violations.json |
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

## 已知限制，老實先說

- **蝦皮最難抓**：蝦皮現在對未登入訪客不顯示關鍵字搜尋結果。範例版先用搜尋連結當入口，正式版建議改用指定賣場連結、官方 API，或 Apify / Playwright 補抓。
- **momo、PChome 有防爬蟲**：抓太頻繁會被擋，範例是每天 3 次，不要改成每 10 分鐘。
- **組合包要人工確認**：賣家標題常寫「大全配」但內容是標配，第一次出現的違規建議你點連結人工確認一次，再去處理。
- **GitHub Actions 免費額度**：Private repo 每月 2000 分鐘，每天跑 3 次很夠用。Public repo 則不限分鐘，但程式碼和價格都會公開，建議用 Private。

## 下一步可以再做的

- 把 `scraper.py` 換成 Playwright 真抓版
- 違規加上截圖存證
- 儀表板加上「已處理 / 忽略」按鈕
- 同一個賣家多次違規，LINE 合併成一則，不要一筆一則
