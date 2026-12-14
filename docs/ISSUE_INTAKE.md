# Issue 直接送 Cairnwork（試點任務來源）

2026-10-20 James 決定：試點的真實任務直接從 GitHub Issue 進 Cairnwork，不必繞舊 Gateway（線上 Gateway 近 30 天只處理了 28 件任務，全是 agent 的探測任務）。

2026-10-21 James 決定：
- **小而明確的 bug（符合 eia-task 形狀、非 hard）預設走這條**，不再另外決定。每天跑一到兩輪 `run-once`；累積的真實使用數據也作為 A/B 的 A1 來源。
- **連續 10 張沒有 Cairnwork 環境失敗**之後，才把 `run-once` 掛成 launchd 無人值守。
- **每個新 repo 先跑 `scripts/env_smoke.py`**，把環境耦合一次列出來再送題。驗收指令只能挑在主機上**沒有 skip** 的測試（verifier 只要有任何 skipped 就判失敗）。
- 舊 Gateway 的 route 停車（見 `GATEWAY_ROUTE.md` 開頭）。

## 怎麼送

1. 在 Issue 內文放**一個** ```` ```eia-task ```` JSON 區塊，格式和 Nexus-new 的 EIA 相同（`docs/ops/eia_nightly.md`）。有三點不同：
   - `verification` 只接受 `python3 -m pytest [-q] [-p no:cacheprovider] tests/...`，不接受 `git diff --check` 那種 shell 寫法。
   - `hard` 的 Issue 不收。
   - **驗證用的測試檔不能列在 `allowed_files`**。Cairnwork 不讓 worker 改驗證會讀的檔案，以防它把測試改成永遠通過。
   - **`allowed_files` 不能需要新目錄（#149，fail closed）**：每個 allowed file 的上層目錄都必須已經在 base commit 裡、而且是真正的目錄（不能是檔案、symlink 或 submodule），否則送件時就拒絕 `TASK_PATH_PARENT_INVALID`（`route check` 也會預演這個拒絕）。要在新目錄裡加檔案，先在 base 上建立該目錄（例如先合併一個加 `__init__.py` 或 `.gitkeep` 的 commit，再以它當 base），或改列既有目錄底下的路徑。檔案本身可以還不存在（新檔），存在的話必須是一般檔案；驗證目標必須已在 base 上或列在 `allowed_files`（有 `test_commit` 的任務在送件時不比對驗證目標，因為測試 commit 要等 worker 結束才抓）。
   - **證明 bug 的測試用 `test_commit` 提供（測試延後套用）**：開 Issue 的人先推一個分支，上面只有一個 commit，父 commit 是 main 上的某個版本，內容只新增或修改 `tests/` 底下的一般檔案，不能有 `conftest.py`。把它的 40 位 hex 填進區塊的 `test_commit`。
     - **私有存放區（#119，worker 隔離的來源端）**：測試 commit 不必、也不該推到目標 repo 的公開 `cwt-*` 分支（有網路的 worker 可以自己去抓）。改成在作者的 clone 上建單一 commit 的 bundle：`git bundle create tests.bundle <branch> ^<base>`，再由跑 Cairnwork 的帳號執行 `cairnwork-verify --state <目錄> import-tests --repo-path <mirror> --bundle tests.bundle`。匯入時在 state 底下的暫存 repo 驗證並重建成正規 bundle（只有一個 head、單親、父 commit 必須已在 mirror 裡），存成 `<state>/deferred-tests/<sha>.bundle`（檔案 0600；state 本來就必須是 owner 的 0700，worker 帳號和其他人進不去）。已匯入、已在 mirror、或已被燒掉（`verify-used-tests`）的 commit 一律拒絕，不覆蓋。
     - 取用：接手時父 commit 從 bundle 讀（不經 GitHub）；worker 結束後 Cairnwork 才從 bundle 抓進自己的 clone。單次使用、「從未出現過」、父 commit 綁定和可信身分檢查都不變。
     - `config.json` 的 `test_source`：`"auto"`（預設，向下相容）有 bundle 就用，沒有才從 origin 抓（公開分支，worker 仍可能找得到）；**`"bundle"` 是嚴格模式**，沒匯入就拒絕（`TEST_COMMIT_NOT_IMPORTED`／`TASK_TEST_COMMIT_NOT_IMPORTED`），絕不退回 origin。第三輪 A/B 與 worker 帳號隔離上線（#121）時必須設 `"bundle"`。**只有 `"bundle"` 模式可以宣稱「worker 看不到隱藏測試」**；`auto` 只是相容／示範用（quickstart、demo），任何文件、報告與證明包都不得在 `auto` 下主張測試保密。證明包記錄 `test_source`（見 `docs/ATTESTATION.md`）。bundle 損壞或 state 目錄不安全（symlink、權限不是 0700）→ `TEST_COMMIT_UNREADABLE`／`TEST_STORE_UNSAFE`，不會產生成功狀態。
     - **worker 在修 bug 的期間，這台機器上沒有任何地方有這個測試**：
       - 接手時只透過 GitHub API 讀取它的父 commit，不下載測試。
       - 給 worker 的指示裡不含 `eia-task` 區塊，也不含 commit id。
       - worker 結束後，Cairnwork 才抓取測試；在 base 上跑的 log 用完就刪。
       - 任務開始前，如果這個測試 commit 已經在本機出現過（例如重試，或之前另一個任務用過同一個），就拒絕（`TEST_COMMIT_ALREADY_EXPOSED`）；如果無法確認是否存在，拒絕（`TEST_COMMIT_EXPOSURE_UNKNOWN`）。重試時要把測試推成一個新的 commit。被 `cairnwork-verify` 用過（`<state>/verify-used-tests/<sha>` 已存在）的也一樣拒絕。worker 結束、抓取測試之前，用 `O_EXCL` 建立同一個 `verify-used-tests/<sha>` 登記（和 verify 共用，`deferred_store.consume`），所以兩個**同時執行**、用同一個測試 commit 的任務只有一個拿得到，另一個拒絕 `TEST_COMMIT_ALREADY_EXPOSED`；worker 失敗、候選被拒絕這類在抓取之前就結束的嘗試不登記，重試可以沿用同一個測試 commit。直接用程式建立、沒有 `test_store`（沒有 state 目錄）的 TaskSpec 只有「從未出現過」檢查。
       - **限制**：worker 和 Cairnwork 用同一個系統帳號，而修正的驗證 log 是 Core 公證的證據，必須保留。所以重試時如果新的測試內容和上一次相同，worker 仍可能從上一次的 log 讀到。要徹底解決，必須讓 worker 改在獨立的帳號或環境裡執行（設 `agy_run_as_user`，見下方「預設隔離範圍」；沒設時這個限制就是現狀）。
     - **每個延後測試檔的改動都要有 verifier 跑到（#651）**：測試 commit 裡每個 `.py` 檔，要嘛整檔（`tests/test_x.py`）出現在某個 verifier 的目標裡，要嘛它新增或改動的每個測試函式（和延後測試判定牙齒時用的同一組，`new_tests`）都被目標點名（`tests/test_x.py::test_y`，或包住它的類別 `tests/test_x.py::TestK`；或它的某一個參數化案例 `tests/test_x.py::test_y[case]`，算點名 `test_y`，#714）。verifier 目標可以是參數化的 node id（最後一段可帶一組 `[...]`，內容只收可印字元——以 Python 的 str.isprintable() 加上空白為準，控制、格式（零寬、方向標記）、分隔、代理、私用與未指派碼點都拒，也不能有方括號）；參數含空白時，Issue 裡的驗收指令要把這個目標加引號（指令以 shlex 切開），例如 `python3 -m pytest -q 'tests/test_x.py::test_y[a b]'`。點名一個案例只跑那個案例，同一個被改測試的其他案例不會被要求執行（與 `docs/ATTESTATION.md` 第 10 項同義）。沒有測試函式的 `.py`（輔助模組、`__init__.py`、只改 fixture 或常數的檔案）只能整檔點名；非 Python 檔（資料檔）不能當 pytest 目標，不要求。檔案裡沒改的測試仍由 P2P 負責。少了任何一個就在 base 執行之前拒絕（`DEFERRED_TESTS_NOT_TARGETED`），worker 路徑與 `cairnwork-verify` 相同。收據把整個測試 commit 記成已驗證，所以每個檔的改動都必須真的跑過；收件方驗證收據時也檢查同一規則（`docs/ATTESTATION.md`）。注意兩條路徑在這個檢查之前都已登記用掉這個測試 commit（要讀到檔名必須先抓進來），被拒後要改好 verifier 並推新的測試 commit。
     - **目標指定成整個函式、而其中有參數化案例被 skip，這次執行會判失敗（#803）**：驗證的規則是 skip 一律不算通過（#44）。目標寫成 `tests/t.py::test_x`（整個函式）時，pytest 會跑它所有參數化案例；只要其中一個在這台主機被 skip，整個 verifier 執行就判失敗，即使其他案例都通過。要改成只點名不會 skip 的案例，用節點 id，例如 `tests/t.py::test_x[a]`（點名一個案例只跑那個案例，見上一條）。送題前先在目標主機確認每個被點名的節點都不是 skip。
     - **這條規則只看目標點名了哪些測試，看不到 pytest 實際收集了什麼（#660），所以再加下面幾道**：（1）讀檔時，類別從同一個檔裡較早定義的類別繼承的測試，pytest 會在子類別底下再收集一份，所以也算子類別的新測試，每一份都要被點名（或整檔）；新增或改動的測試若在 pytest 不收集的類別裡（類別有 `__init__` 或 `__new__`，自己的或繼承的），在 base 執行之前拒絕（`DEFERRED_TESTS_NOT_COLLECTED`），因為沒有 verifier 跑得到它。（2）base 執行後，每個新增或改動的測試都必須出現在某個 verifier 的 guard 紀錄裡（有被收集、跑過，結果不限），否則拒絕（`DEFERRED_TESTS_NOT_RUN`）；這一道排在 UNCOMPARABLE 之後、判牙齒之前。（3）驗證執行（跑候選版的那一次）後也一樣：每個新增或改動的測試都要出現在該次的 guard 紀錄裡；目標點名整個檔時，同檔別的測試通過不算數，缺一個就不送 Core、拒絕（`DEFERRED_TESTS_NOT_RUN_IN_VERIFICATION`，#697）。（4）同一個 verifier 在 base 執行裡跑過的每個測試（完整 node id，含參數化案例，不論在 base 通過或失敗、新的或舊的），在驗證執行裡也都要出現；少一個就不送 Core（`NAMED_TESTS_NOT_RUN`，#1034）。這擋的是受保護的 conftest 在收集時呼叫候選改得到的專案程式、讓 pytest 少收集一個測試。代價：參數化案例或 id 由被測程式產生、正確修正又改變了它們時，會被拒；id 含每次執行都會變的內容（執行目錄的絕對路徑、時間、亂數）時，base 與候選在不同的 checkout 執行，正確修正也會被拒（P2P 對既有檔早已如此）。請改用固定的案例與 id。#796 那種檔案開頭 import 失敗的檔，base 沒有逐案例紀錄，只照第（3）道以函式為單位檢查。收件方只有第（1）道（完整模式），收據裡沒有 guard 紀錄，第（2）（3）（4）道依簽署者說法。
     - **確認測試有效**（三態，#234，規則 `base-compare-v1`）：在「base + 測試」上跑 verifier，看 guard 紀錄（不是 JUnit 檔）。每個 verifier 都判，不提早結束：
       - 有延後測試的案例失敗，而且每個 verifier 都正常跑完（exit 0 或 1、有 guard 紀錄、沒有收集錯誤、log 沒有超過上限、沒有殘留行程、沒改動 checkout、沒有偽造的 bytecode）→ 有牙齒，繼續。
       - 每個 verifier 都正常跑完，但延後測試沒有失敗（原本就會過，或只有別的檔案失敗）→ 拒絕（`TESTS_DO_NOT_FAIL_ON_BASE`）。
       - 只要有一個 verifier 在 base 上沒辦法比較 → **UNCOMPARABLE**（沒有證據，不算通過也不算擋下），即使另一個 verifier 有牙齒：guard 記到收集錯誤 `BASE_COLLECTION_ERROR`（通常是 exit 2），exit 5 以外的其他非 0／1（沒有收集錯誤的 exit 2，例如被中斷；exit 3、4 等）`BASE_PYTEST_ERROR`；有測試在 teardown 出錯（fixture 在 `yield` 之後丟例外；共用 fixture 的錯誤會落在當次最後一個用它的測試上，#478），或 exit 1 但 guard 紀錄裡沒有任何失敗的測試，也是 `BASE_PYTEST_ERROR`；exit 5 `BASE_NO_TESTS`（原因文字寫出是哪個 verifier、哪個目標沒收集到測試；目標若是只放 fixture 與路徑設定、沒有測試的檔，例如 `conftest.py`，不要當作 `--verifier` 目標，#1784），逾時 `BASE_TIMEOUT`，沒有沙盒而沒執行 `BASE_NOT_EXECUTED`，base 執行後還有殘留行程（或分不出來）`BASE_SURVIVORS`，報告超過上限 `BASE_REPORT_OVER_CAP`，verifier 的 log 超過 4 MiB 上限 `BASE_LOG_OVER_CAP`（同樣的測試在候選上也會超過），沒有 guard 紀錄 `BASE_NO_REPORT`，base 的測試改動了 checkout（不論 exit 是 0 還是 1）`BASE_MUTATED`，base 執行在它可寫的地方留下了它不該提供的 bytecode（`FORGED_BYTECODE`，不論 exit 是 0 還是 1）`BASE_FORGED_BYTECODE`。P2P 的 base 探測不能用（`P2P_BASE_PROBE_UNUSABLE`）也是 UNCOMPARABLE，包括探測沒把收集到的測試都跑完（例如 base 自己的設定讓它提早停止，原因 `base-probe-incomplete`，#929）；base 在測試根目錄下有沒有任何 verifier 目標能點名的測試檔（例如路徑含點目錄、非 ASCII 字、空白），是 UNCOMPARABLE `P2P_BASE_UNTARGETABLE`（#930；放在 pytest 預設會略過的目錄（`.cache`、`*.egg` 等）也一樣，不再當成「pytest 本來就略過」而豁免，因為專案自己的 pytest 會不會略過，取決於 verifier 讀不到的輸入，#960、#997；不再靜默略過，有派工時在 worker 開工前就結束。沒有延後測試的 verify 呼叫例外（#956）：那裡的 base 檢查只用來解釋失敗的候選，所以不能點名的檔案不放進檢查，探測提早停止也不算環境故障，候選的 FAILED 或 VERIFIED 照常）；探測成功但沒有任何測試在 base 上通過，只記在 `p2p`（`targets: 0`），不是 UNCOMPARABLE。
       - UNCOMPARABLE 不送 Core、沒有 notary 紀錄、不簽收據。`cairnwork-verify` 回 `status: "UNCOMPARABLE"`；worker 路徑記 FAILED，reason 是 `UNCOMPARABLE: <碼>: <細節>`。**Issue 留言會說「不可比較／沒有證據」（#234）**：仍標成 `cairnwork:failed`，但留言多一句 `不可比較／沒有證據（<碼>）`，說明這次沒有產生證據、不是對候選修正的判定；只貼碼，不貼細節。碼由 owner 在同一筆 journal 的 FINISHED（FAILED）列寫下（`uncomparable` 欄），留言只從這裡讀，不讀 runner log 或當下的設定；只有一次 owner 執行（DISPATCHED 開頭、只有一列 FINISHED 且在最後）才算，事後只是追加的列不算。隔離的 worker（另一個 uid）打不開 0700 的 state；同 uid 的寫入者對這個檔、帳本和 notary 都不是邊界。沒有這筆紀錄就是原本的失敗留言：#234 之前的列、當掉後復原、之後又遇到 INFRA_ERROR，或同 uid 的 worker 跑過之後才發生的 base 失敗（worker 開工前的 `BASE_ENV_FAILED`、`VERIFIER_ACCOUNT_UNUSABLE` 不受隔離規則限制，照樣會標）。base 執行都在 worker 之後，所以只有 worker **真的隔離**時才標 UNCOMPARABLE；否則 worker 有機會故意弄壞 base 或驗證帳號，這時照舊是一般的 FAILED（reason 是 `<碼>: <細節> (worker not isolated: <原因>)`，沒有 `UNCOMPARABLE:` 前綴）。**隔離的定義（PR-C）**：設了 `agy_run_as_user`，而且這個帳號查得到（`pwd`），它的 uid 不是 root、不是 owner（`os.getuid()`），也不是驗證帳號的 uid。只設了名稱但帳號不存在、或就是 owner／驗證帳號、或設了驗證帳號卻查不到它的 uid，都算沒隔離，原因寫進 reason。
       - **帳號在 base 階段出錯**（跑「base + 測試」、P2P 探測，或沒有延後測試的 verify 在候選之前做的 base 環境檢查時，驗證帳號不能用、還有殘留行程、鎖等不到）：這時還沒有任何候選程式以驗證帳號執行過，所以算 UNCOMPARABLE `VERIFIER_ACCOUNT_UNUSABLE`（worker 路徑同樣只在隔離時加 `UNCOMPARABLE:` 前綴）。**沒有延後測試的 verify 只有在候選也沒通過時，才會回報 base 檢查的 `VERIFIER_ACCOUNT_UNUSABLE`**；若帳號仍然壞掉，候選自己的 verifier 執行時會在 `base_stage` 外拋出 `VerifierAccountError`，因此顯示為內部錯誤（結束碼 1），和 PR 269 之前一樣。**候選自己的 verifier 執行時帳號出錯，一律不算 UNCOMPARABLE**（候選的程式碼已經以該帳號跑過，可能是它弄壞的）：worker 路徑是 `INFRA_ERROR`，`cairnwork-verify` 是內部錯誤（結束碼 1）。
       - **帳號預檢（PR-C）**：worker 開工之前先檢查驗證帳號能不能跑它的 Python（`VerifierAccount.available()` 決定），不能就直接結束：FAILED，reason `UNCOMPARABLE: VERIFIER_ACCOUNT_UNUSABLE: <原因>`，journal 沒有 `WORKER_STARTED`，不花 worker 額度、測試也沒有被看過（worker 還沒動，所以不受隔離規則限制）。原因會指出是哪一層目錄擋住，例如 `/Users/<owner> 0750 <owner>:staff not traversable by cairnwork-verifier`（`src/cairnwork/account_check.py` 逐層看 uid／群組的權限位元；它不看 ACL，所以只是說明，判定仍以 `available()` 為準）。預檢不排隊：帳號的鎖正被別的執行拿著時只試一次，**這時什麼都不判**，照常往下走，由之後真正執行時的 `exclusive()` 和 `available()` 決定，和這個 PR 之前一樣。權限位元的檢查不看 ACL，所以只用來寫原因，從不單獨拒絕。帳號根目錄不存在（拿不到鎖檔）、或鎖的排隊目錄不安全（例如別人可寫），算不能用。
       - **base 環境預檢（#234，來源稽核第 3 項）**：有延後測試、P2P 沒關的任務，在帳號預檢之後、worker 開工之前，先在**沒改過的 base** 上用 P2P 探測同樣的方式（驗證帳號、沙盒、`p2p_time_budget_seconds`）跑一次改動附近的既有測試（`module-dir` 選法，不讀測試 commit）。逾時、報告超過上限、exit 不是 0 或 1、沒有 guard 紀錄、有測試在 teardown 出錯或 exit 1 卻沒有失敗的測試（#478）→ FAILED，reason `UNCOMPARABLE: BASE_ENV_FAILED: unchanged base: <原因>`，journal 沒有 `WORKER_STARTED`：算環境問題，不算 worker 的失敗，也不花 worker 額度。測試在 base 上失敗沒關係（那就是要修的 bug）；附近沒有既有測試就不探測。通過會在 `runs/base-env-ok/` 記一個普通檔案（依 repo、base、檔案、import 路徑、時間預算、驗證帳號、Python 路徑，以及直譯器指紋：真正執行檔的 mtime／大小、venv 的 `pyvenv.cfg` 內容（含版本）和 mtime、每個 `lib/python*/site-packages` 目錄的 mtime；Cairnwork 自己的直譯器再加 `sys.version` 和 `sys.prefix` 的真實路徑。全部只用 stat 和讀小檔，不執行驗證帳號的 Python），之後派到同一個 base、環境沒變就不再重跑；失敗不記，下次再探。直譯器指紋只要有任何一部分讀不到，就不讀也不寫通過記號，所以每次派工都會重新探測。沒有可用的沙盒時探測不會執行，reason 會寫成 `base-probe-failed (no-sandbox: ...)`。只有自己 uid 擁有的普通檔案才算記號，symlink（含懸空的）或目錄都不算。這個記號只能跳過預檢，不能讓任何東西通過：worker 之後的 base 執行和 P2P 探測照舊。`cairnwork-verify` 有延後測試時不跑這一步：它的 base 執行（延後測試、P2P 探測）本來就在任何候選程式之前，壞掉的 base 已經是 UNCOMPARABLE。**沒有延後測試時（#259）**，它只在候選上跑 verifier，沒有任何 base 執行，所以在檢查完候選的範圍之後、跑候選的 verifier 之前（還沒有任何候選程式執行），照同樣規則做這一步，但結果**只在候選也沒通過時才算數**：候選的 verifier 全部通過 → 照常交給 Core，VERIFIED 不會被改掉（例如 base 一 import 就壞、候選正好修好它）；候選沒通過、而且 base 檢查失敗 → 不問 Core、不留 notary 紀錄，回 `status: "UNCOMPARABLE"`、碼 `BASE_ENV_FAILED`（或帳號在這一步出錯時 `VERIFIER_ACCOUNT_UNUSABLE`），候選的 log 照樣留著；候選沒通過、base 檢查通過 → 一般的 FAILED。注意：base 附近的既有測試連收集都不行（例如 base 一 import 就壞），而候選沒修好時，分不出是環境壞還是程式壞，所以是 UNCOMPARABLE 而不是 FAILED。範圍不對的候選照舊先被 REFUSED，base 檢查根本不跑。通過記號和派工共用同一個 `runs/base-env-ok/`，key 是 verify 的來源 repo：有設 mirror 就是 mirror，沒有就是呼叫者給的 `--repo-path`；每次 verify 用的暫存 clone 不算。這條路徑之後沒有別的 base 執行，所以記號之後環境若以 key 看不出的方式壞掉（沙盒、系統函式庫、帳號的家目錄），又會顯示成候選失敗，和 #259 之前一樣；不會因此變成 VERIFIED。P2P 設成 `off` 時一樣不跑。
       - **寫延後測試的人注意**：修正才新增的函式或類別，要在**測試函式裡面** import（`def test_x():\n    from calc import new_thing`），不要放在檔案開頭。放在檔案開頭時，base 上這個檔案根本收集不到，多數情況結果是 UNCOMPARABLE，不是有牙齒；放進函式裡，base 上是執行時失敗（exit 1），才算有牙齒。**例外（#796）**：檔案開頭的 `from <base 上已存在的 repo 內模組> import <新名字>`，base 上報 `cannot import name` 時，這個檔案裡新增或改動的測試整批算有牙齒（和函式裡 import 失敗一樣；也就是說，這個檔案裡沒用到那個名字的新測試也一起算，與整個檔案收集失敗相同）。只限 base 上本來就匯入得到、檔案在 repo 內、不是測試檔也不在測試根目錄下的模組（測試套件自己的 helper 缺了，例如 `from . import helper`，是測試 commit 的缺口，仍是 UNCOMPARABLE）；全新的模組或套件、第三方套件缺失、語法錯誤、循環匯入、conftest 或別的檔案的收集錯誤，仍是 UNCOMPARABLE。候選修正沒補上那個名字時，候選的收集會失敗，不會 VERIFIED。同一例外也適用檔案開頭 `import pkg.newmod`／`from pkg.newmod import x`：`pkg` 是 base 上已存在的 repo 內一般套件（有 `__init__.py`）、`newmod` 是修正才新增的子模組（#796 S3）；子模組名字像測試 helper 或建置產物（`test*`、`*_test`、`*tests`、`conftest*`、`fixture*`、`mock*`、`_version*`、`version`、`*_pb2*`、`*_ext`、`*_cy`）、或放在 `tests`／`test` 目錄下時，仍是 UNCOMPARABLE；候選沒補上這個模組時，原因會寫 `collection could not import <模組>`。斷言要測的行為，或用 `pytest.raises` 包起來：base 上沒接住的 OSError（例如 PermissionError、FileNotFoundError）或 fixture 出錯都不算有牙齒，結果是 UNCOMPARABLE（`BASE_ENV_ERROR`／`BASE_SETUP_ERROR`，#775）；所以在 fixture 裡 import 修正才新增的名字也一樣不算。`scope="module"` 的 fixture 也一樣：它的 setup 在 base 上拋例外，就是 `BASE_SETUP_ERROR`（不算有牙齒）；setup 正常的 module 範圍 fixture 不影響結果（`tests/test_base_module_fixture_1781.py`）。
     - **驗證修正**：把測試疊到修正上，再跑 verifier、交給 Core 公證。PR 的內容就是這個 commit，修正和測試一起送出。
     - **base 的決定方式**：有 `test_commit` 時，base 是它的父 commit，而且必須在 origin/main 的歷史裡，不是當下的 main。
     - **限制**：測試分支放在公開 repo 上。worker 拿不到 commit id，也不會被告知分支名稱，但如果 worker 有網路，理論上能自己去找。要徹底杜絕，必須限制 worker 的網路，這要等 worker 改在獨立環境裡執行。分支名稱不要用一看就知道的名字。分支要保留到 Cairnwork 收尾（開出 PR 或判定失敗）之後才刪：worker 結束時 Cairnwork 才用 commit id 抓取測試，而 GitHub 只允許抓取還有分支指得到的 commit。
2. 由可信身分貼上 `cairnwork:queue` 標籤。可信身分是 `James3014` 或 `james3014-nexus-agent[bot]`。
   - repo 是公開的，所以會逐一檢查：Issue 作者、最後一次貼標籤的人、貼標籤之後所有的標題和內文修改，都必須是可信身分。
   - 編輯歷史不完整也一律拒絕。
3. 執行 `cairnwork-issues --state <Cairnwork state> --repo James3014/<repo> --clone <專用 clone> run-once`。
   - **事前檢查**：`uv run python scripts/preflight.py --state <state> [--clone <專用 clone>]` 印一個 JSON，每項一個碼（`OK` 表示通過）：`state`（`STATE_MISSING`，這時其他項都是 `SKIPPED`；`BAD_STATE`：不是自己擁有、或權限不是 0700，或 ledger 裡有任務（或讀不到 ledger）時沒有一般目錄 `requests/`，和 `prepare()` 同一個檢查，但不建任何目錄）、`config`（`BAD_CONFIG`，`config.json` 不是合法 JSON 也是 `BAD_CONFIG`；失敗時其他項是 `SKIPPED`）、`verifier_python`（`VERIFIER_PYTHON_MISSING`）、`account`（`VERIFIER_ACCOUNT_UNUSABLE`，附 `walk`：每一層目錄的權限、擁有者和帳號能不能進入；等了 `--lock-wait` 秒鎖還是被別人拿著時，`available()` 根本沒跑，回 `ACCOUNT_CHECK_INCONCLUSIVE`，不算通過，等久一點再跑一次）、`mirror`（`MIRROR_MISSING`）、`clone`（`CLONE_NOT_STATE_MIRROR`）、`worker_isolation`（設了 `agy_run_as_user` 卻不算隔離時 `WORKER_NOT_ISOLATED`）。全部 `OK` 時 `ok: true`、結束碼 0，否則結束碼 1。它不燒測試、不 fetch、不綁任務；帳號那一項和每次 verifier 執行一樣，會拿驗證帳號的鎖（最多 `--lock-wait` 秒，預設 60）並以該帳號跑一次探測。
   - **`--clone` 必須就是 state 設定的 `mirror`**（`config.json` 的 `mirror`，Gateway 路徑用的同一個 clone）。啟動時就檢查（#234 PR-C）：兩者不是同一個目錄（比 `(st_dev, st_ino)`，`os.path.samefile`）就以結束碼 3、`{"error": "CLONE_NOT_STATE_MIRROR"}` 拒絕，什麼都不抓。指向 mirror 的 symlink、或大小寫不同的路徑（macOS 預設不分大小寫）可以；同一個 origin 的另一個 clone、或從 mirror 複製出來但設定已經改過的 clone 都不行。state 沒設 `mirror` 時不檢查（這時任務本來就用 `--clone`）。worker 在 mirror 裡跑，延後測試疊上去的 commit（journal 的 `CANDIDATE`、Core 公證的那個 commit）只存在於 mirror（`refs/cairnwork/attempts/<id>-tested`）；指向另一個 clone 時找不到這個物件，開 PR 前的 `merge-base` 檢查就失敗，不會推出任何東西（#229）。
   - **專用 clone(mirror)一定要單分支**：用 `git clone --single-branch --branch main <url>` 建立。整包 clone 會把放延後(隱藏)測試的單 commit 分支也抓進 mirror,讓 worker 本機就讀得到。runner 啟動時會檢查 `remote.origin.fetch` 只含 main,否則以 `LINEAGE_MIRROR_NOT_SINGLE_BRANCH` 拒絕(#76)。
   - **`--gh` 與結束碼（#631，以 `issue_runner.py` 為準）**：
     - `--gh` 預設是 `~/.config/nexus-agent-bot/bin/nexus-agent-gh`（機器人身分的 gh 包裝，`DEFAULT_GH`）。啟動時 `require_bot_gh` 要求檔名就是 `nexus-agent-gh`，而且用它呼叫 `GET /installation/repositories` 必須列出 `--repo`；檔案不存在、不是機器人包裝、或查不到安裝權杖都是 `GH_IDENTITY_NOT_BOT`，結束碼 3。通過後 runner 把 `--gh` 的絕對路徑寫進 `config.json` 的 `gh`（`remember_gh`，在 `issues.lock` 之下），讓 `submit` 啟動的 runner 用同一個 gh；`gh` 沒設就等於預設值。
     - 結束碼：
       - `0`：這一輪做完，沒有任何 `error` 結果。每個 Issue 的 `skipped`（Cairnwork 自己的狀態問題，如 `NOT_ACCEPTING`、`BAD_CONFIG`、`BAD_STATE`，或信任在派工前變了 `TRUST_CHANGED_BEFORE_DISPATCH`）不算錯誤；任務還在 BOUND／DISPATCHED 時 `settle` 直接略過，下一輪再看，也是 `0`。所以 launchd 看到 `0` 不代表每張 Issue 都有進展，要看印出的 JSON。
       - `1`：`take` 或 `settle` 的結果裡至少一個有 `error`（帳本、GitHub 或 I/O 問題，Issue 留在佇列），或下面「`take()` 開頭的例外」。
       - `2`：另一個 `run-once` 拿著 `issues.lock`，印 `{"error": "BUSY"}`，什麼都沒做。
       - `3`：啟動檢查失敗，印 `{"error": <碼>, "detail": ...}`，不碰任何 Issue、不抓取。碼：`CLONE_NOT_STATE_MIRROR`、`LINEAGE_REMOTE_UNKNOWN`、`LINEAGE_REPOSITORY_MISMATCH`（origin 不是 `--repo`）、`GH_IDENTITY_NOT_BOT`、`BAD_STATE`、`BAD_CONFIG`（`prepare()`）。
     - **`take()` 開頭的例外**：`_verify_origin`、`_verify_single_branch`（`LINEAGE_MIRROR_NOT_SINGLE_BRANCH`）、`git fetch origin main`、`git rev-parse origin/main` 和佇列（queue）列表，以及 `settle()` 開頭的 running 列表等同類步驟，都在逐一處理 Issue 的 `try` 之外。這些步驟丟出 `RuntimeError`（例如多分支的 mirror、或抓取失敗）時，`main()` 只有 `try/finally`，沒有接住：行程以 traceback 結束，結束碼 1，**不印 JSON，這一輪的 `settle` 也不會執行**（已完成的任務不會在這一輪收尾）。所以「runner 啟動時拒絕多分支 mirror」實際上是結束碼 1 加 traceback，不是結束碼 3 加 JSON；排程端要把「結束碼 1 且沒有 JSON」當成啟動期失敗，看 stderr 的碼。（程式要不要改成回 3 或照跑 `settle` 是另一件事，見 #631。）
   - **接手**：符合條件的 Issue 交給 Cairnwork，改標成 `cairnwork:running`，並留言附上 task id。
   - **收尾**：
     - 完成而且 Core 判定 VERIFIED：推出分支 `cairnwork/<issue>-<attempt>`，開成 **draft PR**。PR 內文寫 `Refs #N`、附上 Nexus 的標記，再列三行出處 `Worker:`、`Requested model:`、`Observed model:`（取自 Cairnwork 自己的設定和 dispatcher 回報，候選 commit 訊息有同樣三個 trailer；缺的、或沒開 `agy_run_as_user` 時的 Observed model 一律寫 `unknown`，絕不預設成 Claude），Issue 標成 `cairnwork:pr-opened`。
     - 沒有完成：在 Issue 留言寫明原因，標成 `cairnwork:failed`。不會自動重跑；要重試，就修改區塊內容，那會成為一件新任務。
   - **格式不符**：留言一次說明原因，改標成 `cairnwork:needs-fix`，移出佇列。
   - **請求檔先存好才綁定（#466）**：intake 先挑 task id，把請求寫成新檔、fsync 檔案和 `requests/`，然後才綁定 ledger。存檔失敗就什麼都不綁，下一輪同一把 key 自動重送，不用人處理；綁定被拒或重送拿到舊任務時，那份沒被綁的檔會刪掉。所以綁定之後的請求檔一定完整在磁碟上。
   - **綁定的任務已 FAILED、存下的請求檔卻不見或只寫了一半**（只會出現在改順序以前綁定的舊任務）：當成 needs-fix，碼是 `TASK_BOUND_REQUEST_UNREADABLE`，不接手、不用同一把 key 重送（#443）。判斷只看讀檔那一步本身：在已開啟的 `requests/` 目錄裡找不到這個檔，或打開的一般檔整個讀出來不是完整的 ASCII JSON（被截斷、格式錯、含非 ASCII 位元組；光看內容分不出是寫到一半還是損壞，兩種都代表請求已經遺失，needs-fix 不接手、交給人看，是失敗即關閉），才算請求本身壞掉；不事後再看一次狀態（#450）。區塊本身沒錯，只改區塊重排、請求內容沒變時會撞 `REPLAY_FORBIDDEN`，所以留言請維護者先 `cairnwork-route supersede` 那個任務、再修改區塊重排。其他情況都照舊回報 error、Issue 留在佇列：config.json、權限、I/O 錯誤，`requests/` 不見或是 symlink，請求檔位置是 symlink（不跟隨，不管指向哪裡）或不是一般檔。
   - **`requests/` 不見或被換成 symlink**：ledger 裡有任務（不論狀態）或讀不到 ledger 時這是狀態損壞，`prepare()` 不再重建空目錄，而是以 `BAD_STATE` 拒絕；`run-once` 每一輪都以結束碼 3、`{"error": "BAD_STATE"}` 結束，不碰任何 Issue。`cairnwork-route submit`、`accept`、`drain` 也一樣拒絕（drain 被拒時 submit 本來就已被拒，等於停收）。修法是從備份復原 `requests/`，不是自己 `mkdir` 一個空目錄（那樣綁定的任務的請求還是不見，只是把損壞藏起來）。沒有 ledger 或 ledger 裡沒有任務時照常建立 `requests/`。
   - **身分不可信**：照 EIA 的做法完全不碰，也不留言。
   - **Cairnwork 停止接新任務（drain）時**：Issue 留在佇列，下一輪再試。

