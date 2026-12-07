---
id: LK-15
title: 素材站改成Pixabay與Coverr
status: 開發中        # 待開發 | 開發中 | 完成 | 作廢
roles: [創作者]
owner: kuen-win-lk15
depends: [LK-09]
spec: docs/SPEC.md#3-功能細節
created: 2026-12-07
updated: 2026-12-07
---

## 目的（要解決什麼問題）

創作者申請好了 Coverr 的免費金鑰，想在「上網找」用 Coverr 找 B-roll；Pexels 不再開放 API，留著只會一直出錯，要拿掉。

## 使用角色與情境

- 創作者本人，在自己的 Windows 電腦、kuencut 視窗的「素材」分頁按「上網找」（同 LK-09）。

## 逼問紀錄

- 問：Coverr 怎麼放進來／答：2026-12-07 回「可以」——照建議當另一家素材站並排出候選；Coverr 只有影片，只在 B-roll 列出現；金鑰由他自己在 app 的「素材站金鑰」視窗貼（agent 不經手金鑰）／因此：照 LK-09 的做法多接一家，不另開流程。
- 問：Coverr 免費金鑰要標「Video by 作者 on Coverr」、挑了要回報下載，可以照規定做嗎／答：同一則回「可以」／因此：候選卡與預覽寫 Coverr 的標註；用 Coverr 給的下載網址抓檔（Coverr 文件說這樣就算一次下載）。
- 問：（使用者主動）／答：「幫我刪掉 Pexels，因為他不開發 API 了」／因此：素材站剩 Pixabay＋Coverr；已經挑進專案的 Pexels 素材不動（那是使用者專案裡的檔）。
- 誰看得到、誰能改：沒有新頁面或新資料種類（金鑰視窗換一格、候選卡多一行標註），照 LK-09：只有本人在這台電腦用，全部看得到、全部能改。

## 需求細節

- 素材站：Pixabay（影片、照片）＋ Coverr（只有影片）。照片列不問 Coverr；只填 Coverr 時照片列照 LK-09「不夠再補另一種」給影片。
- Coverr：`https://api.coverr.co/videos`，金鑰放 `x-api-key` 標頭；頁數從 0 算；只找免費片（`filter=is_premium:false`，回來的付費片也丟掉——免費金鑰拿付費片會有浮水印）。
  縮圖用 `thumbnail`、預覽用 `urls.mp4_preview`、下載用 `urls.mp4_download`（抓這個網址 Coverr 就記一次下載）；作者欄位 Coverr 文件沒寫死，常見寫法都認，沒有就寫「Video on Coverr」。
- 標註：Coverr 的候選卡與預覽寫「Video by 作者 on Coverr」，作者與 Coverr 都能點。
- 金鑰視窗：Pixabay、Coverr 兩格，說明附 Pixabay 說明頁與 Coverr 開發者頁（https://coverr.co/developers）。
- 拿掉 Pexels：不再找；舊的 Pexels 金鑰不用、下次存金鑰時從設定檔清掉；以前找到還沒挑的 Pexels 候選不顯示、不能挑；已經挑進專案的 Pexels 素材照常留著、剪輯輸出照舊、標籤照樣寫「免費素材・Pexels」。
- 下載只接受 pixabay.com、coverr.co 的 https 網址。
- 欄位權限：不涉及（沒有新資料種類；單一使用者、本機資料）。
- 誰能改：創作者本人。

## 條件確認

不適用：沒有會讓資料出現或消失的新條件——舊的 Pexels 候選不顯示是使用者要求拿掉 Pexels 的直接結果，已挑進專案的素材不動

## 這次可能會弄壞什麼

- W1 LK-09 用 Pixabay 找、挑、放進那一列：照常
- W2 舊專案已經挑進來的 Pexels 素材：照常留在那一列、照常剪輯與輸出

## 驗收標準

- [x] W1 只填 Pixabay 時照常找得到候選、挑一個放進那一列並剪進去（自動測試 test_one_site_is_enough、test_pick_puts_it_in_the_row_and_cut_uses_it）
- [x] W2 已挑進專案的素材不受影響：拿掉 Pexels 只動「還沒挑的候選」與金鑰，footage 與剪輯輸出沒改（test_old_pexels_candidates_are_hidden_and_cannot_be_picked；footage／cutting 程式未動）
- [x] 金鑰視窗只剩 Pixabay、Coverr 兩格，說明附兩家網址
- [x] 填 Coverr 金鑰後按「上網找」，B-roll 列出現 Coverr 的候選，卡片寫「Video by 作者 on Coverr」，付費片不出現
- [x] Coverr 金鑰錯、超過次數、斷線各有一句白話，另一家照樣給候選
- [ ] 用使用者自己的 Coverr 金鑰在真的 Coverr 找一次：B-roll 列有候選、挑一個能下載進專案並剪進去

## 邊界（明確不做什麼）

- 不做 Coverr 的付費片、不做 Coverr 的語意搜尋（beta、要另外申請）。
- 不動已經挑進專案的 Pexels 素材。
- agent 不經手使用者的金鑰；不代註冊或填網站表單。

## 開發備註（/dev 填寫）

- 走查等級：縮小走查（四題皆否：沒有權限、狀態流程、金錢或不可逆；沒拿掉回應欄位——候選格式不變）。
- 做法：`stock.py` 拿掉 `_pexels`、加 `_coverr`；`PROVIDERS` 改成 pixabay＋coverr，`LABELS` 留 Pexels 的名字給舊素材顯示；`state()`／`pick()` 濾掉不再支援的素材站候選。
  畫面：`index.html` 金鑰視窗、`stock.js`（`PROVIDERS` 常數、`coverrCredit()` 標註）。
- Coverr API 依 https://api.coverr.co/docs/（2026-12-07 讀）。文件沒寫作者欄位與每個檔的解析度；寬高用 `max_width／max_height`。
- 測試：`tests/test_stock.py`（假 Coverr＋假 Pixabay，29 條）。
- 走查（真人眼看）W1、金鑰視窗、Coverr 候選：背景瀏覽器 `cache/walk/walk_lk15.py`，暫存示範專案、假素材站（tests 的 FakeWeb）、假 Claude；沒填金鑰按「上網找」→ 跳金鑰視窗（只剩 Pixabay、Coverr 兩格）→ 填 Coverr 測試值儲存 → 第 4 列出 Coverr 候選，卡片「Video by Ann on Coverr」（橫的另標「・橫的」）、付費片沒出現、預覽寫標註與「在 Coverr 看原頁」；主控台沒有錯誤。Pixabay 一家的路徑由自動測試走。
- 走查（真人眼看）W2：沒有用舊專案走畫面——已挑進專案的素材讀的是 footage 的紀錄（沒改），由自動測試確認候選濾掉、不能再挑；剪輯輸出程式未動。
- 還沒驗：最後一條要使用者自己的 Coverr 金鑰在真的 Coverr 試；試過才標完成。
