# 舊 Gateway 轉送一類任務給 Cairnwork（議會 F 條）

> **狀態（2026-10-21 James 決定）：停車。** 開關維持 `off`，Cairnwork 與 Gateway 兩端的程式都保留。理由：線上 Gateway 近 30 天沒有真實任務，議會 F 條要證明的切換與回退已在 2026-10-20 線上見證（route 見證、drain 後拒收、改回 off）。真實任務改走 Issue 直送（`ISSUE_INTAKE.md`）。重新開 route 的前置條件見 Issue #39（對當前版本重做兩端見證；只有出現真實呼叫端、或 #2721 解盲後想接 Gateway 任務時才做）。

這份是 Cairnwork 這一端的介面，以及舊 Gateway（Nexus-new）那一端需要配合的改動。Gateway 端的寫法以 Nexus-new `b488218`（2026-10-20 線上版本）為準；行號引用前要再核對。

## Cairnwork 這一端（已完成）

Gateway 保留自己的入口和認證，只呼叫一個指令 `cairnwork-route`。每個指令在 stdout 輸出一個 JSON 物件。

| 指令 | 用途 | 成功時輸出 |
|---|---|---|
| `check` < request.json | 影子模式：只檢查請求，不綁定、不寫檔、不執行 | `{"would_accept": bool}` |
| `submit` < request.json | 綁定並開始執行；同一個冪等鍵重送時，回傳同一筆任務，不會重跑 | `{"task_id", "status", "duplicate"}` |
| `status --task-id ID` 或 `--key 冪等鍵` | 查詢 | `{"task_id", "idempotency_key", "owner", "status", "attempt_id", "phase", "detail", "candidate_commit", "core_verified", "unswept"}`。`unswept` 平常是 null；任務是 FAILED 或 BOUND、且帶著接手標記時（見 `supersede`），是 `{"attempt_id", "last_refusal"}`；`attempt_id` 為空字串表示升級時標上的 LEGACY 標記 |
| `cancel --task-id ID` | 只能取消還沒開始的任務；已經在跑的會跑完 | `{"task_id", "status": "CANCELLED"}` |
| `supersede --task-id ID` | FAILED 任務要換新冪等鍵重試時，先放掉它的 card。若該次嘗試的程序沒有確認消失，任務會帶接手標記：`recover` 讀不到程序表、殺掉的程序在確認時限內沒有消失、有讀不到環境變數的同使用者程序、`<state>/runs` 或驗收帳號的執行目錄列不出來、（macOS）讀不到執行目錄的建立時間、該次嘗試跑在 worker 帳號而該帳號還有程序，或執行中的 worker 回報 `WORKER_SWEEP_UNCLEAN`（之後寫 worker 紀錄失敗也一樣）。標記和 FAILED 寫在同一筆 ledger 交易。`supersede` 用 `recover` 同一套掃描（含該次嘗試的 worker 帳號）重新檢查，殺掉後在約 1 秒內反覆確認，要連續兩次完整列出都乾淨才算消失（列出後、殺之前就結束的帶標記程序，可能留下這次沒列到的子程序，所以那一次不算乾淨）；只有整張程序表讀得到、沒有帶標記的程序、沒有藏起環境變數的同使用者程序、worker 帳號沒有任何程序（其他使用者的環境變數讀不到，所以只要有一個就不放行）時才放行，並在同一筆交易拿掉標記。否則拒絕：exit 2，`error` 是 `TAKEOVER_REFUSED`，`detail` 的格式是 `TAKEOVER_REFUSED: <task_id>: <原因代碼>: …`，原因代碼：`SWEEP_UNAVAILABLE`、`SURVIVORS_REMAIN`、`UNREADABLE_PROCESSES`、`WORKER_ACCOUNT_BUSY`、`UNSWEPT_ATTEMPT`、`LEGACY_ATTEMPT_UNKNOWN`。原因（不含 `TAKEOVER_REFUSED: <task_id>: ` 前綴）記在 `status` 的 `unswept.last_refusal`，card 維持被占用。藏起環境變數的同使用者程序，在 Linux 上如果核心顯示它比該次嘗試派工（journal 的 DISPATCHED）早超過 5 秒啟動，就不算：標記是啟動時放進環境變數的，比嘗試還早啟動的程序不可能帶著它。比較只用開機後的時間，不用牆上時鐘，所以調時鐘不影響：DISPATCHED 那一筆另記這次開機的 id（`/proc/sys/kernel/random/boot_id`）和開機後經過的秒數（`CLOCK_BOOTTIME`），程序的啟動時間是 `/proc/<pid>/stat` 第 22 欄（開機後的 clock tick，從最後一個 `)` 之後數，指令名裡有 `)` 也不會數錯）；開機 id 不同（重開機過）、讀不到開機 id 或啟動時間、在 5 秒內或之後啟動的照樣擋住。macOS 只有牆上時鐘的啟動時間，而且沒有測試或 CI 需要這個例外，所以 macOS 一律擋住；journal 沒有開機紀錄時（升級前的 DISPATCHED、沒有 journal）也照舊一律擋住。限制：Linux 5.6 起的 time namespace 可以讓派工的程序和之後做掃描的程序看到不同的開機時鐘偏移，所以兩者要跑在同一個 time namespace（一般主機與容器預設都是同一個）。原因後面會列出擋住接手的程序：`; kept by: <pid> <類別>, …`，類別只有 `marked`（帶標記）、`hidden`（藏起環境變數的同使用者程序）、`worker-account`（worker 帳號的程序）三種，超過 20 個只再寫剩下幾個；不會出現任何由程序提供的文字（指令名或參數可能含密碼）。Linux 的 `/proc` 以 `hidepid`（0／off 以外的任何值，含 4／ptraceable；`gid=` 豁免不採信）掛載時，任何程序都可能被藏起（同使用者、不可 dump 的程序也會），所以每一次掃描（不論有沒有 worker 帳號）都先殺掉看得到的帶標記程序，再一律回 `SWEEP_UNAVAILABLE`、`kept by: process table restricted (hidepid=…)`；讀不到 `/proc/self/mountinfo`、或裡面沒有 `/proc` 的掛載時也當成受限。這也讓 verifier 執行時的逃逸檢查在這種主機上一律失敗。要接手就得讓 `/proc` 不帶 hidepid，或讓 Cairnwork 在看得到所有程序的環境執行。沒有略過旗標，這是設計決定。操作者的做法：看 `unswept.last_refusal` 列出的 pid，等它們結束，或確認不是要保留的程序後用 `kill <pid>` 停掉（worker 帳號的程序要由該帳號或管理者停），再執行一次 `supersede`。worker 帳號只要還有任何一個程序（例如常駐的 ssh-agent），所有在該帳號跑過、帶標記的任務都放不掉；擁有者自己藏起環境變數的常駐程序也一樣，要先讓它們結束。worker 帳號：新版在 journal 的 `WORKER_STARTED` 寫 `run_as=<帳號>`（擁有者自己是 `run_as=`）；升級前的 `WORKER_STARTED` 沒寫帳號，一律當成不明，不當成擁有者：state 設定有 `agy_run_as_user` 時假設是那個帳號，沒有時 `recover` 照樣殺掉擁有者這邊帶標記的程序，但一律標記（帳號記成 `?`），`supersede` 回 `SWEEP_UNAVAILABLE`（`agy_run_as_user is not set`），直到操作者設定 `agy_run_as_user`、而且該帳號閒置才放行。升級時：ledger 沒有存失敗原因，分不出哪些當時讀不到程序表，而且舊版的執行程序可能還會把在途任務改成 FAILED 而不留標記，所以第一次以新版開啟 ledger 時，FAILED、BOUND、DISPATCHED 的任務全部標成 LEGACY；`supersede` 依 journal 找出該任務的每個嘗試逐一掃描（帳號照上面的規則）。程序身上的標記只有嘗試 id，沒有任務 id，所以 journal 沒有該任務任何嘗試時（journal 不見、被重建、或從備份還原）無從掃描，一律以 `LEGACY_ATTEMPT_UNKNOWN` 拒絕；這類任務沒有自動放行的路，要釋出 card 須由維護者人工確認該任務沒有程序後處理。例外：`recover` 持有獨占的 run lock 時，把仍是 BOUND、journal 沒有任何紀錄的任務改成 FAILED，並在同一筆交易拿掉它的 LEGACY 標記（ledger 在啟動任何程序之前就會先改成 DISPATCHED，所以仍是 BOUND 就表示什麼都沒啟動）。不是 FAILED／BOUND 的任務回 `NOT_SUPERSEDABLE`。`<state>/runs` 或驗收帳號的執行目錄列不出來、或設定了驗收帳號卻無法載入時，一律拒絕（看不到不等於沒有），修好後重試。放行後才移除該次嘗試的執行目錄；移不掉的不會收回放行，名稱列在 `leftovers`（全部移除時沒有這個欄位）並寫進 `<state>/cleanup-leftovers.jsonl`，要人工清理 | `{"task_id", "status": "SUPERSEDED"}`，有殘留時加 `"leftovers": [...]` |
| `in-flight` | 給部署器的靜止閘門用；任何非 0 的 exit code（例如 state 目錄不存在）都要當作「有在途任務」 | `{"accepting", "count", "task_ids", "foreign_task_ids"}`。`count` 和 `task_ids` 只算所屬系統是 `cairnwork` 的在途任務；其他系統持有的在途任務另外列在 `foreign_task_ids`，不計入 `count` |
| `accept`／`drain` | 打開／關閉接新任務（**預設是關閉**） | `{"accepting": bool}` |
| `recover` | 處理中斷的任務，不會重跑。notary 是舊 schema 時以 `NOTARY_SCHEMA_OLDER` 拒絕（exit 2），什麼都不寫；先執行 `cairnwork-verify --state DIR migrate-notary`，它要獨占 run lock，所以只在沒有任務執行時能跑。重開機後要執行一次；`in-flight` 長時間卡住時也可以執行。有執行程序還在跑時會拒絕，所以隨時執行都安全；有任務處理不了時 exit 1；任務已處理、但該次嘗試的執行目錄還在（`leftover_run_dirs` > 0。掃描未確認清空時留下的是已移除檔案的空目錄結構，`supersede` 放行時移除；`detail` 有 `FILES_NOT_REMOVED` 表示其中仍有檔案，可能含隱藏測試，要人工清理；`<state>/runs` 列不出來時什麼都不清，只列 `run-root-unsearchable`）或無法確認該次嘗試的程序已消失（`sweep_unavailable` 為 true，decision 的 `detail` 以 `supersede` 列出的掃描原因代碼開頭；讀不到程序表時是 `SWEEP_UNAVAILABLE:`、`killed_processes` 為 -1）時 exit 4：沒有 `error`，不算乾淨成功，要人工清理或檢查；狀態判定不變，Core 在當機前已 VERIFIED 的任務仍是 COMPLETED（verdict 綁定候選 commit）。只在 state 自己的執行目錄（`<state>/runs`）清理和找程序：journal 的 DISPATCHED 寫的是別的目錄時不採用，只列出那裡該次嘗試的目錄名（算進 `leftover_run_dirs`，要人工處理），`detail` 記 `JOURNAL_RUN_ROOT_NOT_USED`；嘗試 id 不是執行程序產生的格式（`a` 加 16 個十六進位字元）時不找任何目錄，`detail` 記 `ATTEMPT_ID_NOT_A_RUN_ID` | `{"decisions": [...], "leftover_run_dirs": N, "sweep_unavailable": bool}` |