## 在 Issue 任務裡用私有測試 bundle（取代推 `cwt-*` 分支）

要宣稱「worker 看不到隱藏測試」的任務，照這個順序做：

1. 作者在自己的 clone 建單一 commit 的測試分支（父 commit 是 main 上的某個版本，只動 `tests/` 底下的一般檔案），**不要推到目標 repo**。
2. `git bundle create tests.bundle <branch> ^<base>`。
3. 由跑 Cairnwork 的帳號匯入：`cairnwork-verify --state <目錄> import-tests --repo-path <mirror> --bundle tests.bundle`（細節與拒絕條件見下方「私有存放區」）。
4. state 的 `config.json` 設 `"test_source": "bundle"`（沒匯入就拒絕，絕不退回 origin）。
5. Issue 的 `eia-task` 區塊把該 commit 的 40 位 hex 填進 `test_commit`，其餘照常。
6. 要出證明時，確認證明包 `test_source` 是 `"bundle"`（它是該次執行時用的模式，之後改 config.json 不會改變它）（`cairnwork-attest verify --json` 會印出）；是 `"auto"` 或 `"none"` 的證明不能拿來宣稱測試保密。

## 保證與限制

- 用的是和 Gateway 轉送相同的 state，所以 `in-flight` 兩邊的任務都算得到；停止接新任務（`drain`）也同時對兩邊生效。
- 冪等鍵由 Issue 號碼加上區塊雜湊組成：重複執行不會重複派工，也不會重複留言。
- 同一個 repo 只用一個 state；repo slug 一律以小寫儲存（鍵、紀錄檔名、欠帳標記都是）。曾用大寫拼 `--repo` 的 state，升級前先反覆執行 take 與 settle，直到 `issues/` 裡沒有大寫拼法的紀錄或 `.hook-owed.json` 標記為止；舊拼法的紀錄與標記升級後不會被讀到。
- base 是專用 clone 的 `origin/main`（每次都先 fetch），不使用任何共用的工作目錄。
- Cairnwork **不合併 PR**。draft PR 照一般規則審查，檢查全綠後由審查者合併。
- 推送之前會再檢查一次：commit 格式、是否為 base 的後代、改動的檔案都在 `allowed_files` 裡。開 PR 之前會先查有沒有既有的 PR，所以中途失敗後重跑也不會重複開。
- 同一時間只會跑一輪（鎖）。收尾開 PR 前會重新檢查可信身分與區塊雜湊（#624）：不一致就改 `cairnwork:needs-fix`、留言說明、不開 PR，要由可信的人重新排入。
- 目標 repo 的測試需要該 repo 自己的依賴和 pytest 設定。依賴：用 `scripts/setup_target_venv.sh` 建 venv，並在 state 的 `config.json` 設 `verifier_python`。一個 state 目錄只有一個 `verifier_python`，所以 `--repo` 一個 repo 就要配一個自己的 state 目錄（見 `docs/GATEWAY_ROUTE.md`）。pytest 設定一律取自 base commit，由 `src/cairnwork/pytest_config.py` 處理。
- **測試目錄（`test_roots`）**：很多專案的測試放在套件目錄裡（例如 `pkg/tests/`），不是最上層的 `tests/`。state 的 `config.json` 可設 `"test_roots": ["pkg/tests"]`（相對目錄的清單，預設 `["tests"]`，最多 8 個）。它同時決定三件事：verifier 目標（`python3 -m pytest -q pkg/tests/test_x.py`，不在清單內的目錄一律拒絕 `VERIFIER_NOT_ALLOWED`）、延後測試 commit 只能新增或修改哪些目錄下的檔案、以及候選不可改的測試檔（每個根目錄底下的檔案都算，`conftest.py` 等保護檔名在任何位置都照舊不可改，也不可放進測試 commit）。每一項都要是乾淨的相對路徑，只含英數、底線、連字號和 `/`，每一段不能以 `-` 開頭，最後一段必須剛好是 `tests` 或 `test`（區分大小寫，所以設定不會讓延後測試 commit 改到正式程式）：不能是空的、`.`、絕對路徑、含 `..`、結尾斜線、萬用字元，也不能落在保護路徑（例如 `.github`）；違反就是 `BAD_CONFIG`。執行時還會檢查 base commit：根目錄路徑上的每一段若存在，必須是真的目錄，是符號連結或檔案就拒絕 `TEST_ROOT_NOT_A_DIRECTORY`。延後測試 commit 裡也不能有候選不可改的檔名：`conftest.py`、`pytest.ini`、`setup.cfg`、`tox.ini`、`pyproject.toml`、`setup.py`、`sitecustomize.py`、`usercustomize.py`、`*.pth`；`__init__.py` 仍允許（只有測試自己 import 套件時才會執行）。沒設時行為與以前完全相同。一個 state 目錄只對應一個目標 repo，所以這個設定也是一個 repo 一份。上游修法本身要改測試根目錄底下檔案的任務（helper、fixture、資料檔）不在 Cairnwork 的模型內（候選只寫程式，測試負責判定），應在選題時、建環境之前就濾掉，理由記為 `fix-touches-test-tree`（#713，2026-11-03 決定保留保護）。
- **來源血緣（`require_base_on_main`）**：state 的 `config.json` 可設 `"require_base_on_main"`（布林，預設 `true`）。新任務綁定前，Cairnwork 會 fetch 任務 repo 的 origin main，base commit 不在 origin/main 的歷史裡就拒絕 `BASE_NOT_ON_MAIN`；fetch 失敗則是另一個錯誤碼 `ORIGIN_FETCH_FAILED`（fail closed）。沒有 origin 的 repo 要在 config.json 設 `require_base_on_main` 為 `false`。重送已綁定的任務不重查。這是提交時防呆的檢查（擋誤送），不是防惡意呼叫者：路由路徑不跑 `verify_origin`。
- **帳號池調度器（`agy_dispatch`）**：多個程序共用一池 agy 帳號的主機上，state 的 `config.json` 可設 `"agy_dispatch": "/絕對路徑/調度器"`（必須是絕對路徑，否則 `BAD_CONFIG`）。設了之後 worker 不直接呼叫 `agy`，改執行這個調度器，由它選帳號、持有租約、額度用完時換帳號。固定的參數形狀由測試鎖定：`--cwd=<attempt 目錄> --mode=accept-edits --model=<model> --timeout=<秒> --pool-wait-timeout=<秒> --max-calls=1 --provider-stall-seconds=<秒> --stream-no-progress-seconds=<秒>`，再加每個允許檔案一個 `--write-path=<檔名>`（一律用 `=` 連接，所以以 `-` 開頭的值不會被當成選項；`model` 必須是單行字串，否則 `BAD_CONFIG`）；提示詞從 stdin 送入，沒有 `--sandbox`（寫入範圍由調度器依 `--write-path` 限制）。環境變數與以前相同的白名單，外加以 `NEXUS_AGY_` 開頭的調度器調校變數；其他變數一律不傳。調度器的 stderr 不寫入磁碟，worker 邊讀邊只留最後一行（最長 64 KiB） `NEXUS_AGY_DISPATCH {json}`：結束碼 75 且 `status` 為 `pool_exhausted`（整池都沒額度）時，任務失敗原因是 `WORKER_FAILED: AgyPoolExhausted: POOL_EXHAUSTED: ...`，不會換模型也不會退回直接呼叫 `agy`；逾時時先對調度器的程序群組送 SIGTERM，最多等 15 秒讓它釋放租約，再照舊 SIGKILL（直接呼叫 `agy` 的路徑不變）；其他失敗（找不到或不可執行、逾時、非零結束碼）沿用 `WORKER_FAILED: AgyWorkerError`。時間參數（整數秒，1 到 86400）：`agy_dispatch_pool_wait_seconds`（預設 600）、`agy_dispatch_provider_stall_seconds`（預設 900）、`agy_dispatch_stream_no_progress_seconds`（預設 900）；模型執行總時間仍是 worker 的 900 秒。沒設時 argv 與行為跟以前完全相同（測試鎖定）。
- **預設隔離範圍：沒有 worker 帳號時（#629；#19 已於 2026-10-23 關閉，缺口沒有消失）**：`agy_run_as_user` 預設 `None`（`intake_config.py:23`），agy 以和擁有者同一個系統帳號執行，隔離範圍只有 `--sandbox` 加環境變數白名單：
  - agy 的環境保留 `HOME`（`workers/agy.py:45`，agy 要從 HOME 底下的檔案登入）；`workers/agy.py:9-12` 自己寫明 worker 讀得到 HOME 底下的任何東西，白名單「只縮小暴露，不是邊界」。直接執行的指令只帶 `--sandbox`，沒有外層的沙盒 profile（`workers/agy.py:186`）。
  - 驗證用的憑證遮罩只對 verifier 生效（`verifiers.py:304`，`mask_home_credentials=account is None`），不涵蓋 worker。
  - `<state>/requests/<task>.json` 存的是送件時的原樣內容，含 `test_commit`（`intake_request.py:100-108`），權限 0600；同一個帳號底下，0600 擋不住 worker。
  - 結論：預設設定下，worker 的讀取範圍等於擁有者帳號的讀取範圍，包含機器人設定（`~/.config/nexus-agent-bot`）、agy 帳號池登入檔和已存的請求檔。要縮小，唯一的選項是下一項的 `agy_run_as_user`（`docs/SECURITY.md` 的「What the worker can reach (hidden-test confidentiality)」段）。Cairnwork 目前在沒設的時候不會印提示（preflight 只回 OK），也不會因為目標是非本機 repo 而強制要求；要不要改預設是另一個決定。
