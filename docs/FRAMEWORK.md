# FRAMEWORK.md — Agent 協作框架（總覽 + 決策紀錄）

> **框架版本：v6.1.0**（版號規則見 §2.9；此為單一事實來源，`scripts/agent-status.sh` 簡報會讀這裡）
>
> 本檔記錄**協作框架本身**：角色入口怎麼設計、為什麼這樣設計、歷次變更。
> 框架的變更由 `framework` 入口討論與落地（豁免功能票）；每次變更**必須**同時
> (1) bump 上面的版號、(2) 在 §3 決策紀錄補一列（版號 / 日期 / 改了什麼 / 為什麼）。
> 產品功能的規格請看 `docs/SPEC.md`；工程規範請看 `AGENTS.md`。

## 1. 框架總覽

```
新對話開始
   │（模板未初始化 → 先進 [setup] 初始化精靈，完成後才有下面的流程）
   ▼
[team-leader] 專案現況簡報（SPEC 狀態 / ticket 看板 / 分支環境 / 平行現場）
   │            └─ 從第一句話判斷入口，簡報最後一行講出入口與接下來要做什麼（不問；判斷不出來才問）
   │
   ├─→ [pm]        非工程師入口（不懂 code 的 PM/案主）：先 grill，再確認五件事
   │                （誰用/目的/驗收/邊界/誰看得到誰能改）→ 開票 tickets/（規劃只住在票裡，不動 SPEC）；
   │                使用者要的話 agent 主導、白話幫他開發並上實機
   │                討論過程與 demo 素材 → cache/（不進 git）
   │
   ├─→ [dev]       工程師入口：無票不開發 → 衝突/資安檢查 → 實作 → 驗證與走查 → 推進票況
   │
   │   ↑ pm 與 dev 能力相同（都先開票、共用「分支與出貨流程」）；差在使用者是誰與呈現方式。
   │   共用出貨流程：make worktree n=<票號>（自己的隔離工作區，從最新 origin/stage 開 feature/<票號>）
   │     → 依票實作 → 檢查綠燈 → 走查 → 問使用者 → 在主目錄 merge 回 stage（同一次寫 SPEC）
   │     → 實機測試 → 驗收 → make worktree-clean
   │
   └─→ [framework] 框架入口：討論與修改框架本身（入口、規則、資料夾約定）
                    → 提案拍板前先派對抗審查 → 落地後在本檔決策紀錄補一列（豁免票）
                    → 併 stage 前對照提案再審一次；動到 skill／agent 檔的另派校對者
```

### 資料夾與規則檔的分工

| 位置 | 進 git | 角色 |
|------|:------:|------|
| `AGENTS.md` | ✅ | 唯一工程契約（規範「必須怎麼做」；`{{…}}` 佔位符由 setup 填寫） |
| `CLAUDE.md` | ✅ | Claude Code 入口行為（session 開始先 team-leader）與 adapter 說明 |
| `.agents/skills/` | ✅ | 所有角色入口與工作流的 canonical（單一來源） |
| `.claude/skills/` | ✅ | Claude Code adapter，只指回 canonical，不放第二套邏輯 |
| `.claude/agents/` | ✅ | 自訂審查 subagent（規格、測試計畫、畫面與文案、框架提案、skill 校對）；一個檔就是全部，不分 canonical／adapter |
| `.claude/settings.json` | ✅ | Claude Code hooks（開場簡報與六道閘門）與權限 |
| `.githooks/` | ✅ | 版控內的 git hooks；每個 clone 跑一次 `make hooks` 才生效（選用） |
| `scripts/framework-config.sh` | ✅ | 專案層設定（專案名、舊制票號前綴、產品目錄、畫面檔樣式、開工作區要複製的本機檔案、不准接管線的檢查指令、健康檢查 URL） |
| `.template-uninitialized` | ✅ | 模板未初始化標記；存在時 SessionStart 導向 setup，由 setup 刪除 |
| `tickets/` | ✅ | 功能票（產品開發唯一依據；還沒上 `stage` 的規劃只住在這裡） |
| `docs/SPEC.md` | ✅ | 產品「目前實際行為」單一事實來源（寫點在合流 `stage`） |
| `docs/FRAMEWORK.md` | ✅ | 框架設計與決策紀錄（本檔） |
| `docs/harness/` | ✅ | agent 派工制度（門檻、模板、判準、可機制化清單） |
| `.claude/worktrees/` | ❌ | 各條 session 的隔離工作區（`make worktree` 開、`make worktree-clean` 收） |
| `cache/` | ❌ | 戰情資料（PM 討論過程、demo 素材、示意圖 `cache/demos/`），可隨時丟棄——所以收工作區前要先搶救（`worktree-clean` 會做） |

### Harness 原語對照（為什麼入口用 skill 做）

| 原語 | 特性 | 本框架的用法 |
|------|------|--------------|
| Skill（slash command） | 載入主對話、可互動提問；**看得見整段對話** | 角色入口（pm/dev/framework/team-leader）＋ setup 精靈（都需要來回討論）；`ui-design`／`ux-writing`／`user-walkthrough`／`grilling` 等工作流 |
| Subagent（Agent 工具，背景執行） | 獨立 context、跑完自動通知、不可互動 | 長任務背景執行——唯讀調查、demo 素材（pm）、依票實作於隔離 worktree（dev）；進行中每回合回報一行狀態 |
| 自訂 subagent（`.claude/agents/`） | 獨立 context 的**全新實例**，看不到主對話已經下過的結論（包括錯的） | 審查與校對——「fresh eye」這個性質只有它做得到。每個檔裡最重要的是「讓它有效的那一句」 |
| CLAUDE.md 指令 | 每 session 自動載入 | 觸發「開場先 team-leader / 未初始化先 setup」；只有 Claude 每次必讀的規則才放這裡 |
| Hook（Claude Code） | 工具呼叫前後的攔截 | SessionStart（開場規則與即時狀態；恢復／壓縮後改注入「接續中的 session」；未初始化改注入 setup 引導）＋ PreToolUse 七道閘門（票務、畫面、示意圖文字、git 同步、git 波及範圍、檢查管線、看得到的瀏覽器） |
| git hook（`.githooks/`） | 跟用哪個 agent 無關；每個 clone 要自己啟用 | commit 前擋衝突標記、推 `stage`／`prod` 前跑通用關卡、開發分支 commit 後自動推（選用，`make hooks`） |

## 2. 框架規則摘要