所有指令都要加 `--state <目錄>`。`config.json` 可以設定 `mirror`（絕對路徑）。**Gateway 轉送一定要設定**，因為請求的 `repo` 是線上 Controller，Cairnwork 不能寫入它。
- mirror 是 Cairnwork 為這個目標 repo 準備的專用 clone，必須事先建好、有 `origin`，Issue 入口的 `--clone` 用的就是同一個。不存在時回 `BAD_CONFIG`。**一定要單分支**:用 `git clone --single-branch --branch main <url>` 建立,否則整包 clone 會把放延後(隱藏)測試的分支也抓進來、讓 worker 讀得到;runner 啟動時檢查 `remote.origin.fetch` 只含 main,否則以 `LINEAGE_MIRROR_NOT_SINGLE_BRANCH` 拒絕(#76)。
- 新任務在 intake 鎖內、確認接件之後才抓取：從請求的 `repo` 把 base 抓進 mirror（只讀取來源，不寫 FETCH_HEAD），並用 `refs/cairnwork-bases/<oid>` 釘住，不會被 gc 回收。之後的 commit 和 ref 都只寫在 mirror 裡。
- 請求的 `repo` 本身就是 mirror 時（Issue 入口的情況），不會再抓一次。重送已經綁定的任務也不會再抓。
- **來源血緣（`require_base_on_main`）**：state 的 `config.json` 可設 `"require_base_on_main"`（布林，預設 `true`）。新任務綁定前，Cairnwork 會 fetch 任務 repo 的 origin main，base commit 不在 origin/main 的歷史裡就拒絕 `BASE_NOT_ON_MAIN`；fetch 失敗則是另一個錯誤碼 `ORIGIN_FETCH_FAILED`（fail closed）。沒有 origin 的 repo 要在 config.json 設 `require_base_on_main` 為 `false`。重送已綁定的任務不重查。這是提交時防呆的檢查（擋誤送），不是防惡意呼叫者：路由路徑不跑 `verify_origin`。
- **不要在執行目錄裡跑 `recover`**：macOS 27 讀不到 Apple 內建程式（`/bin/sh`、`/bin/sleep`）的環境變數，所以 `recover` 改用工作目錄判斷：同使用者、環境讀不到、而且工作目錄在該次嘗試自己的執行目錄裡的程序會被殺掉（#301）。在那些目錄裡開著的 shell 也算在內。
- 綁定的 repo 是 mirror，所以在途任務還沒結束時，不要更改 `mirror` 設定，否則重送會被當成不同的請求（`KeyReusedWithDifferentRequest`）。目錄必須屬於執行者、而且權限是 0700，否則拒絕（`BAD_STATE`），所以裡面的檔案只有擁有者能存取。ledger 裡有任務或讀不到 ledger 時，`requests/` 必須是一般目錄（不見或被換成 symlink 也是 `BAD_STATE`，`submit`／`accept`／`drain` 都拒絕，不會重建空目錄；要從備份復原，不是 `mkdir`，#466）；請求檔在綁定前就寫好並 fsync。呼叫端的 umask 不影響結果（umask 077 也可以，已實測）：verifier 帳號需要的讀取權限由 Cairnwork 自己設定。第一次正式 `accept` 請用全新的 state 目錄（請求摘要從這一版起包含 repo 路徑，舊目錄裡的綁定會對不上）。目錄裡存放 ledger、公證、journal、請求、執行目錄和 `config.json`（`model`、`agy`、`verifier_account`、`verifier_python`，預設使用專屬 verifier 帳號；verifier 在帳號自己的 `/Users/Shared/cairnwork` 底下執行）。目標 repo 的測試需要它自己的依賴時，用 `scripts/setup_target_venv.sh <乾淨 clone> <名稱> [Python 版本]` 依目標的 `uv.lock` 建 `/Users/Shared/cairnwork/venvs/<名稱>`，再把 `verifier_python` 設成那個 venv 的 `bin/python`（絕對路徑）。一個 state 目錄只有一個 `verifier_python`，所以一個 state 目錄只服務一個目標 repo；要接第二個 repo，就另開一個 state 目錄。pytest 設定一律取自任務的 base commit，不看候選版本（`src/cairnwork/pytest_config.py`）。

**Exit code**：0 成功；2 拒絕（`{"error", "detail"}`，例如 `NOT_ACCEPTING`、`BAD_REQUEST`、`BAD_SCOPE`、`BAD_CONFIG`、`BAD_STATE`、`NOT_CANCELLABLE`、`NOT_SUPERSEDABLE`、`TAKEOVER_REFUSED`、`RUN_LOCK_BUSY`、`KeyReusedWithDifferentRequest`、`DuplicateLogicalTask`；state 的 notary 是舊 schema 時，`check`、`submit` 在綁定任何任務前、`recover`、`status`、`run` 開啟 notary 時都回 `NOTARY_SCHEMA_OLDER`，要先執行 `cairnwork-verify --state DIR migrate-notary`（先寫備份再遷移，#343）；schema 比這版新時回 `NOTARY_SCHEMA_MISMATCH`）；3 查不到這個任務（`UNKNOWN_TASK`）；4 `recover` 任務都處理了、但清不掉執行目錄或無法確認程序已消失（輸出有 `leftover_run_dirs`、`sweep_unavailable`，沒有 `error`）；1 其他錯誤。

- **只有 `NOT_ACCEPTING` 代表「沒有收下，原系統可以接手」**。其他任何回答之後，都不可以把這筆任務交給別的系統。
- 1、3 和 4 一律當作「不知道」，不是「失敗」。
- 判斷任務完成只看 `status == "COMPLETED"`。`core_verified` 只是補充資訊。
- `check` 只檢查請求格式，不檢查 repo 或 base commit 是否存在，所以 `would_accept: true` 之後的 `submit` 仍然可能失敗。

**請求格式**（封閉格式，多一個欄位或少一個欄位都會拒絕）：

```json
{
  "idempotency_key": "<Gateway 的 task_id>",
  "card_hash": "<task_card_hash>",
  "title": "...", "instructions": "...",
  "repo": "/絕對路徑", "base_commit": "<40 位 hex>",
  "allowed_files": ["src/x.py"],
  "verifiers": [["pytest", ["python3", "-m", "pytest", "-q", "tests/test_x.py"]]]
}
```

**保證**：

- 綁定（冪等鍵、請求摘要（含 repo 路徑）、所屬系統 `cairnwork`、task_id）是一筆原子的 SQLite 交易，而且在開始執行之前完成。
- 「是否接受新任務」的檢查和綁定在同一把 intake 鎖裡進行，`drain` 也要拿這把鎖。所以 `drain` 一回傳，之前已經通過檢查的交件都已經綁定完成，並且算進 `in-flight`；之後的交件一律拒絕。
- 取消是 compare-and-set：只有在任務仍是 BOUND 時才會成功。執行程序先開始的話，取消會被拒絕，任務照常跑完。
- 交件時持有 run lock，再把它交給背景執行程序，所以從綁定到執行結束，復原都不能插手。執行程序死掉時，kernel 會放掉鎖，之後由 `recover` 判定 FAILED，不會重跑。
- 只有 Core 對這個候選 commit 判定 VERIFIED，任務才算 COMPLETED。

**見證**：

- 自動測試：`tests/test_route.py`（透過子程序實際呼叫指令，搭配真的 Core）、`tests/test_intake.py`（鎖交接、取消、請求不符）。
- 真實執行（2026-10-20，兩次；真的 agy，verifier 以專屬帳號執行）：
  - 第 1 次從交件到 COMPLETED 花 35 秒，Core VERIFIED。drain 後重送，拿回的是同一個任務，在途任務數為 0。
  - 第 2 次在審查修正之後執行，呼叫端 umask 設為 077，花 29 秒，Core VERIFIED。drain 後用新的冪等鍵交件，回 `NOT_ACCEPTING`。
  - 見 `docs/drills/2026-10-20-route.json`。

## Gateway 這一端（已上線：Nexus-new #2804 分流 off／shadow／route，部署器 #2799）

1. **分流點**：在 `nexus_worker_candidate` 的 handler（`unified_mcp_gateway_parts/worker_candidate.py`，約第 211 行），輸入驗證和 owner_confirmation 之後、`build_contract`／`submit_task` 之前。
   - 只有在環境變數開關打開、而且任務屬於試點類型（小 bug 修正）時，才轉給 Cairnwork。
   - 冪等鍵用 Gateway 的 task_id。
   - 綁定成功後，寫一筆 `<state>/cairnwork_jobs/<task_id>.json`，記下 Cairnwork 的 task_id。照 assist 工作的前例做（`assist_jobs.py:83`）。
2. **查詢、等待、取消**：`nexus_task_status`／`wait`／`cancel` 先查 `cairnwork_jobs`，查得到就呼叫 `cairnwork-route`，查不到才交給 SelfHostedTaskService（同 assist 的做法，`unified_mcp_gateway.py:3313-3339`）。
3. **失敗時不換系統**：
   - `submit` 回 `NOT_ACCEPTING` 時，這筆任務還沒綁定，照舊走原系統。這是回退後的正常路徑，不算換系統重跑。
   - 一旦拿到 Cairnwork 的 task_id，之後任何錯誤都只回報，不得再交給 SelfHostedTaskService。
   - `submit` 逾時的話，要等那個程序真的結束（必要時 kill 並等它退出），再用同一個冪等鍵重送或查詢。不可以丟下不管就改走原系統：它可能已經綁定了。
4. **部署器的靜止閘門**：在 `tasks_in_flight` 的探測裡加上 `cairnwork-route in-flight`。`count > 0`、或指令出錯，都視為「有在途任務」（fail closed）。部署器的程式碼是受保護路徑，要另開一張 PR。
5. **環境變數**：Cairnwork 開關、`cairnwork-route` 的絕對路徑、state 目錄這三個，要加進部署器和 `mcp_gateway_durable.py` 的白名單。
6. **影子階段**：開關有第三個值「影子」，只呼叫 `check` 並記錄結果，不轉送任何任務（F 條：影子驗證不得產生外部副作用）。

## 切換與回退順序

（停車中：日後重開 route 時才照這個順序做；2026-10-20 已經線上演練過一次，見開頭說明與 #39。）

1. Gateway 端改動合併並部署，開關設為「影子」。觀察 `check` 的紀錄，確認試點類型判斷正確。
2. Cairnwork `accept`，Gateway 開關改為「轉送」。
3. **線上見證**：一筆真實的小 bug 任務經過 Gateway 進入 Cairnwork，結果是 COMPLETED 而且 Core VERIFIED，同時 Gateway 的 status 查得到。
4. **回退演練**：
   - Cairnwork `drain`：新任務回到原系統，在途任務在 Cairnwork 跑完，或由 `recover` 處理。
   - Gateway 開關關閉。
   - 確認三件事：drain 後 `submit` 回 `NOT_ACCEPTING`；已轉送的任務仍查得到；沒有任何任務在兩個系統都跑。