- **worker 帳號（`agy_run_as_user`，#19 Phase B 呼叫端，#183）**：設了 `agy_dispatch` 之後，`config.json` 可再設 `"agy_run_as_user": "_cairnwork_worker"`（只能是帳號名稱：字母、數字、`_`、`-`，最長 64 字，否則 `BAD_CONFIG`；沒設 `agy_dispatch` 時設它也是 `BAD_CONFIG`，因為只有調度器能換帳號）。設了之後 worker 多傳 `--run-as-user=<帳號>` 給調度器，由調度器（仍以 owner 身分選帳號、持有租約）把 agy 本身跑在那個 macOS 帳號下：每次 attempt 在 `/Users/Shared/cairnwork-worker/worker-runs/<32 位十六進位 run tag>/` 複製一份 clone（不含 `.git`），經 `sudo -n -u <帳號> /Users/Shared/cairnwork-worker/bin/agy-worker-exec` 加 Seatbelt 執行，結束後把改動複製回 attempt clone（一次性 sudo 設定見 `scripts/setup_worker_user.sh`；調度器端見 Nexus-new #2884）。**有的隔離**：模型程序讀不到 owner 的家目錄、agy 帳號池、Cairnwork 的 repo／log 和其他 attempt；attempt clone 的快照規則不變（仍只收允許的檔案）。**沒有的隔離**：每個 run 共用同一個 worker uid，run 之間靠調度器的 per-run Seatbelt profile 分隔，不是靠檔案權限；調度器本身仍以 owner 身分執行。**證據：worker 收據**（調度器最低版本：Nexus-new commit `4f526e8cab743f036ae556b27a1e86c0456bc564`，PR 2903／#2888）。**只能在含這個 commit 的調度器上啟用 `agy_run_as_user`**：有 `--run-as-user`（fcdbc278b）但沒有 PR 2903 的調度器會把 worker 的 stderr 原樣轉出，worker 可以自己印一整組看起來正確的收據而通過檢查，Cairnwork 分不出真假，也沒有可靠的版本訊號可以拒絕舊版，所以這是部署前提，不是執行時檢查。收據格式：調度器每個 attempt 在 stderr 寫三行（前綴同狀態行 `NEXUS_AGY_DISPATCH`）：`WORKER_LAUNCH`（`run_as_user`、`run_root`、`run_root_id`、`wrapper_sha256`）、`WORKER_SWEEP`（`result`、`wrapper`、`left`）、`WORKER_CLEANUP`（`run_root_removed`、`worker_failure` 只留 `KIND:reason`），最終狀態行仍在最後；worker 自己印出的同形狀行會被調度器加上 `[provider]` 前綴，Cairnwork 不讀。worker 讀**所有**調度器行（最多 64 行、每行最多 64 KiB；超過行數、某行被截斷、或讀取失敗都當收據不完整；超過 64 KiB 的行其餘部分一律丟到換行為止，所以 worker 不能把收據藏在超長行的後段），只有下列全部成立才算隔離成功：每個有收據的 attempt 三行各一次、`WORKER_LAUNCH` 的帳號等於設定的帳號、`run_root` 是 `/Users/Shared/cairnwork-worker/worker-runs/<32 位十六進位>`、`WORKER_SWEEP` 是 `clean`／`CLEAN`／`left` 空、`run_root_removed` 為真、沒有 `worker_failure`；結束碼 0 時最後一行還必須是 `completed` 狀態，且它的 attempt 有 `WORKER_LAUNCH`。否則 attempt 失敗（`AgyWorkerAccountFailed`），原因碼：`WORKER_RECEIPT_MISSING`（沒有收據，例如調度器沒照旗標做）、`WORKER_RECEIPT_MISMATCH`（帳號或 run 目錄不對）、`WORKER_RECEIPT_DUPLICATE`、`WORKER_RECEIPT_INCOMPLETE`、`WORKER_RECEIPTS_UNKNOWN`、`WORKER_SWEEP_UNCLEAN`、`WORKER_RUN_ROOT_LEFT`、`WORKER_ACCOUNT_FAILED`（收據點名的 `worker_failure`）、`DISPATCH_STATUS_MISSING`（最後一行不是 `completed`，例如 Popen 失敗）。每次都在 agy log 旁留 `<attempt>.agy.worker.json`（owner 限定）：讀到的收據、事後清掃結果、找到的問題。**失敗即失敗（fail closed）**：調度器回報帳號、wrapper 或複製回來失敗（`failure_kind` 含 `AGY_WORKER_`／`RUN_AS_USER_`，不論結束碼），attempt 失敗原因是 `WORKER_FAILED: AgyWorkerAccountFailed: WORKER_ACCOUNT_FAILED: <failure_kind>`，絕不改以 owner 身分執行 agy；不認得這個旗標的舊版調度器會以結束碼 2 拒絕，同樣是失敗。**清理**：補不補清只看收據，不看調度器怎麼結束：收據證明已乾淨清掃（`clean`／`CLEAN`／`left` 空）且 `run_root_removed` 的 run 不再補清（這時 wrapper 的 `--sweep` 也會因目錄不存在拒絕，結束碼 64）；其他每個有 `WORKER_LAUNCH` 的 run，不論是逾時被殺、被別人以訊號殺掉、崩潰、輸出被佔住、或帶著 `failed` 最終狀態正常結束，都會事後補清，attempt 仍然失敗。owner 無法對另一個 uid 送訊號，worker 從調度器已寫出的 `WORKER_LAUNCH` 收據取得 run 目錄（不讀程序表猜；就算其他行遺失或讀取失敗，解析成功的收據照樣補清，attempt 仍然失敗）。收據沒顯示「已乾淨清掃並刪除」、目錄還在、而且目錄的 (dev, ino) 仍等於收據的 `run_root_id`（避免同一路徑已換成別的 run）的，就以 `sudo -n -u <帳號> /Users/Shared/cairnwork-worker/bin/agy-worker-exec --sweep <run_root>` 請 wrapper 殺掉那個 run 的 worker 程序，只有 wrapper 回報 `AGY_WORKER_SWEEP clean`（結束碼 0）才刪掉留下的 run 目錄（裡面有該次租用帳號的 agy session 檔）；清不乾淨、wrapper 拒絕、收據帳號或 `run_root_id` 不符、被訊號殺掉前沒有任何 `WORKER_LAUNCH` 收據（launch 情況不明）、或目錄已不在但沒有乾淨的 `WORKER_SWEEP`，attempt 失敗原因是 `WORKER_SWEEP_UNCLEAN`，run 目錄保留待人工處理。沒設時 argv 與行為跟只設 `agy_dispatch` 時完全相同（測試鎖定）。部署注意：第三輪 A/B 量測進行中不要在線上 state 啟用（其 PREREG 固定 worker 與 owner 同 uid），等第三輪定案後再開。
- **重送邊界（`REPLAY_FORBIDDEN`）**：同一份已綁定的請求（`request_digest`）換冪等鍵或換 card 再送，已完成或已失敗的回 `REPLAY_FORBIDDEN`，進行中的回 `RECONCILIATION_REQUIRED`，都不會重跑。所以編輯過區塊、但綁定的請求內容沒變的 Issue，每一輪都會被擋下（安全，不會重跑）；要重做就換新的測試 commit，或真的改動請求內容（FAILED 的舊任務要先人工 SUPERSEDED，`cairnwork-route supersede`）。
- 和 EIA 不重複：`cairnwork:queue` 是另一個標籤。要做 A/B 比較時，再明確把同一張 Issue 兩個標籤都貼上，兩邊各自開 PR，最後只合併一張。