1. **入口紀律**：新 session 先 team-leader 簡報，**無例外**（SessionStart hook 會注入開場規則與即時狀態，
   簡報直接沿用、不重跑指令）。接著**從第一句話判斷入口**（pm / dev / framework），簡報最後一行用白話講出
   入口與接下來要做什麼，然後直接開始——**不問**。只有沒有任務（只打招呼）、或分不出要改功能還是改協作規則時，
   才用 AskUserQuestion 問。上線／部署的請求不算入口，直接照 AGENTS.md「分支與出貨流程」與「部署」。
   - **恢復／壓縮後接續的對話不算新 session**：不重做簡報、不重新判斷入口，沿用已在用的入口。
   - **換工作樹＝換現況**：開場 hook 報的是 session 根目錄那一棵；到別棵工作樹做事，
     就在那裡重跑一次 `scripts/agent-status.sh`。
   - **任何入口（pm / dev / framework）被進入時，都要先回報專案現況**（壓縮版 ≤10 行，帶角色視角）；
     本對話已簡報過則改 3 行內差異更新。
2. **無票不開發**（產品程式碼）：新功能 / 行為修改必須有 `tickets/` 的票；純問答、調查、不改行為的救火豁免。
   由 PreToolUse hook（`scripts/ticket-gate-hook.sh`）**機制化強制**：無「待開發/開發中」票時，
   `PRODUCT_DIRS` 內的檔案寫入直接被擋；救火經使用者同意後以 `cache/hotfix-override` 暫時放行，事後補票。
   **閘門認得工作區**：工作區的名稱是票號時，只看**那一張票**是不是待開發／開發中
   （別張票在開發中不算數）；主目錄與不是用票號命名的工作區維持「有任何一張就放行」。
   票的格式與一致性由 `scripts/ticket-lint.sh` 檢查（`make ticket-lint`，含在 `make check`）。
3. **PM 必問五件事**：誰使用、目的、驗收標準、邊界、誰看得到／誰能改（最後一件在全新的頁面、區塊或欄位時問）
   ——沒確認不開票。需求一進來先 grill；問取捨題、規則題時用對方看得到的情境命名，不用演算法或統計術語。
   **PM 入口也能實際開發**（給不懂 code 的人用，agent 主導、白話回報），但**開發前一樣先開票**，
   無票不開發不豁免；pm 與 dev 差在使用者是誰與呈現方式，不在能力。
4. **票三態**：待開發 → 開發中 → 完成（作廢標記不刪檔）。開票一律用 `make new-ticket`
   （`scripts/new-ticket.sh`：先問遠端、也掃這台機器上其他工作區再取號，防撞號；不手寫票檔、不自己取號）；
   多 session 平行以**領票制**協作（標「開發中」同時填 `owner`，他人票不碰，見 `tickets/README.md`）。
   票之間有先後就寫 `depends`：那張還沒進 `stage` 時，從它的分支開工作區，不叫使用者等
   （`tickets/README.md`〈相依的票〉）；同一條線的幾張票放同一個工作區（`make ticket-handoff`）。
5. **兩道確認閘**：開票後→問「現在開發嗎？」同意才動工；檢查綠燈後→問「上實機嗎？」
   同意才 merge/push/部署。授權單次有效，不跨票、不跨回合延續。
   （開發分支的自動推送不在這道閘內：它只在啟用 `make hooks` 後才有，而且永遠不碰 `stage`／`prod`，見第 19 點。）
6. **框架變更豁免票**：走 framework 入口討論確認後直接改，但**必須**在本檔決策紀錄留痕。
   框架變更也在自己的工作區做（`make worktree n=FW-<短名>`）。審查有固定的三個點，都是流程文字、沒有 hook 發動：
   提案拿給使用者拍板前派 `adversarial-reviewer` 審提案；落地後、併 `stage` 前拿已審的提案與 diff 再審一次；
   這一批動到 skill 或 subagent 檔時，另派 `skill-change-proofreader` 校對（校對不是對抗審查，兩者不互相取代）。
   純錯字、只動決策紀錄那一列不必派。
7. **canonical/adapter 一致**：改工作流先改 `.agents/skills/`，再確認 `.claude/skills/` adapter 與
   CLAUDE.md / README / team-leader 入口清單同步。**自訂 subagent（`.claude/agents/`）不分兩份**：
   一個檔就是全部。skill 的 adapter 可以只寫「去讀 canonical」，因為那段字載進主對話、再由主對話去讀；
   subagent 的檔案內文就是它的系統提示，做成指標會讓它第一件事變成「去讀另一個檔」，多一步而且會失敗。
   其他工具把那個檔的內文貼進派工 prompt 即可。
8. **長任務走背景 subagent**：大範圍調查、demo 素材、已開票的長實作（限隔離 worktree）
   派背景 subagent 執行，主對話不中斷。任務描述必須自包含（subagent 中途不能提問）；
   進行中每回合開頭回報一行狀態，完成/失敗自動彙報；「無票不開發」同樣約束 subagent，
   實作結果由主對話驗證（run-checks）與驗收後才合回，票況與 SPEC 由主對話推進。
   背景任務同時 ≤3 個；subagent 的回報是主張不是證據，結論要自己重新驗過。
   派工門檻、模型調度、驗證判準見 `docs/harness/dispatch.md`。
9. **框架版號（semver）**：每次框架變更**必須** bump 檔頭「框架版本」並於 §3 補一列（含版號欄）。
   - **MAJOR**：不相容變更——移除/改寫入口、推翻既有規則、改變資料夾契約。
   - **MINOR**：新增能力——新入口、新機制/腳本、新規則（不破壞既有）。
   - **PATCH**：修 bug、文字、微調（不改行為契約）。
   一次涵蓋多項變更時，取最高等級 bump 一次；各項在 §3 分列、共用該版號。
   **取號用 `make next-framework-version`**（先問遠端所有分支再給下一號；預設 MINOR，`level=patch`／`level=major`）
   ——不讀本機檔頭自己加一，別條 session 可能已經佔走那個號、只是還沒合進來。
   （**專案初始化（setup 填佔位符）不 bump**：屬專案設定，非框架變更，但在 §3 留一列。）
10. **分支與出貨流程**（pm/dev 共用，細節見 AGENTS.md「分支與出貨流程」、權威分支定義見 CONTRIBUTING.md
    「分支即環境」）：開發一律在自己的工作區——`make worktree n=<票號>` 從最新 `origin/stage` 開
    `feature/<票號>` 到 `.claude/worktrees/<票號>/`；判斷可實機測試時**先問使用者**，
    同意後**在主目錄** merge 回 `stage`（同一次把變更寫進 `docs/SPEC.md`），在實機環境驗收，驗收後收掉工作區，並提醒使用者開新 session 做下一件事（AGENTS.md 第 8 步，只提醒不擋）。
    分支模型：`stage` 整合分支、`prod` production。進 stage/prod 與部署都是對外動作，先確認。
    **kuencut 沒有 `prod`**（v6.0.0）：`stage` 就是正式版，併進 `stage` 就是上線（AGENTS.md 分支模型）。
11. **模板初始化（setup）**：`.template-uninitialized` 存在時，SessionStart hook 導向 setup 精靈；
    setup 只填佔位符與 `framework-config.sh`，不改框架規則；收尾刪除標記、在 §3 留痕（不 bump）。
