"""二次驗證（LK-05）：對剪好的片檢查字幕對齊、Reels 節奏敘事規則，並請 Claude 寫白話評語。

- `engine.run_verification()`：跑一次完整驗證，結果存在專案資料夾 `verify/<剪輯清單檔名>.json`。
- `fixes.apply_fix()`：按「修正」時只改那一個問題對應的字幕，其他剪點與字幕不動。
- `engine.export_reminder()`：輸出前看有沒有未處理的問題（給 LK-06 mp4 輸出與 LK-07 Resolve 輸出共用）。

驗證是提醒不是關卡：不刪資料、不阻止輸出。
"""