## 延後測試怎麼寫才不會被字面值作弊騙過

候選在執行期間讀得到延後測試的原始碼，所以只比對字面期望值的測試，可能被「照著測試寫出剛好過關的答案」騙過，即使函式本身沒有做對。寫延後測試時：

1. **輸入要和可見測試不同。** 可見測試用過的輸入，延後測試不要再用。
2. **至少一條性質式或不等式斷言**，不要全部只比對字面值。例如檢查結果的範圍、單調性、和輸入的關係。
3. **同一個函式至少呼叫兩次，輸入不同。** 單一輸入的答案最容易被硬編碼；多個輸入加上性質式斷言會提高硬編碼的成本。第 1–3 條只是提高成本，候選既然讀得到測試原始碼，仍可能逐一特判；真正保密要靠第 5 條。
4. **型別檢查用 `isinstance`，不要用 `type(x) is int`。** 前者符合一般的 Python 型別語意，後者會誤擋合法的子類別。注意 `bool` 也是 `int` 的子類別，要排除時另外檢查 `not isinstance(x, bool)`。
5. **需要真正保密的期望值，用黑箱檢查**（`cairnwork-verify run --blackbox <宣告檔>`，見 `docs/BLACKBOX_COVERAGE.md`）：期望值留在 Cairnwork 自己的程序裡，候選碼讀不到。一般 pytest 延後測試和候選碼同程序，不受這種保護。