12. **一 session 一工作區**：同一台機器同時開幾條 session 是常態，而同一棵工作樹被兩條 session 寫，
    會互相掃掉未提交的工作。所以**開發一律在自己的工作區，主目錄固定停在 `stage`、只做合流**
    （merge／push／盯部署），不在主目錄開發或 `checkout -b`；工作區裡也不要 checkout `stage`（會把它佔住）。
    開場簡報的「平行現場」列出每個工作區的狀態，並直接寫出使用者可以說的話。
    收工 `make worktree-clean n=<票號>`（整批收已合流的：`n=--merged` 先預覽，確定再照它印的指令加 `--yes`）；
    刪之前腳本會先把那個工作區 `cache/` 裡不進版控的東西搶救回主目錄。
    宣告收尾時要列出查了哪幾項、各是誰的——不是自己起的不要關，先問。
13. **git 波及範圍**（平行多 session 的鐵則，全文見 AGENTS.md 同名一節）：(1) 提交指名到檔案，
    不用 `git add -A`／`.`／資料夾、不用 `git commit -a`；(2) 跨工作樹用絕對路徑；
    (3) `reset`／`revert`／`rebase` 指名 commit 雜湊，不用 `HEAD^`／`HEAD~n`；
    (4) 解衝突時自己沒改過的檔案一律取對方的；(5) 取號（票號、框架版號）先問遠端。
    1 與 3 由 PreToolUse hook（`scripts/git-scope-gate-hook.sh`）機制化強制，
    確有必要時 `touch cache/git-scope-override` 放行一次、事後刪；2、4 擋不住，只能靠規則本身。
14. **SPEC 的寫點在合流 `stage`**：`docs/SPEC.md` 只記使用者現在真的看得到的行為，
    在合流 `stage` 的那一次依票的開發備註寫進去；開票階段與 feature 分支都不動它，規劃只住在票裡。
    理由：它是多條 session 最大的衝突熱點，合流時才寫，天然只有一個寫入者。動工前先讀 SPEC 對焦既有行為，這一點不變。
15. **使用者看得到的東西有三道關**：
    - 寫入畫面檔（`framework-config.sh` 的 `UI_PATH_GLOBS`）前先啟動 `ui-design` skill，
      由 PreToolUse hook（`scripts/ui-design-gate-hook.sh`）擋；確非設計工作時 `touch cache/ui-design-override` 放行、事後刪。
    - 示意圖（`cache/demos/`）上的說明文字另有一道閘門（`scripts/mockup-text-gate-hook.sh`）：
      先逐句分類「這句話在做什麼工作」再寫。
    - 檢查綠燈後、回報使用者前照 `user-walkthrough` 走查：開工就宣告走哪一級，回報標憑據型態
      （真人眼看／腳本／HTML 檢查）；沒走成的固定寫三行——沒走的是／為什麼／誰該補走。判準以該 skill 為準。
16. **票的結構與合流前檢查**：票除了必問的五件事，還有幾個固定段落各管一種會漏的東西——
    〈逼問紀錄〉（grill 的結論）、「欄位權限：」一行（AGENTS.md〈沒權限的欄位，哪裡都不出現〉）、
    〈條件確認〉（篩選與可見性的條件，逐條有人確認過才算數）、〈數字口徑〉、
    〈這次可能會弄壞什麼〉的 W 編號（每一條在走查紀錄裡都要被點名）。格式見 `tickets/README.md`。
    推 `stage` 前跑 `make confirm-lint`（條件確認了沒）與 `make walkthrough-lint`（走查紀錄交代齊了沒），
    上 `prod` 前跑 `make confirm-lint-prod t="<票號…>"`（讀 `origin/stage` 上的票；kuencut 沒有 `prod`，用不到）；
    啟用 `make hooks` 後，推 `stage` 由 pre-push 自動跑前兩項（推 `prod` 只自動擋衝突標記與 bash 3.2 寫法）。
17. **審查用自訂 subagent**（`.claude/agents/`，清單與派工時機見 CLAUDE.md）：票寫好未動工派 `spec-adversary`；
    畫面與文案定案前派 `fresh-eye-ux-auditor`；測試計畫寫好後 `breaker` 與 `qa-architect` 一起派；
    框架這邊見第 6 點。它們都只讀不改、產出是清單——逐條複驗成立才改。
    迭代方式是用完就在同一個對話請 agent 回顧並改那個檔，檔頭版本註解留下改了什麼、為什麼；不另建 eval。
    skill 與 subagent 檔跟 AGENTS.md 牴觸時停下來回報，不自己選一邊。
18. **檢查輸出不接管線**：`framework-config.sh` 的 `NO_PIPE_COMMANDS` 列的檢查指令後面接 `| tail`／`| head`／`| grep`
    時，結束碼會變成後面那個指令的、失敗被吞掉，由 PreToolUse hook（`scripts/check-pipe-gate-hook.sh`）擋；
    要看尾段就先導到檔案再讀。`OK (skipped=N)` 不等於全過，回報要講跳過幾條、為什麼。
    合流後的檢查由做合流的那條 session 跑。新加的檢查要植入一個錯誤證明它真的會紅——只會綠的檢查比沒有更糟。
19. **git hooks 是選用的**（`.githooks/`，每個 clone 跑一次 `make hooks` 才生效）：
    commit 前擋沒解乾淨的合併衝突標記；推 `stage`／`prod` 前跑通用關卡（第 16 點的兩支檢查等）；
    開發分支每次 commit 後自動推到遠端——別條 session、別的協作者取票號與版號時才看得到正在做的東西
    （永遠不推 `stage`／`prod`／`main`／`master`；沒有 remote 就不做）。
    不啟用時這三件事都沒有：推之前自己跑 `make check`，推 `stage` 前另外跑 `make confirm-lint` 與 `make walkthrough-lint`
    （`make check` 不查推送範圍內的條件確認與走查紀錄）；走網頁 PR 合併時 pre-push 也不會跑，同樣要先手動跑。

20. **看畫面用背景瀏覽器，不佔用使用者的螢幕**（v6.1.0）：走查、截圖、量版面、看示意圖一律用 `scripts/headless_app.py`
    （Playwright＋電腦上已有的 Chrome，headless，不開視窗；截圖存檔由 agent 自己讀），資料預設用 `scripts/demo_project.py` 現做的暫存示範專案。
    會出現在使用者畫面上的工具（Claude app 內建瀏覽器窗格、claude-in-chrome、computer-use）由 PreToolUse hook
    （`scripts/visible-browser-gate-hook.sh`）擋；背景瀏覽器做不到的（桌面程式、kuencut 視窗的選檔／拖放）先問使用者，
    他明講同意才建只對這個 session 有效的 `cache/visible-browser-override`（內容是 session id）、用完刪。
    背景瀏覽器的走查仍算「走查（真人眼看）」，但 pywebview 視窗才有的部分要列成沒有被人眼看過。

