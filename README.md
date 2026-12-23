# 拾柒表情工坊 V8.0.3

## Telegram 原生使用
/start 後只需四個入口：製作表情、我的表情包、轉換與去背、進階動畫工坊。私人聊天直接傳圖片、影片或 GIF，首次自動建立自訂 Emoji 包，後續素材加入目前的包。用「我的表情包」切換目標，或選「建立新包」建立一般貼圖、自訂 Emoji、靜態適應色彩 Emoji。舊 V7 指令和 Mini App 三個獨立工作空間仍保留。

- 圖片產生 WEBP 靜態表情（100×100）或一般貼圖（512×512）；影片／GIF 產生 VP9 WEBM。傳送時附代表 Emoji；圖片說明以 ! 開頭可要求 AI 去背。AI 僅支援靜態圖，使用本機 CPU U2-Netp ONNX，不提交圖片給外部 AI API。
- 移動、修改代表 Emoji、重新命名、隱藏／恢復清單、刪除單款與最多一筆撤銷（不能刪除最後一款）；整包 ZIP 及複製每次最多 40 款。外部包僅在確認擁有素材使用權後複製，不變更原包；TGS 原始檔保留，尚無 TGS 轉碼。拼圖 2×2 或 3×3 等最多 9 塊。
- WhatsApp、Signal、Discord 靜態格式匯出是自動尺寸和容量調整，不代表自動發布到其他平台；動態跨平台匯出尚未支援。
- 原生及 Mini App 共用私人 SQLite 索引；Mini App 用簽章 Telegram initData 驗證身份。既有 Telegram 包仍保留，可貼連結匯入；既有 CloudStorage 清單仍保留。索引預設為 Render 臨時磁碟，重啟或部署可能清空；請在「我的表情包」下載 JSON 清單，重啟後傳回恢復。可設定 EMOJI_DB_PATH 指向持久磁碟，但本次未加購資源。公開目錄及跨帳號協作尚未實作。
- Telegram webhook 的普通指令和選單即時回覆。較耗時的媒體下載、轉換和表情包操作以單一有界佇列處理；立即回傳收件提示，可按「查看進度」或 /status 取回結果。每位使用者同時僅一個工作，避免重複操作。工作狀態暫存在記憶體（重啟可能失去狀態）；所有 Telegram HTTP 呼叫都有獨立子行程總逾時，工作 API 約 180 秒上限；AI 推論隔離子行程並限制 70 秒。圖片限制 1200 萬像素。工作完成後嘗試 Telegram 主動通知，通知失敗仍可透過 /status 查結果。Gthread 單 worker、四 threads，保留健康檢查。

## 測試
`python -m unittest -v test_emoji_studio.py test_emoji_v8.py test_bounded_http.py`：實際本機編碼、AI 推論以及模擬 Telegram API、狀態流轉、權限隔離、Mini App 驗證、跨平台檔案輸出。模擬不等同手機實機驗收。

## 部署
既有 Render Gunicorn 服務；環境變數 BOT_TOKEN、BOT_WEBHOOK_SECRET，請透過秘密變數配置，不進入版本控制。Telegram webhook 接收 message 與 callback_query。無新增付費服務。

- iOS Mini App 匯出：可用 Telegram 原生 downloadFile、傳回本人 Telegram 聊天、HTTPS 暫存原檔連結（30 分鐘有效），保留透明 PNG；短期檔案以不可猜測權杖分享，傳回聊天必須驗證帳號。建立包的原有上傳方式保留，確定收到 API 400 才嘗試官方 multipart 直接上傳備援。