好壞對照（`square(x)` 應回傳 x 的平方）：

```python
# 弱：單一字面值，可以被硬編碼過關
def test_square():
    assert square(3) == 9


# 較強：不同於可見測試的輸入、呼叫兩次、性質式斷言、isinstance
def test_square_properties():
    a, b = square(7), square(-12)
    assert isinstance(a, int) and isinstance(b, int)
    assert (a, b) == (49, 144)
    assert b > a > 0  # 不等式
    assert square(-5) == square(5)  # 性質：偶函數
```

## 常設 KPI：7 天返工率

每一張由 Cairnwork 從 Issue 交付、且已合併的 PR（下稱「原 PR」），都要記「7 天返工率」。它是第一層指標，和一次成功率（送進件的 Issue 中，第一次執行就產出可合併 PR 的比例）一起報告，不單獨拿來下結論。

- **定義**：以 PR 數計。分母是合併已滿 7 天（窗口已走完）的原 PR；分子是其中至少有一個「返工 PR」的原 PR。
- **時間窗**：比的是後續 PR 的合併時間，落在原 PR 合併時間之後、7×24 小時以內（含整點）。
- **判定順序**：窗口內每一個後續已合併 PR，依序逐條判定，第一條成立就停：
  1. 是還原（revert）原 PR 的 commit → 算。
  2. 只改格式（空白、換行、import 排序、formatter 輸出），沒有其他改動 → 不算。
  3. 和原 PR 改過的行有任何一行重疊（以 git blame 追到原 PR 的 commit 為準，程式碼和非程式碼檔都一樣）→ 算，不管有沒有引用原 Issue／PR。
  4. 內文、commit 訊息或留言引用原 Issue／PR，而且說是要修正它 → 算，即使改的是別處。
  5. 其他（包括只是提到原 PR、沒說要修正它）→ 不算。