## 3. 決策紀錄（changelog）

> 新版在上。每列：版號 / 日期 / 改了什麼 / 為什麼。版號規則見 §2.9。

| 版號 | 日期 | 決策（改了什麼） | 原因（為什麼） |
|------|------|------|------|
| v6.1.0 | 2026-12-04 | **看畫面用背景瀏覽器，不佔用使用者的螢幕**。(1) 閘門 `scripts/visible-browser-gate-hook.sh`（PreToolUse，matcher `mcp__.*Claude_Browser__.*\|mcp__.*claude-in-chrome__.*\|mcp__.*computer-use__.*`）：這三組工具一律擋（含只讀頁面、截圖——窗格一叫出來就佔畫面），訊息指向背景工具並附安裝指令；逃生門 `cache/visible-browser-override`（主目錄或 session 所在工作區）**內容要是當下的 session id 才算**（擋下訊息會印出來），忘了刪也只影響那一個 session；開場簡報看到這個檔會提醒。只有使用者明講同意這次接管畫面（看得到的瀏覽器，或背景瀏覽器做不到的 DaVinci Resolve、kuencut 視窗）才建。測試另驗 settings 裡的 matcher 是正則寫法（只含英數、`_`、`-`、`|` 會變成完全相同比對、什麼都攔不到，wiring lint 看不出來）。測試 `scripts/visible-browser-gate-test.sh` 掛進 `make check`、掛法登記進 `hooks-wiring-lint.sh`。(2) 工具 `scripts/headless_app.py`：起 kuencut 本機服務＋背景 Chrome（先試 Chrome、再 Edge、最後 Playwright 自帶的），`open_app()` 給走查腳本用、命令列可直接截圖，預設 1440×900；產品裡用預設程式打開資料夾／檔案的地方（`server.App` 的 opener、`versions_api.OPEN`、`verify_export_api.OPEN`）換成只記錄，不在使用者桌面跳出檔案總管；主控台訊息收進 `app.console`；`scripts/demo_project.py` 在暫存資料夾現做示範專案（共用 `tests/test_pipeline.py` 的假素材與假逐字稿、真剪一版），走查不碰真專案。(3) 規則文字：user-walkthrough 新增〈看畫面用背景瀏覽器〉，憑據型態表、規則 2、回報格式的「沒有被人眼看過」改成背景瀏覽器也必填（寫法 `走查（真人眼看）背景瀏覽器 W1 …`，「背景瀏覽器」放括號外，走查紀錄檢查才認得），量版面的 JS 改用 `app.page.evaluate`；ui-design 看示意圖同樣截圖（`open_app()` 後 `goto file://`）；framework SKILL〈怎麼派對抗審查〉與 adversarial-reviewer description 的「要瀏覽器改派 general-purpose」改指 `headless_app.py`；`docs/harness/templates/implement.md`「內建瀏覽器一次只讓一位用、其他人用 HTTP client」改成各起一份背景瀏覽器；CLAUDE.md 鐵則＋hooks 段＋常用指令、README 閘門表＋常用指令＋「打開 kuencut」第 3 點、本檔 §1 與 §2 第 20 點、sensors-backlog；開場簡報看到逃生門檔會提醒。**刻意不選**：只寫規則不加 hook（長對話裡會忘，這次就是）；`permissions.deny`（也是強制的，但沒有逃生門，桌面程式的驗證會走不成）；hook 回 `ask` 讓使用者每次按允許（computer-use 一次驗證要按幾十次，而且 bypass 模式會跳過提示）；Edge 命令列 `--headless --screenshot`（只能截靜態圖、不能點）；只存記憶檔（只有這台機器的這個帳號看得到，也不保證遵守）。**誠實聲明**：・背景瀏覽器裡沒有 pywebview 才有的選檔／選資料夾／拖放，走查紀錄要列成沒被人眼看過（user-walkthrough 新節寫明）。・閘門同樣靠 `python3` 讀輸入，`python3` 是商店轉接樁的機器上會一律放行（v6.0.1 已記的前提）。・閘門只認 MCP 工具名：用 Bash 跑 `python -m kuencut`（開 pywebview 視窗）或 `--browser`（開預設瀏覽器）一樣會佔畫面，沒有被機制擋，只靠規則文字與 README。・背景瀏覽器裡沒有 `window.pywebview`，選檔／選資料夾按鈕與匯入對話框的版面跟視窗裡不同；還沒做「放一個假的 pywebview api」讓兩邊一樣。・看靜態示意圖也要先做一份示範專案（約 16 秒），還沒做「只開瀏覽器」的選項。・整組擋 `Claude_Browser` 也擋掉 `preview_start` 這類預覽窗格；kuencut 由使用者自己雙擊 `kuencut.bat` 開不受影響，換成網頁型專案要給案主看預覽時要另議。提案前派對抗審查一次（必改 4 條：computer-use 不能一律擋死、pywebview 專屬部分看不到、逃生門要綁 session、背景工具不能開資料夾，都已改）；落地後對照提案再審一次（必改 0）；skill 校對一次（5 條會讓人做錯事或不一致的都已改，代登入那條 kuencut 碰不到、沒改）。突變測試：閘門改成不擋、漏掉 computer-use、放寬到任何名字、逃生門不比對 session，四種都讓測試紅。MINOR：新增能力與一道閘門 | 2026-12-04 LK-08 走查時 agent 一直用 Claude app 內建的瀏覽器窗格點畫面，窗格出現在使用者的視窗裡；使用者：「不要一直接管我的畫面」，並要求把背景瀏覽器的做法寫進 harness |
| v6.0.2 | 2026-12-03 | **併進 `stage` 的合併不再被 rebase 攤平；`make walkthrough-lint`／`make confirm-lint` 在 Windows 上能跑**（模板內補的）。(1) **合併被攤平、SPEC 消失**：AGENTS.md 第 6 步與 git 同步閘門都叫人推之前跑 `git pull --rebase`；在主目錄 `merge --no-ff` feature、SPEC 改在合併 commit 裡，遠端又往前走時照做，rebase 把合併攤平成一串 feature commit，只在合併 commit 裡的 SPEC 改動不報錯地消失（併 LK-01 實際發生，靠 stage 上 `d7698a0` 補回）。改成：合流前先 `git pull --ff-only origin stage` 讓主目錄的 stage 跟上，合流後遠端又走了一律 `git pull --no-rebase origin stage`（多一個合併 commit、什麼都不掉）；`scripts/git-sync-gate-hook.sh` 擋下時看還沒推的 commit 裡有沒有合併（`rev-list --merges <上游>..HEAD`），有就改給 `--no-rebase` 並講為什麼，沒有照舊給 `--rebase`；`agent-status.sh` 落後提示同一套判斷；CLAUDE.md hooks 段、CONTRIBUTING.md、README.md、sensors-backlog 同步。`git-sync-gate-test.sh` 補 6 條：沙盒裡重演「合併帶 SPEC、遠端前進」→ 擋、訊息給 `--no-rebase` 不給 `--rebase`、照訊息做完 SPEC 與合併 commit 都還在、再推放行；拿舊版 hook 跑這支測試，新加的會紅。(2) **兩項合流前檢查在 Windows 上一行都沒跑**：Makefile 的 recipe 是雙引號裡包 `$(…"…")` 的巢狀引號，Windows 的 make（ezwinports）交給 sh 時把引號弄壞，報 `unexpected EOF while looking for matching '"'`；本體搬到 `scripts/premerge-lint.sh`（`walkthrough`／`confirm` 兩種，有遠端／沒遠端兩條路照舊），Makefile 只剩一行 `bash scripts/premerge-lint.sh …`。回報裡的 cp950 `UnicodeDecodeError`：`walkthrough_record_lint.py` 讀 git 輸出在 v6.0.1 已指定 UTF-8，拿掉 `PYTHONUTF8` 用 `python` 直跑 `--ref HEAD`、`--ref origin/feature/LK-01`、範圍模式都通過，本版沒有再改（當時跑到的應是 v6.0.1 之前的版本）。**刻意不選**：`git pull --rebase=merges`——它重做合併，合併 commit 裡手動加的改動（SPEC、解衝突結果）一樣留不住；「SPEC 改在另一個普通 commit」——要改第 6 步「合流的同一次寫 SPEC」的語意，而且只防得了 SPEC、防不了解衝突的結果。**還沒處理的（誠實聲明）**：・feature 分支上把 stage 併進來（還沒推）再被叫 rebase，同樣會被攤平——閘門現在也給 `--no-rebase`，但那種合併通常沒有手動改動，攤平無害。・`make confirm-lint-prod` 這類 recipe 裡直接 echo 中文，在 Windows 主控台印成亂碼（不影響結束碼；kuencut 沒有 prod 用不到）。**Windows 實測**（Git Bash、Python 3.14、cp950 主控台）：`make walkthrough-lint`、`make confirm-lint`、`ref="origin/feature/LK-01 HEAD"` 都綠；沒遠端的路（沙盒 clone 拿掉 origin）通過、給不存在的 ref 回 2；`make check` 綠。PATCH：修 bug | 併 LK-01 進 stage 時 SPEC 不見了、事後才發現；合流前兩項檢查在這台 Windows 機器上一直跑不起來，等於沒有 |
| v6.0.1 | 2026-12-03 | **閘門與框架測試在 Windows 11（Git Bash）上能用**（模板內補的；原本只在 macOS bash 3.2 驗證過）。**真的漏洞（閘門本體）**：(1) 無票／畫面／示意圖文字三道寫檔閘門在 Windows 上**全部安靜放行**——Claude Code 給的路徑是 `C:\…`（反斜線），腳本算出的主目錄是 `/c/…`，寫法對不上就當成 repo 外的檔案；工作區路徑也因為反斜線認不出 `.claude/worktrees/`。改成有 `cygpath`（只有 Git Bash／MSYS／Cygwin 有）就把兩邊都換成 `C:/…` 再比，`worktree-gates-test.sh` 補 5 條反斜線路徑案例（只在有 `cygpath` 的機器跑）。(2) git 同步閘門的 `git -C <絕對路徑> push`／`cd <絕對路徑> && git push` 量錯那一棵——Windows 上的 Python 3.13+ 不把 `/c/…`、`/tmp/…` 當絕對路徑，接到執行目錄後面變成不存在的路徑、退回執行目錄（主目錄落後會誤擋工作區的推送，工作區落後卻放行）；改成照 bash 的認法判斷絕對路徑、`cygpath -u` 換回 bash 的寫法，Python 輸出再 `tr -d '\r'`。(3) `walkthrough_record_lint.py`、`branch_tickets.py` 讀 git 輸出沒指定編碼，Windows 預設碼頁（cp950）讀到中文多半丟 UnicodeDecodeError、少數變成亂碼——改成指定 UTF-8、輸出也用 UTF-8（這台機器的 `python3` 包裝有設 `PYTHONUTF8=1` 所以平常沒事，測試用 `python3 -I` 把它關掉才現形；影響的是有真的 `python3`、又沒設 `PYTHONUTF8` 的 Windows 機器）。(3b) `setup-hooks.sh`（`make hooks`）把 `C:/…` 寫法的既有 `core.hooksPath` 當成相對路徑、判成「資料夾不存在」，**照錯的理由蓋掉**使用者自己的 hooks 設定（正是它要防的事）；絕對路徑改成也認 `C:/…`、`C:\…`，比對同一個資料夾前先用 `cygpath -m` 統一寫法。**只是測試／lint 的問題**：(4) `hooks-wiring-lint.sh` 每一筆都誤報「沒用 `$CLAUDE_PROJECT_DIR` 開頭」——Windows 的 Python 每行印 `\r\n`，`read` 讀到的是 `abs\r`；寫檔前 `tr -d '\r'`。(5) `hooks-wiring-lint-test.sh`：Windows 沒有執行權限位元（`#!` 開頭就算可執行、`chmod -x` 不生效），那兩條改成拿不掉就印「略過」並講原因；沙盒 `git init` 在 Windows 設 `core.fileMode=false`，「版控裡記成可執行」的起點改用 `update-index --chmod=+x` 記上去。(6) `worktree-clean-rescue-test.sh`、`git-hooks-test.sh`：Git Bash 的 `ln -s` 預設是複製、`chmod 555` 擋不住寫入，做不出「符號連結」「目的地不可寫」「git 設定寫不進去」三種情境——先試做，做不出就印「略過」並講原因（同 (5)，macOS 上照測）。(7) `branch-tickets-test.sh`：`--brief` 的路徑走 stdin、不經 Git Bash 的參數轉換，Windows 上的 Python 開不了 `/tmp/…`；真的簡報餵的是 `git worktree list` 的 `C:/…`，沙盒也改用這種寫法。macOS／Linux 沒有 `cygpath`、Python 不印 `\r`，行為不變。**前提與還沒處理的（誠實聲明）**：・`python3` 要指到真的 Python——Windows 內建的 `python3` 是商店的轉接樁（跑什麼都回 49），閘門讀不到輸入就跟修之前一樣**全部安靜放行**，pre-push 的走查關卡則會印「跑不起來」。這台機器靠 `~/bin/python3` 包裝（轉給 `python`、設 `PYTHONUTF8=1`）才有用；換機器要先做同樣的事，setup 還沒提醒。・路徑大小寫跟磁碟上的不同（`C:\USERS\…`、`…\SERVER\…`）、8.3 短檔名、`\\?\C:\…`、UNC 路徑，三道寫檔閘門照樣放行（`cygpath` 不統一大小寫；修之前也放行，macOS 不分大小寫的磁碟有同樣的洞）——Claude Code 平常照抄執行目錄的寫法，實際少見。・測試裡「略過」的案例在 Windows 上沒驗到，最後一行會講略過幾條。**Windows 實測**（Windows 11、Git Bash、Python 3.14，每支輸出寫檔再讀，不接管線）：`make check` 綠（約 27 分鐘；ticket-tools 150、worktree-gates 48、git-sync 63、hooks-wiring 19＋略過 2、git-scope 59、check-pipe 119、walkthrough-record 41、stage-confirm 49、conflict-marker 47、worktree-clean 67＋略過 2、ticket-handoff 14、branch-tickets 48、next-framework-version 24、git-hooks 205＋略過 2、repo-lints 66）；沒有一支卡住，只是慢（最久 ticket-tools 約 4 分鐘）。修之前在沙盒實跑：三道寫檔閘門對 `C:\…`、`C:/…` 路徑全部 exit 0；修之後連 `c:\`、`/c/`、`/tmp/`、工作區、`..` 寫法都 exit 2。交付前派一次 fresh 對抗審查，必改 1 條（上面 `python3` 的前提）已補。macOS 沒有重跑（這台機器沒有）。PATCH：修 bug，不改規則 | 專案在 Windows 11 初始化時 `make check` 紅，查下去不只是測試寫法：三道寫檔閘門在 Windows 上一次都沒擋過、而且不報錯——正是 v5.0.0 說的「看起來綠但其實沒在檢查」 |
| — | 2026-12-03 | **專案設定：技術棧加上本機視窗介面**：AGENTS.md〈這是什麼〉補一句話用途；〈技術棧〉由「沒有畫面」改為 Python＋本機網頁介面（`src/kuencut/ui/`，只聽 127.0.0.1）＋pywebview 包成 Windows 視窗，LLM 走本機已登入訂閱的 Claude Code 命令列版，本機工具列 ffmpeg／faster-whisper／DaVinci Resolve 免費版（選用），Remotion 留到第二期；〈目錄分層〉標出畫面檔位置；`UI_PATH_GLOBS`＝`src/kuencut/ui/*`（改畫面前先套 ui-design 的閘門開始守備）。不 bump 版號 | 使用者在 pm 討論（cache/discussions/2026-12-03-kuencut-app.md）決定要做雙擊開啟的本機視窗程式（票 LK-01～LK-07），原設定「沒有畫面」不符；換技術棧依 AGENTS.md 規定先改設定再開工。同初始化那一列：屬專案設定、不改協作規則，所以不 bump |
| v6.0.0 | 2026-12-03 | **kuencut 拿掉 `prod`：併進 `stage` 就是上線**（只改本專案，不回推模板）：AGENTS.md 分支模型改為 `stage` 是唯一主分支＝正式版、不建 `prod`；第 6 步寫明併進 `stage` 就是上線，在主目錄用 `stage` 實跑走查＝實機測試與驗收；兩道確認閘與嚴禁清單拿掉「推 `prod`」；〈條件確認〉不用「等 prod 筆數再答」（`ALLOW_DEFER` 一律 false，之後沒有再問的時機）、筆數查本機資料；CONTRIBUTING 分支表與流程、dev〈4.〉、pm〈4b〉〈5.〉、README、§2.10／§2.16 同步。**刻意不動**：腳本與 hook 照舊認得 `prod`（`.githooks/pre-push`／`post-commit`、`git-hooks-test.sh`、`agent-status.sh`、`make confirm-lint-prod`）——沒有 `prod` 分支時它們不會被觸發，不會壞；狀態字「待 prod 資料」是 lint 比對的字面值，不改；CLAUDE.md 常用指令那行 `confirm-lint-prod` 留著。兩道確認閘照舊（開發前問、併 `stage` 前問）。MAJOR：推翻「stage→prod 兩段出貨」規則 | 使用者決定（經上層 session 轉達）：kuencut 是本機工具、沒有正式網站，stage 與 prod 是同一件事，兩段式只多一道沒有意義的手續。保留 `stage` 這個名字當唯一主分支，因為開工作區、合流前檢查、pre-push、`branch_tickets.py`、同步閘門都寫死 `stage`，改名代價大又沒好處 |
| v5.1.0 | 2026-12-03 | **一張票做完，提醒使用者開新 session**：AGENTS.md「分支與出貨流程」加第 8 步（票標完成或使用者決定先停、收尾盤點完 → 用白話說為什麼、怎麼做，附可直接貼的開場句；只提醒不擋，同一條線的票整條做完才提醒）；dev〈4.〉、pm〈5.〉第 7 點與〈4-2〉選項 2、CLAUDE.md〈三入口與鐵則〉、README、§2.10 指回第 8 步；SessionStart hook 在壓縮後接續（`source=compact`）多印一行提醒。開場句用「接著看 <票號>」不用「開發 <票號>」（後者會讓新 session 跳過「現在開發？」那一題）；PM_GUIDE 補一段說明。**不做的機制**：PostToolUse 偵測票改成「完成」——使用者常不標完成就先停，這時偵測不到；這是建議不是安全閘，漏提醒代價低，不值得多一支 hook＋測試＋接線檢查。team-leader 不改：只在開場跑，看不到收尾。MINOR：新增規則 | 使用者要求：每個功能做完要主動請他另開新 session。長對話會讓 agent 帶著前一件事的舊印象（過期的檔案狀態、已結束的決定）做下一件，容易出錯；新 session 會重跑簡報，看到最新現況（含別條 session 剛合流的東西）。壓縮是現成、不用量的「對話已經很長」訊號（用 hook 讀 transcript 量長度也做得到，但要多一支 hook 和門檻），所以先只在壓縮時加一行提醒 |
| — | 2026-12-03 | **專案初始化（setup）**：專案名 kuencut；技術棧 Python 本機腳本；`PRODUCT_DIRS`＝src、tests；`UI_PATH_GLOBS` 留空（沒有畫面）；`WORKTREE_COPY_GLOBS`＝.env；檢查＝ruff＋pytest（`make py-check` 掛進 `make check`，還沒有 src/ 時明說略過）；`NO_PIPE_COMMANDS` 加 ruff、pytest；不部署；`.gitignore` 補 pytest／ruff 快取與影音檔。待補：一句話用途、範圍邊界、專案核心原則。不 bump 版號 | 填佔位符屬專案設定，不是框架變更 |
| v5.0.0 | 2026-11-23 | **回港源專案（baojay）v4.13.0–v5.46.0 的通用框架改進**（去產品化後移植；逐條對照源專案 146 列決策紀錄，分可帶／概念可帶機制綁專案／不帶三類）：(1) **開場與入口**——入口不問、從第一句話判斷（v4.98.0）；恢復／壓縮後接續不算新 session（v4.78.0）；換工作樹要重跑簡報（v4.20.0）；部署任務不算入口（v4.90.0）。(2) **平行多 session**——一 session 一工作區、主目錄只做合流（v4.14.0／v4.19.0）：`make worktree`／`worktree-list`／`worktree-clean`（收之前先搶救 `cache/` 到 `cache/rescued/`，v5.21.0）、`make ticket-handoff`（v4.81.0／v5.25.0）、相依的票 `depends`＋`scripts/branch_tickets.py`（v5.16.0）、agent 記憶接回主目錄（v4.51.0）、開場簡報的平行現場與落後警示（v4.17.0／v4.20.0／v4.22.0）、ticket gate 認得工作區（v4.76.0）、git 波及範圍五條＋`git-scope-gate-hook.sh`（v4.29.0／v4.45.0／v4.78.0）、git 同步閘門量實際推的那一棵（v4.19.1）、取號先問遠端並掃其他工作區（v4.45.0／v4.55.0／v4.70.0／v4.94.1）、`make next-framework-version`（v4.45.0）。(3) **票的結構與票務 lint**——〈逼問紀錄〉（v4.76.0）、「欄位權限：」一行與必問第五件事「誰看得到、誰能改」（v5.37.0／v5.42.0）、〈條件確認〉（v5.5.0／v5.27.0／v5.41.0，附 `.agents/skills/pm/condition-checklist.html`）、〈數字口徑〉（v5.19.0）、〈這次可能會弄壞什麼〉W 編號（v4.74.0 起、v5.30.0 每個 W 都要點名）；新規則只套用 `TICKET_RULES_SINCE` 當天及之後建立的票。(4) **SPEC 改在合流整合分支那一次寫**（v4.27.0）。(5) **走查制度**——三級＋四題、動工前宣告讀取方與級別、走不了就跳過＋〈跳過之後怎麼做〉固定格式、三種紀錄寫法、憑據型態、三型環境、收尾盤點、「不能按」用計算後樣式量外觀、設計圖交圖前真點走過、卡登入先請人代登（v4.15.0–v5.35.0）。(6) **自訂 subagent**——`.claude/agents/` 六個通用審查 agent 單檔（v4.39.0；校對者 v4.48.0、fresh-eye 鐵律 7 v4.72.0、先聲明看得到的範圍 v4.54.0、對抗審查兩個時間點與派法 v5.17.0／v5.22.0）。(7) **ui-design 拆成核心＋`references/`**（v4.97.0）與示意圖規則、「做在真頁面還是先出圖」等通則；ux-writing 心法 8–13（v4.13.0 起）。(8) **run-checks**——檢查輸出不接管線＋`check-pipe-gate-hook.sh`（v4.90.0）、`skipped=N` 要回報（v4.85.0／v5.39.0）、三層測試與合流後由合流那條 session 跑（v5.20.0）、假綠比假紅嚴重（v4.32.0）。(9) `docs/harness/` 派工、審查型 agent 行數例外、案例與 `templates/implement.md`〈共通規則〉（v4.21.0–v5.25.0）。(10) grilling〈本 repo 補充（非原文）〉（v5.36.1）。(11) pm 文件類需求多問讀者、批次回饋仍須問在哪頁給誰、一次開發兩張以上（v4.78.0／v4.90.0／v5.25.0）。(12) **版控 git hooks（選用，`make hooks` 啟用）**——pre-commit 擋衝突標記、pre-push 推 `stage` 時跑衝突標記／走查交代／條件確認／bash 3.2 寫法四道關卡（推 `prod` 跑衝突標記與 bash 3.2），post-commit 自動推開發分支（`stage`／`prod`／`main`／`master` 不推）；`make dup-lint`（v4.8.0／v4.14.0／v4.86.0／v5.12.0／v5.30.0／v5.39.0／v5.41.0）。**推翻 v4.2.0 的兩項「不帶入」**：v4.6.0 的 ui-design 閘門本體改帶入（畫面層路徑改由 `UI_PATH_GLOBS` 設定，空的就不擋）；v4.8.0 的自動推送改帶入但**選用**（沒跑 `make hooks` 就沒有）。**模板內補的**（源專案沒有）：git 同步閘門認得 `git -C`／`cd <路徑>` 與它的測試、閘門接線檢查 `hooks-wiring-lint.sh`＋測試、管線閘門與波及範圍閘門的邊角、`new-worktree.sh --no-track` 與 `WORKTREE_COPY_GLOBS`（只複製檔案、不收絕對路徑與 ..）、`next-framework-version.sh` 不認得的參數回 2、記憶資料夾名英數以外全換成 -（實測底線也會被換）、三個生效日併成 `TICKET_RULES_SINCE`＋格式檢查、`make confirm-lint-prod`（上 prod 前讀 `origin/stage` 的票）、沒有遠端的專案 `make confirm-lint`／`make walkthrough-lint` 改跟本機 `stage` 比、`setup-hooks.sh` 不蓋掉既有的 `core.hooksPath`、bash 3.2／複製檔兩支 lint 的測試、git hooks 沙盒測試，以及突變測試找出來後補的 20 條案例（含源專案一條永遠紅不了的合併提交案例）。**不帶入**：deploy-safely 與所有綁技術棧的 skill、測試環境槽位與 `make env*`、唯讀資料庫通道、CI runner 工具、測試資料庫範本、模擬器焦點閘門、env／ERD／後端格式的 pre-push 關卡、migration lint、挑票上 prod 與上線紀錄制度、AI 小幫手審查 agent 與知識庫、報表匯出決定表、App 版號／熱更新、各外部服務整合，以及綁後台框架的 ui-design 段落（v5.6.0、v5.10.0 其餘、v5.24.0、v5.26.0、v5.28.0、v5.31.0、v5.32.0、v5.43.0）。`.claude/settings.json` 允許清單新增 `make confirm-lint`、`make walkthrough-lint`、`make dup-lint`、`make next-framework-version`、`make worktree-list`；`.gitignore` 的複製檔樣式維持註解（選用）。**模板內驗證**：`make check` 綠（ticket-tools 150、worktree-gates 43、git-sync 63、hooks-wiring 21、git-scope 59、check-pipe 119、walkthrough-record 41、stage-confirm 49、conflict-marker 47、worktree-clean 70、ticket-handoff 14、branch-tickets 48、next-framework-version 24、git-hooks 210、repo-lints 66），全部在 macOS 內建 bash 3.2、只有系統 PATH 下跑；突變測試（故意改壞被測程式看測試會不會紅）共 303 條，抓到 300 條，沒抓到的 3 條是改了行為不變（ticket-lint 遠端比對欄位數門檻、ticket-handoff 找來源時跳過目標）或走不到的防呆（new-ticket 檔案已存在）；開工作區、記憶接回、開場簡報、新分支第一次推不被同步閘門擋另在沙盒 repo 實跑 16 項，沒有遠端時兩項合流前檢查擋得到、補好會過另實跑 5 項；交付前派兩批 skill 校對與一次對抗審查，必改的都已修。MAJOR：入口規則、SPEC 寫點與開發流程（一 session 一工作區）改變 | 使用者要求把源專案演進出的框架更新蒸餾回模板；照 v4.1.0 起的移植方法論——逐條對照決策紀錄，只移植通用能力、產品內容一律不帶，來歷標「源專案」；這一段源專案最大的教訓是「同時開很多條 session」與「看起來綠但其實沒在檢查」，所以除了搬規則，每一道閘門與工具都補上會紅的測試，並用突變測試驗證測試本身 |
| v4.2.0 | 2026-08-14 | **回港源專案（baojay）v4.3.0–v4.12.1 的通用框架改進**（去產品化後移植）：(1) **四個通用 skill**——`ui-design`（v4.3.0 通用 UI/UX 檢查清單＋v4.10.0 輸入元件一致性四規則；來源專案的 PreToolUse 閘門因畫面層路徑依專案而異，模板不帶 hook、SKILL 內留機制化備忘）、`ux-writing`（v4.4.0 繁中 UX Writing：心法／標點／盤古之白／範例庫＋v4.5.0「套用即揭露」；術語表去產品化為「由專案自己累積」的空表＋示範列）、`grilling`（v4.7.0 vendored，MIT © Matt Pocock；pm 開票前必跑）、`user-walkthrough`（v4.12.0 真人操作走查；接進 dev 出貨流程「綠燈後、回報前必過」）；(2) **pm 開票前先 grill**（v4.7.0）——需求一進來先用 Skill 工具啟動 grilling 逼問一輪，共識再收斂到四件事；(3) **票號改作者前綴**（v4.11.0）——`git config ticket.prefix` 每 clone 一次、流水號只在自己前綴裡遞增（撞號是取號與推送間的競爭條件，fetch 再勤也看不到彼此；作者前綴讓取號不需要與任何人協調）；舊制 `TICKET_PREFIX`-XXXX 凍結、lint 兩制並收；`new-ticket.sh` 同步帶入 **fetch 全部遠端分支**（v4.8.0，只掃整合分支會看不到別人 feature 分支上的票）；agent-status／ticket-gate 的票 glob 改前綴無關；(4) **票務工具自動化測試**（v4.12.1）——`scripts/ticket-tools-test.sh` 九測項（未設前綴要擋／同前綴遞增／號碼空間獨立／id×檔名不一致／id 重複且錯誤路徑不炸／舊制相容…）掛進 `make ticket-lint`，「守規則的工具自己也要有測試」。**不帶入**：v4.9.0（Django migration lint 與 line-messaging，stack/產品綁定）、v4.6.0 的 hook 本體（畫面層路徑產品綁定，降級為 SKILL 內備忘）、v4.8.0 的 commit 自動推送 hook（部署拓樸綁定）。模板內驗證：ticket-lint OK、ticket-tools-test 9/9 過。MINOR：新增能力，不破壞既有 | 使用者要求把源專案演進出的框架更新與 skills 同步上模板 repo；照 v4.1.0 建立的移植方法論——逐條對照決策紀錄，只移植通用能力、產品內容一律不帶，來歷保留標「源專案」 |
| v4.1.0 | 2026-07-17 | **回港源專案（baojay）v3.2.0–v4.2.1 的通用框架改進**（去產品化後移植）：(1) **領票制**（源 v3.2.0）——票 frontmatter 加 `owner`、他人開發中票不碰、ticket-lint 對「開發中缺 owner」warn 不擋、agent-status 簡報顯示 owner、tickets/README 補「多 session 平行協作」；(2) **兩道確認閘**（源 v3.3.0）——開票後必問「現在開發嗎？」、綠燈後必問「上實機嗎？」，授權單次有效不跨票；入 pm/dev SKILL、AGENTS.md 嚴禁清單、§2 規則 5、sensors-backlog 機制化備忘；(3) **開票先 fetch 再取號**（源 v4.2.0+v4.2.1）——新增 `scripts/new-ticket.sh`（改讀 framework-config 的 `TICKET_PREFIX`，含 v4.2.1 的 `${VAR}` 大括號修正）＋ `make new-ticket`；(4) tickets/README 補「有 CI 就把 `make check` 掛進 CI」通用建議（源 v4.1.0 的 CI 強制在模板無 CI 可掛，降級為建議、由 setup/framework 入口落地）。**不帶入**源專案 v4.0.0「App-only/Web-admin 平台範圍」（產品決策）與所有 stack 綁定內容。連動同步：README「30 秒版」補領票制與兩道確認閘、`.claude/settings.json` 允許清單加 `make new-ticket`、§2.8→§2.9 引用更新。MINOR：新增機制與規則，不破壞既有 | 使用者要求把源專案演進出的新版框架同步回模板；逐條對照兩邊 FRAMEWORK.md 決策紀錄，只移植通用框架能力、產品內容一律不帶 |
| v4.0.0 | 2026-07-07 | **模板化（template 化）**：(1) 剝離源專案（baojay）的全部業務程式碼、票、stack 綁定文件與 git 歷史，框架改為 stack 無關；(2) 目錄壓平成單一 repo（原「工作區＋專案子目錄」兩層併一層，hooks 路徑改 `$CLAUDE_PROJECT_DIR/scripts/`）；(3) 專案差異外部化到 `scripts/framework-config.sh`（專案名/票號前綴/產品目錄/健康檢查 URL），四支框架腳本改讀設定不寫死；(4) 新增 **setup 入口**（初始化精靈）＋ `.template-uninitialized` 標記：未初始化時 SessionStart hook 改注入首次使用引導，setup 問 5 組問題代填 AGENTS.md 佔位符與設定，收尾刪標記；(5) AGENTS.md 改為含 `{{…}}` 佔位符的骨架，stack 綁定 skills（add-*/deploy-safely/troubleshoot）移除、run-checks 改為由 setup 填寫的佔位版。MAJOR：移除入口、改變資料夾契約 | 使用者要把源專案的協作框架做成可發布的 template：業務程式碼是客戶 IP 不能散布；stack 綁定會限縮適用面；新使用者需要被引導而不是自己讀文件——用既有原語（skill + SessionStart hook + 標記檔）實作首次使用引導，不發明新機制 |
| — | 2026-07-02 ~ 07-04 | **前史（v1.0.0–v3.1.0，源專案 baojay）**：三角色入口以 skill 實作、每 session 開場簡報（SessionStart hook 強制）、無票不開發（PreToolUse hook 機制化）＋ ticket-lint、PM 升級為非工程師開發代理（能力=dev、差在呈現）、分支即環境出貨流程、框架版號制度、背景 subagent、harness 制度檔（dispatch/templates/sensors/maintenance）、git 同步閘門。完整決策表見 `docs/harness/archive/FRAMEWORK-history.md` | 每條規則的「為什麼」都來自源專案的真實踩坑（假設角色致重構、push 成功但 CD 失敗、平行開發互相覆蓋等）；歷史保留供翻舊帳，本表只留摘要 |
