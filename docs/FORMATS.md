# 共用格式：腳本表與剪輯清單（LK-01 定）

第 2 波三條開發線（LK-02、LK-03+04、LK-05+07）都照這份做。**要改格式**：改程式（`src/kuencut/formats/`）、
改這份文件、把 `VERSION` 加一，並通知其他開發線——讀寫程式只認自己那一版，舊版檔會被擋下並說明。

## 共通規則

- 兩份都存在**專案資料夾根目錄**（一支影片 = 一個資料夾，裡面另有 `kuencut-project.json` 記片名與進度）。
- 檔案是 JSON：UTF-8（無 BOM）、中文原樣不跳脫、縮排 2 格、換行 LF、檔尾一個換行、鍵照下表順序。
  一律用 `load()`／`save()` 讀寫（`save` 先寫暫存檔再換上去）；讀進來再存回去一字不差（`tests/test_formats.py`）。
- 欄位**一個都不能少、也不能多**：多了不認得的欄位會被擋（避免某條線自己偷加欄位，其他條讀不到）。
- 錯誤訊息是白話中文，會講到第幾列／第幾段、哪一欄（`kuencut.jsonfile.FormatError`）。
- 畫面類型／軌道的值共用一組：`narration`（口播）、`broll`（B-roll）、`photo`（照片）。

## 腳本表 `script_sheet.json`

程式：`kuencut.formats.script_sheet`｜範例：`src/kuencut/formats/samples/script_sheet.json`｜寫：LK-02｜讀：LK-03／04／05

| 欄位 | 型別 | 意思 |
|---|---|---|
| `format` | 文字 | 固定 `kuencut.script_sheet` |
| `version` | 整數 | 目前 `1` |
| `title` | 文字 | 片名 |
| `rows` | 清單 | 每一列一筆，欄位如下 |
| `rows[].row` | 整數 | 第幾列，從 1 開始連號；剪輯清單的 `script_row` 對應它 |
| `rows[].section` | 文字 | 段落（開場、重點一、結尾…） |
| `rows[].line` | 文字 | 台詞；沒有台詞的畫面寫空字串 |
| `rows[].shot_type` | 文字 | 畫面類型：`narration`／`broll`／`photo` |
| `rows[].shooting_tip` | 文字 | 拍攝建議 |
| `rows[].est_seconds` | 數字 | 預估秒數（可有小數，≥ 0） |
| `rows[].presentation` | 文字 | 呈現建議（字幕強調、轉場、圖卡…） |

## 剪輯清單 `edit_list.json`

程式：`kuencut.formats.edit_list`｜範例：`src/kuencut/formats/samples/edit_list.json`｜寫：LK-04｜讀：LK-05／06／07

時間一律用**格**（整數），不用秒，避免小數誤差；**所有格數都用本檔的時間軸格率算**（素材是 60 fps 也照時間軸格率換算）。秒數換算用 `EditList.frames_to_seconds()`／`seconds_to_frames()`
（格率用分數存，29.97 寫成 `30000/1001`）。

| 欄位 | 型別 | 意思 |
|---|---|---|
| `format` | 文字 | 固定 `kuencut.edit_list` |
| `version` | 整數 | 目前 `1` |
| `fps_num`／`fps_den` | 整數 | 時間軸格率＝分子／分母（30 fps 寫 30／1） |
| `width`／`height` | 整數 | 輸出畫面大小（Reels 直式 1080／1920） |
| `clips` | 清單 | 時間軸上的每一段，欄位如下 |
| `clips[].id` | 文字 | 這一段的代號，整份不重複 |
| `clips[].track` | 文字 | 哪一軌：`narration`／`broll`／`photo` |
| `clips[].source` | 文字 | 素材檔，**相對專案資料夾**、用 `/` 分隔（`footage/A001.mp4`）；不能是絕對路徑或 `..` |
| `clips[].source_in` | 整數 | 從素材開頭算第幾格開始（含） |
| `clips[].source_out` | 整數 | 到第幾格（不含），要大於 `source_in` |
| `clips[].timeline_in` | 整數 | 放在時間軸第幾格；這段在時間軸佔 `source_out − source_in` 格 |
| `clips[].script_row` | 整數或 `null` | 對應腳本表第幾列；沒有對應寫 `null` |
| `clips[].subtitles` | 清單 | 這一段的字幕（通常只有口播段有） |
| `clips[].subtitles[].text` | 文字 | 字幕文字 |
| `clips[].subtitles[].start`／`end` | 整數 | 時間軸格數，含頭不含尾；必須落在這一段的時間軸範圍內 |

- **照片**沒有格可言：`source_in` 寫 `0`，`source_out` 寫它在時間軸上要停留的格數。
- 驗證步驟可用 `edit_list.missing_script_rows(剪輯清單, 腳本表)` 找出引用了、但腳本表沒有的列號。
- 素材格率與時間軸格率不同時（例如素材 60 fps、時間軸 30 fps），素材裡的位置一樣換算成時間軸格數再寫；
  換算由寫剪輯清單的 LK-04 負責，讀的一方不用知道素材原本的格率。

## 圖卡 `cards.json`（LK-10）

程式：`kuencut.cards`｜寫：剪輯（「開始剪輯」時照呈現建議建議、剪輯頁改）｜讀：預覽與 mp4（燒進畫面）、Resolve 輸出、二次驗證

**不是剪輯清單的一部分**：剪輯清單（上面那份）的格式與 `VERSION` 不動。圖卡記的是「放在腳本第幾列」，
不記格數——剪輯頁與 A／B／C 三個版本各自從自己的剪輯清單算出位置（那一列的口播從哪一格講到哪一格），
所以 B 版換了開場，圖卡仍跟著原本那句。那一列沒剪進去，圖卡就不出現。

| 欄位 | 型別 | 意思 |
|---|---|---|
| `format` | 文字 | 固定 `kuencut.cards` |
| `version` | 整數 | 目前 `1` |
| `sheet_hash` | 文字 | 產生建議當時，腳本表「呈現建議寫了圖卡／字卡」那幾列（列號、台詞、呈現建議）的指紋；那幾列改過，重新剪輯時才重新建議（使用者改過的圖卡會被換掉） |
| `note` | 文字 | 給使用者看的說明（例：這次沒連上 Claude）；沒有寫空字串 |
| `cards` | 清單 | 每張圖卡，欄位如下 |
| `cards[].id` | 文字 | 代號（`c1`、`c2`…），整份不重複 |
| `cards[].row` | 整數 | 腳本表第幾列；一列最多一張 |
| `cards[].style` | 文字 | `title`（大標題）／`list`（清單）／`number`（數字強調） |
| `cards[].lines` | 清單（文字） | 大標題 1 行（12 字內）；清單 2～4 點（每點 10 字內）；數字強調 `[大數字（8 字內）, 小字（12 字內，可空白）]` |

- 只看呈現建議寫了「圖卡」或「字卡」的列；一列都沒有就是空清單，剪輯跟沒有這個功能時一模一樣。
- 做好的圖卡影片（透明背景 ProRes 4444，1080×1920）暫存在 `cut/cards/`，同樣內容不重做；Resolve 輸出時複製一份到輸出資料夾的 `圖卡/`。