- **記錄**：每次交付一列，放在該 state 目錄的交付紀錄裡（欄位：repo、Issue、原 PR、合併時間、返工 PR 編號或空白、判定日期）。合併滿 7 天後補填一次，不回頭重算。交付紀錄的格式由 Cairnwork 整合負責人定義。

## 驗證別處產生的 commit：`cairnwork-verify`

候選 commit 不是 Cairnwork 的 worker 做的（例如另一個 agent 或 CI 產生）時，用同一套檢查判定它（程式是核心的一部分：`src/cairnwork/verify_candidate.py` 與 `verify_cli.py`）：

```
cairnwork-verify --state DIR run --repo-path P --base SHA --candidate SHA \
  --allowed-file F [--allowed-file F ...] --verifier "python3 -m pytest -q tests/..." [...] \
  [--test-commit SHA]
cairnwork-verify --state DIR cleanup     # 某次執行被強制結束後，在 recover 之前跑
```

- 檢查和 worker 的產出完全相同：候選必須是 base 上的單一 commit、只動 `allowed_files`（不能刪檔、不能有 symlink 或 submodule）；給了 `--test-commit` 就在 worker 之後才疊上延後測試（同樣的「從未出現過」和單一父 commit 規則）；verifier 在沙盒裡跑（同樣的白名單，任何 skipped 都算失敗）；最後交給 Core 公證，回應必須綁定這個 commit。
- 只印一個 JSON：`status`（`VERIFIED`、`FAILED`、`REFUSED`、`UNCOMPARABLE`）、`verdict`（通過時是 `VERIFIED <protection>`，例如 `VERIFIED same_process_only`，讓保護等級跟著 VERIFIED 一起被讀到；其他時候與 `status` 相同；只是新增欄位，`status`、`verified` 和結束碼不變）、`verified`、`reason`、`core_status`（Core 自己回的字，是否通過以 `verified` 為準）、`judged_commit`、`executed_tree`、`binding`、`uncomparable`（UNCOMPARABLE 時是 `{code, detail, rule: "base-compare-v1"}`，其他時候是 `null`）、`tests_consumed`（`true` 表示 `--test-commit` 現在已經登記為用過，重試要推一個新的測試 commit；沒給 `--test-commit` 時是 `false`；結束碼 1 的內部錯誤 `{error: "INTERNAL", detail}` 和 `run` 結束碼 2 的拒絕 `{error, detail}` 也帶這一欄）。結束碼：0 通過，2 拒絕、不可比較或未通過（看 `status`），3 用法錯誤，1 內部錯誤。
- 執行前的政策拒絕也會帶 `status: REFUSED`、`verified: false` 和 `reason`；`error`、`detail` 維持不變。
- **`verifier_mode`**：`account`（這次實際用了驗證帳號）或 `sandbox_only`（沒用帳號、只靠沙盒，是較弱的模式）。值取自這次執行實際使用的帳號物件，不是從設定檔推斷；不寫進公證紀錄，公證 schema 不變，所以 attest 的 `assurance.verifier_account_isolated` 仍是 `unknown`。
- **帳號預檢與 `tests_consumed`（#234 PR-C）**：設了驗證帳號時，任何測試 commit 被登記用過（燒掉）之前，先確認帳號能跑它的 Python；不能就回 `status: "UNCOMPARABLE"`、`uncomparable.code: "VERIFIER_ACCOUNT_UNUSABLE"`（`detail` 指出擋住的那一層目錄）、`tests_consumed: false`，測試 commit 沒燒，修好帳號後可以用同一個測試 commit 重跑。燒掉之後才出現的 UNCOMPARABLE（base 不能比較、P2P 探測失敗、base 階段帳號出錯）都是 `tests_consumed: true`。輸出絕不會因此變成通過（`verified` 仍只看 Core）。
- **燒之前與燒之後的拒絕（#337、#324、#339）**：執行前就能判斷的拒絕都在燒之前，`tests_consumed: false`，同一個測試 commit 可以重跑：嚴格模式（`test_source: bundle`）的私有 store 不安全或沒匯入這個 commit；沒設 `origin_url`、store 裡也沒有這個 commit（`TEST_ORIGIN_NOT_CONFIGURED`，#2042）；自動模式下 store 存著這個 commit（mirror 沒有，所以會從 store 取）而 store 不安全；state 或 run root 落在沙盒遮蔽的路徑（`STATE_UNDER_SANDBOX_MASK`；Linux 上遮蔽目錄若是 symlink，指向的位置也算：相對 symlink 的目標會被遮掉，絕對 symlink 則讓 bwrap 起不來）。看測試 commit 內容才判斷得了的拒絕（`TEST_COMMIT_NOT_ON_BASE`、`TEST_COMMIT_SCOPE`、`TEST_COMMIT_EMPTY`、`TEST_COMMIT_UNPARSABLE`、`TEST_COMMIT_ANALYSIS_LIMIT`）留在燒之後，`tests_consumed: true`：燒的時機是測試 commit 進到這次執行的 clone 之前，這樣中途當掉也不會留下一個沒登記、還能重用的 commit；要讀內容就得先把它拿進來，所以排在後面。分析逾時或失敗也拒絕，不能自動重試；換新的測試 commit 後才能重跑。從 origin 取的 commit 只能這樣；存在私有 store 的 commit 雖然已在這台機器上（匯入時已檢查過只有一個 parent），其餘內容檢查目前一樣排在燒之後。
- **不相容的新值（#234）**：`UNCOMPARABLE` 是新的 `status`，表示 base 本身沒辦法比較（見上方「確認測試有效」），沒有證據，既不是通過也不是擋錯。以前這些情況回 `REFUSED`（`TESTS_DO_NOT_FAIL_ON_BASE` 或 `P2P_BASE_PROBE_UNUSABLE`）。用 `status == "REFUSED"` 判斷「擋下了」的呼叫端要另外處理 `UNCOMPARABLE`，不能把它算成擋錯或通過；只看結束碼的呼叫端不受影響（仍是 2）。
- **收據綁定（#229）**：給了 `--test-commit` 時，verifier 跑的是暫存 clone 裡「候選＋延後測試」的 commit（`judged_commit`）。這個 commit 只存在於暫存 clone，跑完就刪，而且它的 id 含 commit 時間，別人重算不出來。所以 Core 公證的對象改成它的 **tree**（`target_revision = git-tree:<executed_tree>`），收據主體是 **PR head（候選本身）**，`binding` 記下 `rule`（疊合規則 `overlay-v1`）、`base`、`head`、`test_commit`、`test_paths`、`executed_tree`、verifier 指令（`verifiers`，不含 P2P 選出的額外測試）。`sha256(binding)` 取代 Core 請求的 `acceptance_contract.requirements_hash`，Core 回應會回傳這份 contract 的 hash，換掉或拼接 binding 都對不上。notary 紀錄升到 schema 3，多一欄可為 NULL 的 `binding_json`（用 `ALTER` 遷移，舊列是 NULL、照舊驗）。之後 `cairnwork-attest statement --candidate <候選>` 簽出 v0.2 收據，收件方離線驗證的方式見 `docs/ATTESTATION.md`「External candidates」。沒給 `--test-commit` 時 `judged_commit` 就是候選，`binding` 是 `null`，一切照舊（綁 commit、v0.1 收據）。這個變更之前簽的外部候選收據（主體是暫存 commit）依然驗不了。
- 和 `submit` 一樣：state 沒有 `ACCEPTING`（drain 中）就拒絕（`VERIFY_NOT_ACCEPTING`），拿到執行鎖之後會再檢查一次。
- 所有檢查都在這次執行專用的暫存 clone（`<state>/verify-scratch/`，結束就刪）裡跑：從 state 設定的 `mirror`（沒設就從 `--repo-path`）clone，再把 base 和候選從 `--repo-path` fetch 進暫存 clone。外部的候選**不會**進共用的 mirror，也不會寫進呼叫者的 repo（所以不會讓之後的測試 commit 看起來「已出現過」）。
- `--test-commit` 的處理和 worker 路徑相同（例外：沒有 origin 時 worker 路徑仍是先燒再失敗，見 #2042）：先對 mirror（沒設就是 `--repo-path`）做「從未出現過」檢查，已存在就拒絕（`TEST_COMMIT_ALREADY_EXPOSED`）；測試 commit 從 state `config.json` 的 `origin_url`（只認這個，repo 自己的 remote 不算；沒設、store 裡也沒有這個 commit 時，在燒之前就以結束碼 2 回 `{error: "TEST_ORIGIN_NOT_CONFIGURED", detail, tests_consumed: false}`，設好後可以用同一個測試 commit 重跑）抓進暫存 clone。沒有 `origin_url` 時，也可以先用 `import-tests` 把測試 commit 匯入 bundle（見「私有存放區」），不需要 origin，疊在候選上後一起驗證，暫存 clone 結束時刪除。**測試 commit 一旦被一次 verify 取用（抓取之前就先用 `O_EXCL` 建立 `<state>/verify-used-tests/<sha>`，所以任何候選程式碼執行之前就登記了，崩潰或之後被拒絕也算用過），就視為已外洩（候選的程式碼和 log 看得到它），之後同一個 commit 一律拒絕 `TEST_COMMIT_ALREADY_EXPOSED`，要換新的測試 commit。只遮掉 log 不夠，因為通過或失敗本身就會洩漏測試內容，所以測試 commit 只能用一次；父 commit 不對的候選在登記之前就被拒絕，燒不掉它。**verify 被中途終止也一樣：只要終止發生在登記之後，這個測試 commit 就已經用掉，重跑同一個 commit 會回 `TEST_COMMIT_ALREADY_EXPOSED`（沒有續跑，要換新的測試 commit）。只有 Ctrl-C（KeyboardInterrupt）會回 `INTERRUPTED` 並附 `tests_consumed`；被 `kill`（SIGTERM、SIGKILL）終止時沒有任何輸出，要看 `<state>/verify-used-tests/<sha>` 在不在，在就是用掉了。登記之前（例如父 commit 檢查、state 檢查）就被終止的，沒有用掉。
- 不跑 worker，也不在 ownership 帳本建立任務，所以 `in-flight`（部署器的靜止檢查）看不到它；它持有共用的執行鎖，所以 `recover` 這時會回 `RUN_LOCK_BUSY`。共用鎖不互相排斥：兩個 verify（或 verify 與 submit）同時跑都會完成，不會回 `RUN_LOCK_BUSY`；只有 `recover`、`migrate-notary` 這類要獨占鎖的指令會被擋（或擋別人）。Core 紀錄寫進 state 的 notary，任務代號以 `verify-` 開頭。
- 執行期間在 `<state>/verify-runs/` 放一個加鎖的標記檔；行程被強制結束時核心的 `recover` 看不到它（沒有帳本記錄），改用 `cleanup`：它清掉已死執行的殘留 clone、暫存 clone、基準目錄和孤兒 verifier 行程，還活著的執行（鎖還在）不動。每次 `run` 開頭也會先做一次。**強制結束後請先跑 `cleanup`，再跑 `recover`**，否則孤兒 verifier 會讓 `recover` 以為驗證帳號不閒。注意：設了驗證帳號時，`cleanup` 沒有權限結束以該帳號執行的行程（它只清得掉自己啟動的行程和目錄）；那些行程由 `recover` 的閒置檢查（`require_idle`）處理。`cleanup` 只在行程已確認清空、暫存目錄確實不在、標記檔確實移除時，才把該次執行列入 `cleaned`；任一步無法確認就保留標記檔、列入 `kept`，並以結束碼 1 結束，下次執行會再試一次（結束碼 0 代表全部清乾淨）。暫存目錄位置本身是符號連結時不會被自動移除，會一直列在 `kept`，要人手動移除該連結（與其下的內容）後下次才會清掉。每次執行開始時會在標記檔記下開始時間（Linux），`cleanup` 據此不把比該次執行更早啟動、讀不到環境的同帳號行程當成它的；沒有記錄時（macOS）維持嚴格判斷。
- 候選必須能從 `--repo-path` 取得（先推到一個分支或 fetch 進來），而且在 `--repo-path` 裡就先檢查它是 base 上的單一 commit（否則 `NOT_ONE_COMMIT_ON_BASE`），之後才 fetch 或做任何其他事；蓋在隱藏測試 commit 上的候選因此在任何東西被抓取之前就被拒絕，不會讓該測試 commit 變成「已出現過」。

## Upgrading Core

The notary compares every stored verdict with the Core identity it is configured to
expect (`core_identity` in `config.json`, else the Core installed beside Cairnwork), at
read time. After a Core upgrade, rows recorded under the old Core read as not verified
(`CORE_IDENTITY_MISMATCH`). Drain in-flight tasks before upgrading, and update the pin
together with the Core.
