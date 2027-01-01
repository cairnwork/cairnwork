# 保留行為清單（試點：小 bug 修正）

依議會 D 條建立：從試點任務的實際呼叫路徑整理出 Cairnwork 必須保留的必要保障。目標是 30 條以內，但不能為了湊數而刪掉必要保障。

- **參考版本**：所有列的來源 commit 都是 Nexus-new `6ba3fc7d8`（origin/main，也是 2026-10-19 線上 Gateway 正在跑的 commit），所以不再逐列重寫；「來源」欄的行號都以這個 commit 為準。
- **路徑**：`eia_nightly.py`、`nexus_mcp_gateway_http.py` 在 `scripts/ops/`；`external_intelligence*.py`、`agy_account_pool.py` 在 `nexus/services/`；`self_hosted_task_service.py`、`canonical_core_transport.py`、`worktree_manager.py` 在 `nexus/orchestrator/`。
- **優先級**：P0＝議會點名、或少了就可能做出越權或假完成的保障；P1＝強化或防呆。
- **試點走哪條線**：Gateway 線。舊 Gateway 只把一類新任務轉給 Cairnwork，任務格式沿用 eia-task，要等 Core VERIFIED 才算完成。
- **EIA 夜間修 bug 那條線不換掉。** 它不走 Gateway，也不經過 Core。下表標「EIA」的條目是從那條線借來的保障，Cairnwork 要自己做出同樣效果。
- **狀態欄**：
  - `planned`：還沒實作。
  - `部分`：已有一部分（儲存格內寫明缺什麼），缺口各有 Issue 連結（2026-10-21 校正；先前 #2、#3、#22 誤標為 planned）。
  - `test:<id>`：已經有驗收測試。
- 每一條實作時，PR 都要把「Cairnwork 位置」和「驗收測試」兩欄補上。

| # | 優先 | 保障 | 要保證什麼 | 來源（Nexus-new） | Cairnwork 位置 | 驗收測試 |
|---|---|---|---|---|---|---|
| 1 | P0 | 入口認證 | bearer 用 `hmac.compare_digest` 比對；token 必填；只聽 loopback；請求 ≤1 MiB | `scripts/ops/nexus_mcp_gateway_http.py:57-69, 246-290, 316-318` | `src/cairnwork_protocol/ingress.py`（`check_bind`、`require_token`、`authorized`、`read_body`、`serve`；核心外，目前核心沒有任何網路入口） | `test:tests/test_ingress.py`（`test_check_bind_refuses_non_loopback`、`test_token_comparison_uses_compare_digest`、`test_http_length_statuses`、`test_core_has_no_hidden_network_entry` 等） |
| 2 | P0 | 可信身分才能派工 | 任務來源（Issue 作者、label 事件、後續編輯）都是可信身分，派工前和每次 attempt 前都重新檢查 | EIA `scripts/ops/eia_nightly.py:1079-1137` | `src/cairnwork/issue_task.py` `queue_trusted`、`issue_runner.py` `GitHub.trust`／`_take_one`（接手時檢查）；`pipeline.py` `before_attempt` 在每次 attempt 前重驗（`TRUST_CHANGED_BEFORE_DISPATCH`；#57 已關） | `test:tests/test_issue_task.py::test_trusted_queue`、`test_untrusted_queue`、`test_the_latest_label_event_counts`；`tests/test_issue_runner.py::test_untrusted_or_malformed_issues_are_not_taken`、`tests/test_issue_trust_recheck.py`、`tests/test_attempt_trust.py` |
| 3 | P0 | 嚴格解析任務 | 只能有一個 eia-task 區塊、key 固定、allowed_files ≤10、不能有 `..`、不能碰保護路徑 | EIA `eia_nightly.py:246-325` | Issue 路徑（`issue_task.py` `parse_task_block`／`pytest_argv`）與 Gateway submit 路徑（`pipeline.py` `check_task`，`TASK_ALLOWED_FILES_PROTECTED`）都套保護路徑（`protected_paths.py` `is_protected`；#51 已關） | `test:tests/test_issue_task.py::test_a_good_block_parses`、`test_refused_blocks`、`tests/test_pipeline.py`（保護路徑各例） |
| 4 | P1 | 路徑真實性 | allowed_files 必須是一般檔案，或位於既有目錄下的新檔；不能是 symlink | EIA `eia_nightly.py:1143-1155` | `src/cairnwork/taskpaths.py` `check_task_paths`（#60 已關） | `test:tests/test_taskpaths.py`（`test_a_symlink_as_an_allowed_file_is_refused`、`test_a_new_directory_is_refused_even_inside_an_existing_directory`、`test_regular_files_and_a_new_file_in_an_existing_directory_pass` 等） |
| 5 | P0 | verifier 白名單 | verifier 只接受 `python3 -m pytest ... tests/*.py` 這一種形狀；`shell=False`。`git diff --check` 不是任務可宣告的 verifier，而是擷取時由 `workspace.py` 自己強制跑（見 #13） | EIA `eia_nightly.py:328-358`；`external_intelligence_closure.py:890-985` | `src/cairnwork/verifier_spec.py` `parse_verifier` | `test:tests/test_verifiers.py::test_allowed_verifiers_parse`、`test_other_verifiers_are_rejected` |
| 6 | P0 | 送件冪等（RULE-506） | 同一個 key、同一個 hash：回傳既有任務；同一個 key、不同 hash：拒絕；同一張 card 出現第二個 task id：`DUPLICATE_LOGICAL_TASK`。CANCELLED／SUPERSEDED 釋放 card；FAILED 要先標 SUPERSEDED 才能用新 key 重試；若該次嘗試的程序沒有確認消失（recovery 讀不到程序表或殺掉的程序沒消失、worker 回報 `WORKER_SWEEP_UNCLEAN`、升級前就 FAILED 的任務），SUPERSEDED 會被拒（`TAKEOVER_REFUSED`），要先用 `takeover.supersede` 重新掃描並確認程序已消失（#244；標記與 FAILED 同一筆交易，`unswept.py`） | `nexus/orchestrator/self_hosted_task_service.py:2061-2089` | `src/cairnwork/ownership.py` `OwnershipLedger.bind` | `test:tests/test_ownership.py::test_identical_resend_returns_the_same_task` 等 6 項 |
| 7 | P0 | 任務歸屬紀錄 | 派工前用原子且持久的紀錄綁定冪等鍵、請求摘要、所屬系統、task id；歸屬不明就停止派工（議會 F 條，新規定） | — | `src/cairnwork/ownership.py` `OwnershipLedger.bind/route/set_status` | `test:tests/test_ownership.py::test_resend_cannot_move_the_task_to_another_system`、`test_unknown_task_raises_instead_of_guessing_an_owner`、`test_concurrent_binds_of_one_key_create_exactly_one_task` |
| 8 | P0 | 防重送 | attempt 以 `request_sha256` 為 key；已完成或已失敗：`REPLAY_FORBIDDEN`；進行中：`RECONCILIATION_REQUIRED` | EIA `nexus/services/external_intelligence.py:1928-1946, 2028-2046` | `src/cairnwork/ownership.py` `OwnershipLedger.bind`（`_refuse_replay`，與 bind 同一個 `BEGIN IMMEDIATE` 交易，用程式檢查、不用唯一索引，舊狀態目錄仍能開啟）；`route.py` 把 `REPLAY_FORBIDDEN`／`RECONCILIATION_REQUIRED` 都對應 exit 2；SUPERSEDED／CANCELLED 可換 key 重送。同 key／同 card 的部分見 #6 | `test:tests/test_replay.py`、`tests/test_replay_route.py`（#55） |
| 9 | P1 | 派工去重 | 每個任務、每個單元只派一次；安全重試最多一次；session 綁定任務、單元、workspace、worker | EIA `external_intelligence_fanout.py:672-706, 2112-2125` | 無自動重試（FAILED 要人工 SUPERSEDED；舊 attempt 的程序沒檢查過時，接手被拒，`takeover.py`）、非 BOUND 不執行（`pipeline.py` `run_bound_task` 回 `NOT_BOUND`）、worker 綁 `CAIRNWORK_ATTEMPT`、attempt clone 不重用。重現（兩個 runner 搶同一個 BOUND 任務）顯示 worker 只跑一次，但 journal 會多一個 attempt；已在 `journal.py` 加每任務一筆 DISPATCHED 的部分唯一索引，輸家回 `NOT_BOUND`（`pipeline.py` `_execute`） | `test:tests/test_dispatch_once.py`（#55） |
| 10 | P1 | 來源血緣 | `main_sha` 必須是 tracking main 的祖先，remote 必須相符 | EIA `external_intelligence_automation.py:579-610` | `src/cairnwork/lineage.py` `verify_origin`／`require_on_main`（`issue_runner.py` 的 `_open_pr` 與 `_test_base` 呼叫；origin 比對在 `take`／`main`；Gateway 提交時 `intake.py` 也呼叫 `require_on_main`，config.json 的 `require_base_on_main`（預設 true，無 origin 的 repo 設 false；防誤送，不防惡意呼叫者，路由路徑不跑 `verify_origin`）；git 一律經 `gitcmd.run_git`，不帶 GIT_* 環境） | `test:tests/test_lineage.py`、`tests/test_issue_origin.py`、`tests/test_intake.py`（`require_base_on_main` 各測試） |
| 11 | P0 | worktree 隔離 | 每個 attempt 都在 `expected_base_sha` 開新的 detached worktree；路徑衝突、tree 不乾淨、HEAD 漂移一律拒絕 | EIA `external_intelligence_fanout.py:574-599`；`external_intelligence_closure.py:633-658` | `src/cairnwork/workspace.py` `create_attempt_clone`（獨立 `git clone --no-local`，worker 碰不到 Cairnwork 的 repo）；`src/cairnwork/gitcmd.py`（停用 hook／fsmonitor、忽略 replace refs、清掉 GIT_*） | `test:tests/test_workspace.py::test_clone_is_a_detached_checkout_of_base_with_its_own_git_dir`、`test_clone_shares_no_object_files_with_cairnworks_repository`、`test_worker_config_commands_never_run`、`test_worker_cannot_move_cairnworks_refs` |
| 12 | P0 | 擷取時再驗範圍 | 範圍不能擴大；碰到禁止路徑就擋；allowed_files 限 1–10 個（`pipeline.py` 的 `BAD_SCOPE`），擷取時清單外的改動一律 `OUT_OF_SCOPE`（`workspace.py` `collect_candidate`）；worker 不能移動 HEAD（HEAD 漂移的檢查見 #11 引用的 fanout/closure 行號） | EIA `external_intelligence_fanout.py:1605-1647, 1839-1879`；`worktree_manager.py:2909-2942`（只有範圍與禁止路徑的計算） | `src/cairnwork/workspace.py` `collect_candidate` | `test:tests/test_workspace.py::test_out_of_scope_change_is_rejected`、`test_deletion_needs_permission`、`test_symlink_is_rejected_even_inside_scope` |
| 13 | P0 | 完整性檢查 | 對 base 跑 diff-check、刪除檢查、範圍檢查，三項都要存在而且通過，不依賴任務自己宣告的 verifier | EIA `external_intelligence_closure.py:251-344, 1415-1422` | `src/cairnwork/workspace.py` `collect_candidate`（diff --check、刪除、範圍） | `test:tests/test_workspace.py::test_whitespace_errors_are_rejected` 等 |
| 14 | P0 | verifier 執行紀律 | timeout；HEAD 固定；tree 必須乾淨；verifier 動到 workspace 就算錯；returncode 0 才算通過；每個指名的 target 都要有實際執行並通過的測試，收集階段整個被 skip 的模組不算通過 | EIA `external_intelligence_closure.py:890-985` | `src/cairnwork/verifiers.py` `run_verifiers`（在 candidate 的全新 clone 上跑、最小環境、timeout、跑後比對 tree） | `test:tests/test_verifiers.py::test_verifier_that_writes_into_the_checkout_fails`、`test_timeout_fails`、`test_inherited_secrets_do_not_reach_the_verifier`、`test_verifier_observations_lead_to_core_verified`、`tests/test_verifier_collection_skip.py` |
| 15 | P1 | 收據綁定 | 重新計算 receipt id、tree、diff hash，驗證 id 要一致 | EIA `external_intelligence_closure.py:741-860` | `notary_verify.py` `_is_verified` 比對回聲；推送前 `issue_runner.py` `_open_pr` 自 git 重讀 change set，`Notary.bound_to` 對照公證請求（diff_hash、manifest、paths、deleted_paths、來源與目標 revision），不符就以 `RECEIPT_BINDING_MISMATCH` 拒絕 | `test:tests/test_receipt_binding.py::test_each_stored_field_is_compared_with_the_recomputed_one`、`tests/test_issue_receipt_binding.py::test_a_stored_request_that_differs_from_git_is_not_pushed` |
| 16 | P0 | Core VERIFIED 才算完成（RULE-690） | 只有 nexus-certify 回 `VERIFIED` 才能進入完成；非 200 回應就是 `FAILED_VERIFICATION` | `nexus/orchestrator/canonical_core_transport.py:1265-1343` | `src/cairnwork/notary.py` `Notary.notarize`／`notary_verify.py` `_is_verified`；`src/cairnwork/core_request.py` | `test:tests/test_notary.py::test_in_scope_change_with_passing_verifier_is_verified`、`test_core_rejections_are_never_verified`、`test_verified_status_alone_is_not_enough`、`test_forged_verified_response_with_other_hashes_is_not_verified`、`test_verified_attempt_cannot_be_replayed_for_another_change`、`test_reader_must_hold_the_verified_commit` |
| 17 | P0 | 公證紀錄不可覆寫 | 每次驗證結果都保留，後一次不能蓋掉前一次（Nexus-new 用 `INSERT OR REPLACE`，transport:1321，這裡不照抄） | 反例：`canonical_core_transport.py:1321` | `src/cairnwork/notary_schema.py`（UNIQUE(task_id, attempt_id)＋禁止 UPDATE/DELETE 的 trigger＋BEFORE INSERT 的 `no_overwrite` trigger） | `test:tests/test_notary.py::test_failed_attempt_stays_failed_and_core_is_called_once`、`test_record_is_append_only_for_any_connection`、`test_tampered_stored_request_hash_is_not_verified` |
| 18 | P0 | 失敗不會變成功 | 必要保障、驗證或 Core 呼叫失敗時，不會產生成功狀態或越權副作用；允許的降級要在契約裡列明 | 議會 E 條；EIA `external_intelligence_closure.py:45, 1529-1549` | `src/cairnwork/notary.py` `_call_core`（Core 例外或格式錯誤一律記錄為未驗證） | `test:tests/test_notary.py::test_core_exception_is_recorded_and_not_verified`、`test_malformed_or_error_responses_are_not_verified` |
| 19 | P0 | 推送前再驗一次 | 只能有一個 commit、parent 是 `main_sha`、只新增或修改 allowed_files 裡的一般檔案 | EIA `eia_nightly.py:1856-1962` | `src/cairnwork/workspace.py` `collect_candidate` | `test:tests/test_workspace.py::test_two_commits_are_rejected`、`test_replace_refs_cannot_disguise_the_candidate`、`test_any_difference_between_clone_and_candidate_is_rejected`、`test_no_commit_is_rejected` |
| 20 | P0 | 有 TTL 的 Core binding | binding 固定來源 commit、tree、workspace、授權；有 `valid_until`；第一個副作用之前重新驗證 | EIA `external_intelligence_core_binding.py:552-666, 785-881` | 單機上不做 TTL（#63，2026-10-25）：舊持有者由單機 fence 擋住，即 flock 執行鎖（`runlock.py`）＋ ledger 在同一筆 `BEGIN IMMEDIATE` 交易內的狀態比對（`ownership.py` `set_status` 的 `expected_from`、TRANSITIONS、終態不可改；DISPATCHED 不能直接 CANCELLED）＋接手標記（`unswept.py`、`takeover.py`，沒確認清乾淨就拒絕 SUPERSEDED）。「第一個副作用之前重新驗證」由現有檢查負責：每次 attempt 前重驗 Issue 信任（`pipeline.py` `before_attempt`，`TRUST_CHANGED_BEFORE_DISPATCH`）、開 PR 前確認 base 在 main 上（`require_on_main`）、push 前比對 notary 綁定（`RECEIPT_BINDING_MISMATCH`）。`valid_until`／epoch 只在出現多主機，或有已證實「沒有它就出錯」的缺口時才加 | `test:tests/test_recovery.py::test_recovery_refuses_while_a_run_holds_the_lock`、`tests/test_takeover_fence.py::test_a_dispatched_task_is_never_cancelled_marked_or_not`、`tests/test_issue_trust_recheck.py`、`tests/test_issue_receipt_binding.py` |
| 21 | P0 | 重啟恢復 | 副作用進行中當掉時，變成 `RECONCILIATION_REQUIRED` 並在 journal 記下候選 commit；重啟後先對帳再繼續；恢復依 #7 歸屬紀錄路由 | EIA `external_intelligence_automation.py:1576-1589` | `src/cairnwork/recovery.py`、`journal.py`、`runlock.py`（不自動重跑；只有 Core 對 journal 記下的候選判定 verified 才補成 COMPLETED） | `test:tests/test_recovery.py`（真的 kill -9 每一個時間點） |
| 22 | P0 | 取消 | worker 還活著就拒絕取消；否則記錄 `CANCELLED` 並清理；取消依 #7 歸屬紀錄路由 | `self_hosted_task_service.py:4035-4053` | `src/cairnwork/intake.py` `Intake.cancel`（只有 BOUND 能取消，compare-and-set；DISPATCHED 拒絕；任務不屬於 Cairnwork 的 owner 回 `OWNER_MISMATCH`，#52 已關） | `test:tests/test_intake.py::test_a_task_not_started_can_be_cancelled_and_is_then_never_run`、`test_cancel_loses_to_a_runner_that_dispatched_first`、`test_cancel_refuses_a_task_another_owner_holds_and_leaves_it_bound` |
| 23 | P0 | 共享資源租約 | worktree、帳號等共享資源要有租約和 TTL，到期自動釋放；程序重啟後舊的持有者不能繼續寫入（議會 F 條，新規定） | 參考：`agy_account_pool.py:91-119` 只有 flock 租約與 `release()`；**Nexus-new 沒有 TTL 與舊持有者隔離**，這兩項是新規定 | 單機 fence（#63，2026-10-25）：flock 租約，持有者死亡由 kernel 釋放（`runlock.py`；`verifier_account.exclusive()` 等待有上限，逾時 `RESOURCE_LEASE_TIMEOUT`，#62 已關）＋同一筆交易內的狀態比對（`ownership.py`）＋接手標記：attempt 的程序沒確認消失前任務不能被接手（`unswept.py`、`takeover.py`；recovery、worker 帳號的 `WORKER_SWEEP_UNCLEAN`、agy 自己那輪掃描（帶派工前的開機標記，比它早的隱藏程序不算；owner 帳號，或設了 `agy_run_as_user` 時記在 worker 帳號）掃不乾淨都會標記；中斷（Ctrl-C）不被這個標記蓋掉，任務留在 DISPATCHED 由 recovery 掃）。重啟後的舊持有者寫不到新任務：新 attempt 用新 task id，終態不可再轉。TTL 與 epoch 租約（原 23b）只在多主機，或有已證實的缺口時才做。外部副作用（git push、PR）不能用 fence 擋，只在 settle 這一步、`issues.lock` 單一寫入者下做；push 與開 PR 之間當機，下一輪推同一個 commit、只開一個 PR | `test:tests/test_recovery.py::test_recovery_refuses_while_a_run_holds_the_lock`、`tests/test_verifier_account_lock.py::test_second_request_times_out_while_holder_lives`、`tests/test_takeover_fence.py`、`tests/test_recovery_windows.py::test_a_survivor_of_an_unswept_crash_blocks_the_takeover_until_it_is_swept`、`tests/test_agy_owner_sweep.py`、`tests/test_issue_settle_crash.py::test_a_crash_between_push_and_pr_opens_exactly_one_pr`、`test_a_hook_skipped_by_an_error_stays_owed` |
| 24 | P1 | PR 內文只放驗證過的欄位 | PR 內文與 coord 訊息只放經過格式驗證的欄位（`issue_publish.py` `pr_body`／`provenance_lines`）；寫 GitHub 一律用 bot 身分（Nexus-new 靠安裝設定，不在這段程式裡）。`--gh` 檔名檢查只防設定錯誤，不是身分驗證（任何叫 nexus-agent-gh 的檔都過）；真正的身分探測見 #138 | EIA `eia_nightly.py:533-547` | `src/cairnwork/issue_publish.py` `pr_body`／`provenance_lines`／`require_bot_gh`（#58、#138 已關）；PR 內文只含 Issue 號、task id、驗證過的 attempt 與 commit（`issue_runner.py` `_open_pr`） | `test:tests/test_issue_runner.py::test_a_strange_attempt_id_is_never_pushed`、`tests/test_issue_publish.py::test_a_draft_pr_body_has_only_validated_fields`、`test_a_wrapper_that_resolves_to_a_personal_user_is_refused` |
| 25 | P0 | 完成上限 | Cairnwork 自己不合併；worker 沒有核准、整合、推 main 的權限 | EIA `eia_nightly.py:377-428` | 結構上沒有 merge／approve 呼叫，`draft_pr` 固定 `--draft --base main`，只推 `cairnwork/<issue>-<attempt>`（`issue_runner.py`）；測試已鎖住（#56 已關）；worker 與擁有者同帳號的缺口（#19 已關閉）見 `ISSUE_INTAKE.md`「預設隔離範圍」 | `test:tests/test_completion_ceiling.py`（`test_no_source_file_can_merge_approve_or_enable_auto_merge`、`test_a_full_round_opens_exactly_one_draft_pr_against_main`、`test_a_full_round_pushes_one_cairnwork_branch_and_never_main`） |

## 已知取捨：repo 自帶 pytest hook 實作的專案（#821，PR-1）

候選修正若新增、修改或刪除 repo 自己 `src/` 裡**定義 pytest hook 的檔案**（例如專案內的 pytest 外掛，經受保護 conftest 的 `pytest_plugins` 載入，而且外掛裡有良性 hook），會在跑 pytest 之前被拒：`VERIFIER_TAMPER_API`，原因碼為 `pytest_hook_impl`（新增行含 hook 實作）或 `hook_file_touched`（改動檔在 base 或 head 版本綁定了 pytest／pluggy 已知的 hook 名稱，或含與 hook 名完全相等的字串）。在 main 上同樣的候選原本是 VERIFIED。

為什麼接受：靜態掃描無法從形狀分辨良性 hook 與竄改判定的 hook（兩者都是 hook 實作），只要放行就會留下「候選改外掛檔就能讓錯的修正得到 CORE_VERIFIED」的漏洞；改採例外清單等於回到被判 NO-GO 的設計。代價是修 pytest 外掛專案本身的任務得不到 VERIFIED，這類任務應由人處理。這不是安全邊界（同程序程式碼仍可繞過），只是拉高門檻；執行時歸屬稽核見後續 PR。不受影響的是「使用」外掛的專案：外掛來自已安裝套件、或 repo 內的外掛檔沒被候選碰到且候選不新增 hook 名。

`hook_file_touched` 用驗證者自己的 Python 解析改動檔（一個批次子程序，`-I -S -B`，不信任掃描程序自己的 Python）。只有「一般語法錯誤」（非編碼）的檔案不算命中，只寫一行 log（`unparseable_by_verifier`，路徑用 %r，兩邊都解析失敗只記一次），不寫進候選紀錄；遞迴／記憶體錯誤、壞編碼、逾時、程序失敗或輸出格式不符一律 `scan_budget`（拒絕）。測試：`test:tests/test_tamper_scan_verifier_parse.py`。

## 已知取捨：正當地子類別化 SourceLoader 或使用 codeop 的候選會被拒（#821，#848 第 3 輪）

文字規則 `CODE_FORGE` 擋任何提到標準庫「由原始碼產生 code object」的包裝器（`source_to_code`、`codeop`）的行，所以候選若正當地子類別化 `SourceLoader`、或使用 `codeop`，會被拒（`code_object_forge`）。實測：28,650 個良性檔案中被擋 50 行、22 個檔，全部是標準庫或 vendored 的 loader／code 模組；SWE-bench Verified 500 個 gold patch 的新增行裡出現這兩個字的是 0。這是刻意的取捨（誤擋面小，放行則留下以標準庫包裝器造出 code object 的路），本次不改規則。

照實鎖定的測試：`test:tests/test_tamper_scan_plugin_sandbox.py::test_a_benign_hook_defined_in_a_library_file_is_refused_a_known_trade_off`（真 Seatbelt）；通過的對照是同檔的 `test_an_untouched_plugin_with_hooks_and_fixtures_passes_with_a_real_fix`。

## 已知取捨：區塊裡的測試、非 unittest 的 TestCase 一改就拒（#925）

延後測試的 AST 讀取（`src/cairnwork/deferred_nodes.py`）只讀頂層的 `test*` 函式和頂層測試類別裡的 `test*` 方法。pytest 會收集、但這裡讀不到的測試，`hidden_tests` 都算進去，包括：

- 寫在區塊裡的測試，例如版本檢查 `if sys.version_info >= ...:` 底下的 `def test_*`，以及 `try`、`with` 或迴圈裡的測試；
- 用其他方式綁定的 `test*`／`Test*` 名字；
- 相對匯入的 `TestCase`，或頂層模組名稱和測試 commit 樹裡（整棵樹、任何深度）某個頂層模組名（算法見下一條的例外）相同的 `TestCase`。`Test*` 是 pytest 的類別名稱規則，這類 `TestCase` 可能帶有測試，也可能遮蔽 `unittest`（prepend 模式或 `pythonpath` 可能把任何目錄放到 `sys.path` 最前面）。這裡不重現 `sys.path`，只看名稱，也不讀那個檔裡有沒有測試。樹裡沒有同名路徑、同一個測試檔裡 `TestCase` 沒有其他綁定（見下一條）時，`unittest`、`django.test` 這類框架 `TestCase` 照常放行。誤拒的代價：repo 裡剛好有 `django/`、`unittest.py` 之類同名路徑時，新增這種匯入的測試 commit 會被拒（失敗關閉）。
- 例外（cw#2223）：絕對匯入、頂層模組名稱不在樹裡、且用原名綁定的 `fastapi.testclient`／`starlette.testclient` 的 `TestClient`，以及 `pytest`／`_pytest.reports` 的 `TestReport`，不算（樹裡的 `.py`、`.pyc`、`.so` 檔、無副檔名項目（符號連結）與目錄名都算頂層模組名）。遮蔽只看匯入句裡的頂層名稱，所以樹裡的 `starlette` 不算遮蔽 `fastapi.testclient`。同一個測試檔任何位置（頂層、區塊、函式或類別內）對該名稱另有綁定時，匯入的 `TestClient`／`TestReport`／`TestCase` 不豁免：`class`、`def`、指派與其他寫入（含只有型別標註、`del`）、`global`、`except ... as`、`match` 捕捉、以別名或從非豁免來源匯入到這個名稱；有星號匯入時三個名稱都不豁免。例外：檔內沒有 `TestCase` 的本名匯入時，從豁免來源以別名匯入成 `TestCase`（例如 `TransactionTestCase as TestCase`）照舊放行。執行期對模組屬性或 `sys.modules` 的改寫，靜態讀取看不到；#974 的收集比對（deferred_collected）比的是節點 id，只涵蓋 base 沒有收集到的 id。這些類別自己定義 `__init__`，pytest 不會收集。其他匯入的 `Test*` 名字（包括 repo 自己的類別）照算，因為不讀被匯入的模組。

測試 commit 只要新增或改動這類測試就會被拒（`DEFERRED_TESTS_UNREADABLE`），即使同一個檔案裡另有看得見的新測試也一樣。拒絕訊息點名這些形狀，並告訴作者把測試移到頂層的 `def test_*` 或頂層 `Test*` 類別（#1564）；錯誤碼不變，讀不到都是解析限制，沒有權限分支。

為什麼接受：放行的話，target 只點名看得見的測試，區塊裡那個錯誤修正過不了的測試根本不會跑，錯的候選會得到 VERIFIED（#925 實測）。代價是真的要改版本檢查區塊裡測試的任務得不到 VERIFIED，要把測試移到頂層，或交給人處理。base 上沒動過的區塊測試不受影響。

照實鎖定的測試：`test:tests/test_hidden_deferred_tests.py::test_a_changed_hidden_test_is_refused_beside_a_visible_one`（`version-block`、`if-block`、`testcase-elsewhere` 等）、`test_verify_refuses_a_hidden_test_a_wrong_fix_would_fail` 與 `test_verify_refuses_a_test_case_imported_from_a_base_helper`（真 Seatbelt）、`test_a_test_case_from_a_module_the_tree_holds_is_hidden`（根目錄 `testing_helpers/` 等）、`test_a_test_case_name_the_test_commit_can_shadow_is_not_trusted`。沒動過的對照：`test_an_unchanged_hidden_test_a_local_def_and_literals_refuse_nothing`。

pytest 實際收集的集合也會對照（#974）：在 sandbox 裡對 base 與測試 commit 各跑一次 `--collect-only`（和每次驗證同一個 sandbox、ini 與 guard），測試 commit 的 Python 檔裡，只在測試 commit 被收集到、而 `new_tests` 沒回傳的新測試 id（參數化後綴去掉），一律拒絕（`DEFERRED_TESTS_UNREADABLE`），即使旁邊有看得見的新測試。這補上名稱與 AST 讀不到的形狀：別名、屬性或下標取得的 unittest 基底類別、預設的 `runTest`、由 base 設定開啟的 doctest 收集。這個檢查只會多拒、不會放行；某個檔的 collector 出錯，該檔維持原本的靜態規則；測試 commit 的 collect-only 沒有可用紀錄（逾時、崩潰、沒有報告）時，若在 base 探測收集（改動檔在 base 上的版本，全是新檔則取 base 的一個測試檔）能正常讀到，就拒絕（`DEFERRED_TESTS_COLLECT_FAILED`），避免候選靠讓這次收集失敗關掉檢查；探測也讀不到（例如表中外掛載入失敗，整個執行環境壞了）時維持原判，由 base 執行回報 UNCOMPARABLE（#804）；base 收集讀不到時，舊 id 不明，維持靜態規則。誤拒面：只有測試 commit 那次收集本身逾時或崩潰，重跑任務即可。拒絕原因只放數量與固定字，不放 node id。收據接收端仍用靜態方式重算、不跑 pytest，所以產生端更嚴、接收端不變。已知限制：同一個 id 底下只改了內容的測試，id 不變，仍由 AST 比對判斷；改動的 Python 檔超過 50 個時分批收集（每批 50 個）。這次收集不帶 `--collect-only`（#1671）：引數和真實執行相同，交接給子程序的位元組也相同——子程序不持有任何「收集完就停」的位元，名稱、環境、檔案描述符、引數、目錄形狀都和真實執行一樣（nonce 管線內容固定是 32 個十六進位字元、`CAIRNWORK_GUARD_FDS` 固定三個編號、帳號路徑的環境值同樣長度；每次驗證的目錄名只含 attempt id、固定標籤與隨機數，不含 run id，所以 cwd、HOME、TMPDIR 也看不出是哪一種；Core 那次的 `private/.evidence` 標記要等子程序結束後才建立，所以 `Path(HOME).parents[1]` 旁邊的目錄形狀在執行中也一樣）。停下的決定只在父程序：guard 在收集回傳（沒有例外）的當下，不論哪種執行都會把一份「收集紀錄」（同樣的欄位加 `"stage": "collected"`、沒有 outcomes，`exitstatus` 照 pytest 自己會用的規則：有收集錯誤 2（帶 `--continue-on-collection-errors` 則 1）、沒有項目 5、否則 0）寫到另一個目的地（擁有者路徑是第三個匿名檔，帳號路徑是報告旁的 `.collected` 檔，O_EXCL 與 O_NOFOLLOW）；只有靜默收集那次的父程序在每次輪詢（5 毫秒）讀它，讀到 nonce 相符的完整紀錄就只結束這次執行自己的 process group（帳號路徑再 reap；被提早結束的主程序不算 survivor，其他殘留仍算），並且只用第一次讀到的那份紀錄建 verdict（不看最終紀錄、不看被殺的程序的結束碼；有收集錯誤時結束碼是紀錄裡的 2，與 collect-only 一樣）。最終紀錄不變、沒有 `stage`；`parse_verdict` 對一般讀取拒絕任何帶 `stage` 的紀錄，收集讀取只收 `stage == "collected"` 且 outcomes 為空的紀錄，所以真實執行被殺在收集之後也不會看起來有紀錄。失敗方向：讀不到、逾時、子程序收集到一半就退出（`os._exit`）、子程序不退出、紀錄格式不對、nonce 不符、真實執行讀到 stage 紀錄，一律是不可用（`collect-not-recorded`、`collect-not-run` 或 `collect-ran-tests`，進 `DEFERRED_TESTS_COLLECT_FAILED`），不會通過；靜默收集那次沒有被結束而把測試跑完時，`observation.passed` 也不會是真（收集執行從不算通過）。所以只在看到 collect-only 時才不同的寫法（類別屬性依程序引數決定、只在那時才模組層 skip）在這裡照真實執行的樣子被收集，旁邊有看得見的新測試也會被拒（`DEFERRED_TESTS_UNREADABLE`）。成本和原本一樣：每個 commit 一次收集。剩餘限制：（1）這次收集的目標是整個檔案，真實執行的目標可能是 node id，從引數的目標形狀分辨兩者的寫法仍能不同；（2）同程序內偽造報告通道：掃描檔案描述符、或透過 frame 走到 guard 的 reporter 物件的程式，可以寫一份 nonce 相符的收集紀錄；帳號路徑上 nonce 與報告路徑還在程序起始的環境裡，測試模組可以先建立 `<報告路徑>.collected`，guard 的 O_EXCL 寫入失敗（例外被吞掉），父程序就收下那份偽造的紀錄（和既有「讀到 nonce 就能偽造最終紀錄」同一類，是部分緩解，不是邊界；`gc.get_objects` 等走訪已被稽核 hook 拒絕）；（3）收集回傳到父程序結束 group 之間約幾毫秒內，頭幾個測試可能已經開始執行（它們的結果從不被讀；若改動了 checkout 則照一般規則使這次收集不可用）；（4）帳號路徑的 survivor 數是 reap 的數量減去被提早結束的主程序一個，這一步在沒有驗證帳號的主機上只有單元測試；帳號的 pytest 若剛好在 `_running(pid)` 檢查和 `reap()` 之間退出，會少算一個真正的殘留（視窗只有微秒；下一次執行的前置檢查仍會拒絕還有程序的帳號，所以不會因此通過）；（5）`p2p_collect` 與 base 的 fixture 名稱收集仍是 collect-only（另有追蹤 Issue）。照實鎖定的測試：`test:tests/test_deferred_collected_974.py::test_a_new_collected_test_the_reader_cannot_see_is_refused`（真 Seatbelt，四種形狀）與 `test_the_same_move_written_where_the_reader_sees_it_completes`（對照組）；#1671：`tests/test_deferred_collected_1671.py::test_a_test_that_hides_only_under_collect_only_is_refused`（真 Seatbelt，兩種形狀）與 `test_the_same_moves_written_plainly_complete`（對照組）；審查 #1698 的性質測試 `tests/test_collect_indistinguishable_1671.py::test_the_quiet_collect_run_and_a_real_run_show_the_code_under_test_the_same_surfaces`（真 Seatbelt：探針測試把 plugin manager、closure 與預設值、模組變數、環境、描述符、引數、路徑、執行緒的正規化觀察值當參數化 id 帶回來，靜默收集與真實執行兩次的 id 集合必須相等）、它的七個靈敏度對照（故意洩漏的 guard 變體與帶 run id 的目錄名，集合必須不同）、把 Core 形狀的真實執行（attempt id、`<attempt>-v`、保留 log）放進比較並觀察 private 目錄形狀的對照（`.evidence` 標記先於執行建立時集合必須不同），與失敗方向各測試，以及 `tests/test_collect_stop_1671.py`（交接位元組、收集紀錄、父程序的停止監看、帳號路徑）。

標記也算測試的一部分（#968、#979）：一個測試的指紋除了函式本身和它自己的裝飾器，還包含它所屬類別與同檔每個父類別（沿 MRO）去掉 `test*` 方法後的整個類別（裝飾器、基底、類別關鍵字與 metaclass、`pytestmark`、類別屬性、旗標、helper 與 setup 方法、`__init_subclass__`），以及模組層每一個 import 時會執行、或 pytest 對每個測試都會跑的敘述，整句算進去（依構造，#979 第 3 輪）：除了 import、測試本身（`test*` 函式、`Test*`／TestCase 類別）和沒有裝飾器的一般函式以外的全部。包括 `pytestmark`、`TestX.pytestmark = ...`、`setattr`、`pytestmark.append(...)`、常數與旗標；每個不是測試的類別（類別本體在 import 時執行）；每個有裝飾器的函式（fixture、任何別名寫的 `autouse`）；預設值或註記會呼叫東西的函式；pytest 自己會呼叫的函式（xunit setup／teardown、`pytest_*` hook）。再加上這些敘述和測試裝飾器讀到的模組層 import、一般函式和類別（遞迴追，類別不含它的 `test*` 方法；所以換了 import 來源也算改動）。所以檔案裡任何一處能改變標記、skip 條件或 fixture 的寫法，都會讓它可能套到的每個測試算改動，要被點名或整檔點名，否則 `DEFERRED_TESTS_NOT_TARGETED`（訊息寫明改了模組層或類別本體要點名整個檔案）。整檔點名也不是萬用解：檔案裡在這台主機上會 skip 的測試，整檔點名也跑不到，所以這種改動照樣過不了（`DEFERRED_TESTS_NOT_RUN`）。代價（過度近似，整合負責人選的方向）：改了模組層任何常數、旗標、賦值、fixture 或不是測試的類別（例如為新測試加一個 `DATA = [...]` 或一個新 fixture），同檔每個測試都算改動，target 要整檔點名。改了類別裡的 helper 或 setup 方法，那個類別（和子類別）每個測試都算改動。只給新測試本體用的 import 和沒有裝飾器的一般 helper 不算。pytest 不收集的類別（有 `__init__`／`__new__`）只帶自己的裝飾器，避免只加一個 `filterwarnings` 就整個提交被拒。沒讀的（已知限制）：從別的模組繼承的測試（`class TestY(helpers.TestCase)`、`from helpers import Base`）、別的模組裡的內容（匯入的標記、star import 帶進來的 `pytestmark`）、別的檔案（conftest）裡的 fixture、執行時才設定的標記、conftest hook 加的標記、測試本體呼叫的一般 helper 在執行時 `pytest.skip()`（#985），以及 #983 列的同檔形狀（巢狀類別、有 `__init__` 的 TestCase）。照實鎖定的測試：`test_removing_a_base_class_mark_changes_each_inherited_copy`、`test_a_mark_reached_from_outside_the_test_changes_it`、`test_a_fingerprint_does_not_grow_with_the_file`、`test_verify_refuses_an_unrun_copy_of_a_test_whose_base_class_skip_was_removed`（真 Seatbelt）。

## 已知取捨：conftest 能載入的測試 commit 檔案一律拒（#924）

conftest 匯入的模組在每個測試之前執行，可以改掉 runner 回報的結果，而 base 的每個結果都不變，差異探測看不出來。所以只要測試 commit 樹裡任何一個 conftest（有改沒改都算）的匯入可能載入測試 commit 新增或改動的檔案，就拒絕（`TEST_COMMIT_CONFTEST_STATIC`，`src/cairnwork/conftest_reach.py`）。在 producer、pipeline judge 和 full 接收端都會跑，接收端查全部 test paths（#952）。

- 比對用名稱：每個模組檔（`.py`，以及 `.so`、`.pyd`、`.pyc`，取第一個點之前當名字）以路徑尾段任意長度建索引，所以不論哪個目錄在 `sys.path` 上都對得到。相對匯入從匯入檔所在的目錄解析，同樣比對這四種模組檔（#976）。
- 壓縮檔（`.zip`、`.egg`、`.whl`、`.pyz`）要先把它自己的路徑放進 `sys.path` 才能從裡面載入，import 寫的名字看不出來。直接寫法會拒：conftest 或根目錄 pytest 設定檔的原文出現那個壓縮檔的檔名。其餘（執行時組出的路徑、經由沒改動的 helper）是已知殘留，追蹤在 #967。不全拒的理由：解壓、打包類 repo 常用壓縮檔當測試資料。
- 解析不了的未改動檔（例如 `examples/` 下的 Python 2 conftest）不會因此拒整個 repo，改把原文裡每個點號識別字當成匯入。

誤拒的代價（失敗關閉）：測試目錄下的資料檔剛好和某個 conftest 匯入的模組同名（例如 conftest 匯入 `calc`，測試 commit 新增 `tests/data/sample/calc.py`）。沒蓋到的：執行時才組出的模組名；只被 base 測試檔匯入的改動模組（#951）。

照實鎖定的測試：`tests/test_conftest_reach.py`（各種匯入寫法、原生擴充、名稱索引），`tests/test_deferred_conftest.py` 的全流程真 Seatbelt 情境、`test_a_changed_archive_a_conftest_or_the_configuration_names_is_refused`、`test_an_unchanged_conftest_that_does_not_parse_is_read_by_its_names`。

殘餘（#951，已量測，未實作）：只被 base 測試檔（不是 conftest）匯入、而測試 commit 改動的模組，不在 conftest 檢查範圍內，也算「未擋」。類別：錯誤接受，要測試作者自己的程式。照實鎖定現行行為：`tests/test_deferred_base_test_import_951.py`（現行結果 COMPLETED；`xfail(strict=True)` 的孿生測試在規則上線那天會翻成失敗，提醒移除）。

量測（`scripts/measure_base_test_imports.py`，唯讀，各取固定 ref（origin/main 量測當時的 sha，表內列出）往回近 300 個含測試檔變更的 commit，2026-11-16；用 `git grep` 看 parent 的 import，只認完整匯入路徑（`import a.b.c`／`from a.b.c import`，tests/ 與 src/ 前綴另算一次），`from pkg import x` 沒算，改名算成刪舊路徑＋新增新路徑，所以舊路徑仍計入，是下限）：

| repo | 固定 ref（sha） | 可取樣 commit 數（取前 300） | 同 commit 改了非測試模組且被 base 測試檔匯入 | 其中位於 tests/ 的共用 helper | 純測試 commit | 純測試 commit 中改了被匯入模組 |
| --- | --- | --- | --- | --- | --- | --- |
| cairnwork | origin/main c3bd3707 | 579 | 227/300（75.7%） | 11（3.7%） | 35 | 0 |
| Nexus-new | origin/main 3c6c8de9 | 3986 | 201/300（67.0%） | 2（0.7%） | 20 | 0 |

（量測未涵蓋的類別，只列類別：相對匯入 `from . import x`、`importlib` 等執行時動態匯入，皆未計入，屬下限。）每個 commit 改了幾個非測試模組都全部檢查（已拿掉原本每 commit 只看前 25 個的上限，數字沒變）。取樣只取前 300，「可取樣」欄顯示被截掉多少；截掉的部分不在上表。

限制：樣本是 repo 自己的開發 commit（原始碼與測試一起改），不是任務的測試 commit；純測試 commit 只有 54 個。tests/ 外模組的高比例反映的是「原始碼和測試一起改」，在任務的測試 commit 裡本來就不該出現。
建議（本張不實作）：不做「變更任何被 base 測試匯入的模組就拒」的全拒規則（誤拒共用 helper 更新）。若要收緊，只加一條針對 tests/ 外模組的規則：測試 commit 不得改 tests/ 以外、被 base 測試檔匯入的 `.py`（任務的測試 commit 本來只該動測試樹），tests/ 內 helper 維持現狀接受。上線前先用真實任務測試 commit 量誤拒率。

## 已知取捨：import 時其他動態寫入測試命名空間不擋（#1007，接 #994）

延後測試的 AST 讀取（`src/cairnwork/deferred_attached.py`）只認得能靜態讀出的寫入形式（#994）。剩下讀不到的寫入，按類別列出，處置都是「不擋、列為已知限制」：

- 透過別的名字取得的 `setattr` 類呼叫（呼叫者的名字無法回溯到內建）；
- 以字串形式執行的程式碼；
- 其他模組的程式在 import 時替測試命名空間加測試（匯入的類別裝飾器、metaclass、基底，或 import 時被呼叫的匯入函式；見 #968 (b)）；
- 只為副作用而 import、之後不再使用的模組。

為什麼不做失敗關閉：#1007 要求先量測誤拒。量測（2026-11-16，Nexus-new 與 cairnwork 的 2441 個 `test_*.py`，import 時才執行的位置）：含「呼叫者不是名字或屬性」或字串執行／動態取屬性類呼叫的檔案 33 個（1.35%）；含任何非內建、非同檔、非 pytest 的 import 時呼叫的檔案 700 個（28.7%）。前者不是 0，後者過半以上會是日常寫法，兩者擋下都會誤拒真實測試檔（含只改一行測試的 commit），所以這一輪不新增拒絕。只收緊的原則不變：main 已擋的形式一個都不放。

代價：這幾類形式新增的測試，target 只點名看得見的測試時，可能得到 VERIFIED。需要更窄的規則並重新量測，才能改成擋。

照實鎖定的測試：`tests/test_attached_deferred_tests.py::test_an_import_time_call_the_reader_cannot_classify_is_the_known_limit`（只釘類別，不含可重現寫法），以及同檔 `test_an_imported_class_decorator_is_the_known_limit`。

## 不帶過去的

依 Nexus-new 的缺陷分流，以下判定為死碼、沒有負責人或只是操作 CLI，不列入：RULE-004、RULE-199、RULE-219、RULE-220、RULE-252。

## 還沒決定的

- verifier 的 sandbox：已用 macOS Seatbelt 封裝，預設全部拒絕，禁止連網，只能讀系統、Python 和 checkout，只能寫 checkout 和這次執行的目錄。缺少 sandbox-exec 時直接判失敗。每一種攻擊都有見證測試（`tests/test_sandbox.py`），macOS CI 一定會實際執行，不能跳過。**還沒解決的**：
  - **觀察者與判決邊界（#1039）**：今天是同程序 `report_guard` 紀錄，加上獨立 Core 判決；保護等級為 `same_process_only`。紀錄涵蓋收集到的測試、各測試結果、失敗種類與 pytest 結束狀態，並由執行結束碼和 Core 判決共同決定是否 VERIFIED。這是分層證據，不宣稱判決不可偽造。
    | 類別 | 今天的處置 |
    | --- | --- |
    | 改寫 junit；提早結束但沒有可信紀錄；事後改 checkout；ini、plugin 自動載入與 conftest 上溯 | 由 report guard、結束碼／checkout 比對及固定 pytest 設定拒絕或失敗關閉 |
    | pycache／位元碼改道；網路與憑證存取 | 由執行期 bytecode hook、事後掃描及 Seatbelt／專屬帳號限制 |
    | 取得 nonce 後偽造相符紀錄；改寫 reporter、報告物件或編碼器；候選 import 時執行；動態改 pytest 狀態的同族變體 | 同程序沒有獨立秘密；逐項涵蓋有限，不能當成判決邊界 |
    | #845 第二觀察者 | 只累積影子資料，沒有裁決權，也不直接拒絕候選 |
    不再新增逐字樣 `tamper_scan` 規則。殘餘類別的判決見證（只釘判決不是 VERIFIED，不區分哪一層拒絕）見 `tests/test_verifier_residual_classes_1039.py`；設計與範圍見 Issue #1039。
  - 候選程式碼和 pytest 在同一個程序裡，仍然可以偽造報告。判決已經不再讀候選可寫的
    `junit.xml`，改由受信任的 pytest plugin 在 `sessionfinish` 寫一份帶 nonce 的紀錄
    （`src/cairnwork/report_guard.py`，PR #21，保留行為 #14），這擋掉了「讀 argv 的 junit 路徑寫假檔」這條，但
    **是部分緩解，不是邊界**：候選讀得到執行環境裡的 nonce，仍可以寫一份相符的紀錄再結束。
    對「跑任意候選碼、看測試過不過」這個模型，in-process 的候選沒有拿不到的秘密，容器也只隔離
    主機（容器內仍可偽造），所以**技術上無法讓判決不可偽造**。因此 verifier 的通過是**證據，
    不是完成的證明**。
  - sandbox 裡的程式可以用 sysctl `KERN_PROCARGS2` 讀到同一個使用者底下其他程序的參數和環境變數，裡面可能有 token。Seatbelt 規則擋不住。**已用專屬帳號解決（Issue #9）**：傳入 `VerifierAccount` 時，verifier 以 `cairnwork-verifier` 身分執行，macOS 不允許跨使用者讀取這些參數，見證測試在 `tests/test_verifier_account.py`。沒有傳入帳號時（例如 Linux）缺口仍在，所以 verifier 的 log 一律不交給 worker 或模型。
  - 自己開新 session、又清掉環境變數的子程序：帳號模式下，執行結束後會以該帳號執行 `kill -9 -1` 清掉它的所有程序，有任何殘留就判失敗；沒有帳號時仍然躲得過清除。帳號模式一次只能跑一個 verifier（獨占鎖）。每次開跑前，也會先確認該帳號底下沒有任何程序。
  - 專屬帳號保護的是擁有者不被 verifier 讀取，反方向不成立：sudoers 允許擁有者以該帳號執行任意 profile 的 sandbox-exec，所以任何以擁有者身分執行的程序，都能以該帳號執行程式碼。該帳號本身沒有任何特權，不能用來提升權限。
  - base 的失敗算不算環境錯誤（#775、#854）：判成環境錯誤、不算 teeth 的條件有兩種：(1) 最外層例外是 `OSError`；(2) 例外樹裡（exception group 的成員、`__cause__`、沒被壓掉的 `__context__`）有 errno 為 EACCES、EPERM、EROFS 或 ENETUNREACH 的 `OSError`，或任何 errno 的 `socket.gaierror`（主機名稱查詢失敗，errno 是 EAI_* 值，#932）。各 backend 實際回哪個 errno，由 `tests/test_denial_errno_sandbox.py` 釘住。**還擋不到的**：
    - Linux bwrap 在 private `/tmp` 裡讀或寫不到的路徑回 ENOENT，和檔案真的不存在分不出來，所以包在裡面的時候仍算 teeth。bwrap 的網路命名空間有自己的 loopback：連本機回 ECONNREFUSED，沒有被擋，也不算環境；連外才是 ENETUNREACH（#882 CI 實測）。
    - 程式接住拒絕後轉成一般值（例如 `except OSError: return None`），或用 `os.access` 這類不丟例外的檢查。兩個 backend 都看不出來。
    - 程式用 `raise ... from None` 包起來時，原本的例外被壓掉，例外樹裡看不到，仍算 teeth（#932 也一樣）。
    - 反方向：誠實的 bug 如果自己把真的 `PermissionError` 包起來，會從 teeth 變成 UNCOMPARABLE。這是罕見的誤擋，量測見 #854 的 PR。同樣地，誠實的測試如果模擬主機名稱查詢失敗（自己丟出 `socket.gaierror` 再包起來），也會被判成 UNCOMPARABLE（#932）。
  - Seatbelt 只能用在 macOS，不是可以移植的正式 sandbox。
  - Linux bwrap 後端（P2，`src/cairnwork_sandbox/bwrap.py`）：用「唯讀綁定根 + 具名遮蔽憑證」——整個根目錄唯讀綁定、只有寫入根可寫，所有 namespace 都隔離（無網路），丟掉全部 capability，禁止巢狀 user namespace；`/run`、`/tmp`、`/var/tmp`（以及獨立目錄時的 `/var/run`）每次執行都是私有、空的 tmpfs，最後改成唯讀，只放回解析後仍在樹內的頂層 symlink（以檢查過的標準路徑重建；NixOS 的 `/run/current-system` 不放回，見 #469），以及 `/etc` 指到 `/run`、`/var/run` 內一般檔的頂層 symlink（如 `/etc/resolv.conf`；指到 `/tmp` 的不放回，那裡的檔案任何本機使用者都能換掉），以及這次執行自己在 `/tmp` 或 `/var/tmp` 底下的讀寫根（讀根唯讀、只放回建 policy 時已存在的；寫根可寫，`--remount-ro` 不遞迴）；整棵樹本身或 `/run`、`/var/run` 內的讀寫根、包住私有樹的寫入根、真實路徑互相重疊的私有樹（如 `/tmp` 連到 `/run`）一律拒絕；除了上述讀寫根，執行內看不到主機 `/tmp`、`/var/tmp` 的檔案（#391、#471，`bwrap_private.py`）。完整說法：Linux 執行內（擁有者或專屬帳號模式）連不到主機在 `/run`、`/var/run`、`/tmp`、`/var/tmp` 底下的 pathname socket（含執行中才建立的），只有兩個例外：(1) 這次執行自己在 `/tmp` 或 `/var/tmp` 底下的讀寫根（呼叫端選的，原樣放回：工作與 private 目錄、直譯器的 prefix；Cairnwork 把執行放在必填的 `--state` 目錄，只有測試放在 pytest 的 `/tmp`）；(2) `/etc` 頂層 symlink 指到的 `/run`、`/var/run` 內一般檔，它的擁有者可在檢查與掛載之間換成 socket。這不是說 Linux 執行沒有任何主機 IPC 通道；`/var/lib`、`/srv`、`/opt`、家目錄仍開著（#471；`/var/tmp` 自步驟 2b 起是私有樹）。另外，具名憑證目錄（`~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.config`、`~/.docker`、`~/.kube`、`~/.claude`、`~/.codex`、`~/.gemini`、`~/.nexus`、`~/.local/state`、`~/.local/share/keyrings`、`~/.terraform.d`）用空 tmpfs 蓋掉（socket 樹 `/tmp/.X11-unix`、`/run/user`、`/run/libvirt` 在私有 `/tmp`、`/run` 裡）；憑證檔（`~/.netrc`、`~/.git-credentials`、`~/.npmrc`、`~/.pypirc`、`~/.pgpass`、`~/.my.cnf`、`~/.vault-token`、`~/.Xauthority`）與 root 等價 daemon socket（Docker／Podman／containerd／系統 D-Bus／LXD／Incus）在真實路徑用 `/dev/null` 蓋掉（唯讀綁定擋不住 connect() 到 pathname socket，network namespace 只蓋 abstract socket；`/run` 底下的名字可能連到 `/run` 外的 socket，所以仍列在清單上）。**取捨**：整個根仍可讀，sandbox 以「跑它的帳號」（啟動的帳號，或專屬驗證帳號）身分執行，所以 sandbox 內可讀範圍 ＝ 該帳號可讀範圍，只靠遮蔽清單擋已知憑證；私有樹以外（`/var/lib`、`/srv`、`/opt`、家目錄）以及上述兩個例外裡的 pathname socket，該帳號能連就連得到，不是完整隔離（Seatbelt 的「只能讀白名單」在 Linux 沒有對應）；其他使用者的 0700 家目錄由 POSIX 權限擋住。Seatbelt（macOS）行為不變。見證測試同一份 `tests/test_sandbox.py`，Linux CI（`test-linux-sandbox`）在真的 bwrap 上實跑；「讀寫入根以外的檔案被拒」這兩項見證只適用 Seatbelt。
- Gateway 怎麼把一類任務轉給 Cairnwork：Cairnwork 端的 `cairnwork-route` 已完成（`docs/GATEWAY_ROUTE.md`）；Gateway 端的分流、靜止閘門和開關由部署器負責人和整合負責人另外訂，F 條的「先驗證、晚切換」照做。

## 完成的信任不在 verifier

verifier 只負責產生證據。一個任務是否真的完成，信任來自 verifier 以外、分層的機制，任何一個都不宣稱單獨足夠：

- **Core VERIFIED 綁定確切候選 commit**（#16）：沒有這顆章不算完成。
- **獨立審查**：另一個不同模型家族的審查者，實際寫 probe 重現，不只讀碼。
- **線上見證 / canary**：在真實入口觀察，而不是只看離線的 verifier 報告。
- **真實使用**：對外接口（`cairnwork-route` / Issue intake）的實際流量。
- **在 Cairnwork 自己的 A/B 贏過裸骨幹**：試點成敗以此為準，不看功能數或 PR 數。

## 驗證按風險分級

「便宜」和「擋得住偽造」不能完全兼得，所以驗證按風險分級，不是一套打死。假完成也不是單一維度，
至少三種正交的作弊各需要不同防線：

- **劫持裁判**（候選讀 nonce、`os._exit`、改測試檔）→ 靠**裁判隔離**與**禁改測試**。
- **偷看考卷／過擬合**（讀測試硬編答案、偵測測試環境只在測試時表現正確）→ 靠**隱藏／擾動測試**。
- **語義假修好**（吞 exception、只過 happy path、留副作用）→ 靠**測試品質**與**真實使用**。

分級（選哪級由任務風險、worker 可信度、有無外部介面決定）：

- **L0（現行）**：in-place 單元測試 + 受信任 plugin（PR #21）。便宜，但判決在候選的程序內產生，
  能讀環境的候選仍可偽造——是證據，不是證明。
- **L1**：加 per-test 子程序，縮小一個測試污染其他測試的範圍。
- **L2（裁判隔離）**：把 `assert` 搬到候選碰不到的監督端。有兩種：**函式級**——監督者（本機擁有者身分）
  握答案與斷言，候選函式在無權限子程序（既有的 `cairnwork-verifier` 帳號）執行、只回傳值，對
  「可序列化輸入輸出」的測試**不需外部介面、用現有帳號即可做**；**整場黑箱**——候選只能透過外部
  介面（CLI/HTTP）被測，需要有這樣的介面。兩者都只關「劫持裁判」，關不住過擬合與語義假修好。
- **L3（永遠開）**：見上「完成的信任不在 verifier」。完成的信任最終在這；但 L3 不是免證明的補強，
  獨立審查可能共享盲點、真實使用可能事後才發現、A/B 勝出不等於指定 bug 已修好，需各自量化抓弊率。

現況：試點停在 **L0 + L3**。函式級 L2 是便宜且近期可行的強化（不必等服務化），優先序與是否採用
由整合負責人定。推演、議會審查與取捨見 knowledge `nexus/research/2026-10-20-forgeable-test-report.md`。

試點實測（#2769，首次）：兩次都 `FAILED_VERIFICATION`，但**不是 worker 的能力問題**——查明是
Cairnwork verifier 自己的環境問題（sandbox 擋了 `/usr/bin/git`，xcrun shim 讀不到
`libxcrun.dylib`），讓那 5 個測試在**未修改的 main** 上也失敗；再加上 teeth 檢查過寬，把這些環境
失敗也算成「測試在 base 失敗」。worker 第二次的修正，其實與在沙箱外驗證過能讓 19 個測試全過的修法
一致。兩個缺陷由整合負責人修復中。**教訓：verifier 失敗必須先排除環境因素**（在未修改的 base 上跑
一次對照），否則會把環境 bug 誤判成 worker 或候選的問題——這也提醒，上面各級防線都假設 verifier
本身是對的。

## 延後測試的牙齒：「任一 target 失敗」的依賴（#796）

`base_teeth`（`src/cairnwork/base_teeth.py`）在 base 上**任一個 target 失敗且沒有 `fail_kind`** 時就給牙齒（TEETH）。`collect_import.as_failed` 依賴這一點：檔案開頭 `from <repo 內既有模組> import <新名字>` 在 base 上失敗時，把該檔案**所有**新增或改動的 target 都標成失敗，其中沒用到那個名字的測試也一起拿到牙齒。這只在「任一 target 失敗就夠」時安全。若 `base_teeth` 改成逐個測試算牙齒，這一段就會放行沒有牙齒的測試（fail-open）：必須先改 `as_failed`（只標函式主體引用該名字的測試）。`tests/test_collect_import_teeth.py::test_base_teeth_still_grants_teeth_when_any_one_target_fails` 釘住這個行為；它失敗就表示這個依賴被改動了。

同一段的信任邊界：guard 的 `collect_import_errors` 只是**候選版本也影響得到的提示**，不能單獨當證據。repo 程式能自己組出 traceback 最內層是測試檔的 `ImportError`，測試檔也能手動 `raise ImportError`，所以這份紀錄可以被做成「合格」。擋下錯誤候選的是候選版本的驗證：每個 target 都要 collect 且通過，偽造的錯誤在候選上一樣會丟出，結果不是 VERIFIED。兩個案例各有測試（`test_a_forged_import_error_*`）。

S3（同一段，`collect_missing_submodules`）：檔案開頭 `import pkg.newmod`／`from pkg.newmod import x`，`pkg` 是 base 上從 repo 內 `__init__.py` 載入的一般套件、`newmod` 在 base 上不存在時，同樣整個檔案的新增或改動 target 算有牙齒，依賴與信任邊界都和上面相同（`tests/test_collect_submodule_teeth.py::test_a_forged_missing_submodule_never_makes_a_wrong_candidate_verified`）。刻意留下的殘餘：(1) 缺的模組名字中性（不是 `test*`、`*_test`、`*tests`、`conftest*`、`fixture*`、`mock*`）、放在原始碼樹下時，一律當成修正要新增的程式；測試套件自己缺的 helper 若取了中性名字，會被當成修正的一部分（和函式內 import 目前的信任相同）。(2) 修正新增的是 C/Cython 擴充或建置產生的模組、驗證環境又不建置時，base 給了牙齒、候選卻因 import 失敗而 FAILED：這是把環境缺口誤算到候選頭上（錯誤拒絕，不會 VERIFIED）。`_version*`、`version`、`*_pb2*`、`*_ext`、`*_cy` 這些名字已排除，只能縮小、不能完全關閉這個缺口。

## 延後測試：base 跑過的測試在候選上都要跑到（#1034）

有延後測試時，同一個 verifier 在 base 執行（base 程式＋延後測試）的 guard 紀錄裡的每個完整 node id，候選的驗證執行都要有，否則 `NAMED_TESTS_NOT_RUN`、不送 Core（`tests/test_named_nodes.py`）。接受的誤擋：id 由被測程式產生而正確修正改變了它，或 id 含每次執行會變的內容（執行目錄的絕對路徑、時間、亂數），都會被拒，原因列出這些 id。刻意留下的殘餘：(1) 收集時的程式保留同一個 id、卻換掉 `item.obj` 或參數，id 比對看不出來；(2) #796 檔（檔案開頭 import 修正才有的名字）在 base 沒有逐案例紀錄，只以函式為單位；(3) 沒有延後測試的 verify 沒有 base 執行可比。

## 改了 package 的 `__init__.py` 時的兩個誤拒（#866，承 #790／#840）

這兩個拒絕是**故意的防護，但目前也誤拒合理修正**（P2 誤拒，不會放行錯誤候選）。原因相同：候選改了直接位於測試根之上的 `pkg/__init__.py`，內容就不可信，它能在 import 時改 `sys.path`，把 `pkg` 放到最前面（已用 pytest 實跑確認：`pkg/colorsys.py` 取代標準庫）。所以 `sealed_packages` 對有被碰的 `__init__` 的套件不再「封住」，同層名稱規則重新生效。

- **A 同層模組與標準庫同名**（`verifier_spec.py`：`protected_verifier_inputs` 把沒封住的 `pkg` 當 import 根，`_safe_root_modules` 的名稱規則；`_risky_above_roots` 是第二道，兩道各自擋得住）：改了 `pkg/__init__.py` 的候選，若也改 `pkg/json.py` 這類與標準庫（或 base 其他入口）同名的檔，回 `PROTECTED_VERIFIER_INPUT`。防的是：改過的 `__init__` 把 `pkg` 插到最前，同名檔取代測試實際 import 的標準庫模組。目前**沒有**只放行「`__init__` 內容不動 `sys.path`」的證據機制，所以整類保留拒絕。狀態：故意防護；若要收窄，需要先證明 `__init__` 不會編輯 `sys.path`（`may_edit_sys_path` 只看 base／測試 commit，不看候選的新內容），不能直接放寬名稱規則。
- **B 刪一個檔並改 `__init__.py`**：允許刪除時，`pkg/__init__.py` 受保護（可能被刪成讓 pytest 改插入 `pkg`，同 #360）；關閉刪除時，`workspace.py` `collect_candidate` 對刪除回 `DELETION_FORBIDDEN`（#12、#13 的刪除檢查，任務沒有宣告允許刪除就不能刪）。兩個閘各自成立，合起來使「刪檔＋改 `__init__`」無解。狀態：每個閘本身是故意防護；**兩者組合造成的誤拒待收窄**（可行的最小做法見設計說明：允許刪除時，只在候選沒有刪除 `__init__` 本身、且 `__init__` 通過 sys.path 檢查時放行修改）。目前不改行為。

驗收測試：`tests/test_init_change_pins_866.py` 釘住現行拒絕；它失敗就表示這兩個拒絕被放寬了，要走 #866 的設計與審查，不是順手改。

## 延後測試的資料檔：不自動推斷「沒被 import」（#850）

test commit 新增的非測試 `.py`（範例樹、lint fixture、故意不能 import 的檔）要整檔列為 verifier target，但列了就讓 pytest 在收集時中止。現行答案是**作者宣告**，不是自動推斷：test commit 訊息最後一段寫 `Cairnwork-Data: <path> ...`（接收端 #950：收據帶 `data_paths`、`data_rule: exec-refuse-v1`，收據仍綁該檔 hash；執行期 #959：`data_exec_hook` 設計上拒絕在行程內 import、runpy、exec／eval 或 Popen 該路徑，鎖存後讓整次執行失敗；**目前尚未接進真實 verifier 執行**：`verifiers.py` 的 `_prepare_run` 沒傳 `data_paths`，`report_guard.py` 只在有 `data_paths` 時才安裝 hook，所以今天沒有任何真實執行會裝它，接線屬下方的 producer 接線）。`allow_data_paths` 預設關，機密接收端一律拒絕。

**決定：不做「沒有測試 import 它就只綁 hash」的自動推斷。** 「沒人 import」是執行期行為，靜態讀取只看得到字面 import，看不到的載入方式會讓真的跑進 verifier 的檔只被綁 hash（放行方向的錯誤）。保留拒絕的三個壞候選：

1. **conftest／外掛載入**：`conftest.py` 或測試檔有 `pytest_plugins = ["tests.fixtures.shim"]`，`shim.py` 不是測試檔名、沒有 import 語句，收集時被載入並可註冊把所有測試標為通過的 hook（#1242 同族）。
2. **字串組出的模組名**：`importlib.import_module("tests.fixtures." + name)`、`__import__(f"fx_{kind}")`、`runpy.run_path(.../"gen.py")`，目標檔名沒有字面出現，執行時卻會跑並能改掉 `pytest`、`socket` 或被測程式。
3. **同層 sys.path import、`exec(open(p).read())`、`-p`／`PYTHONPATH`／zip**：模組名不能不重放 pytest 的 import 模式就對回路徑，名稱比對不是過度比對（無害拒絕）就是漏比對（#967 殘餘）。

宣告設計對這三者的答案（hook 接線後）：被宣告的檔若在執行期以自己的名字被載入，`DataExecRefused` 會讓該次執行失敗（base 跑變 `UNCOMPARABLE DATA_EXEC_REFUSED`，不算有牙齒）。殘餘（以別名執行檔案文字、C 層 eval）需要有意作弊的作者，屬 #843 的信任模型（test commit 是受信任的輸入，作者本來就持有判定權；全文見 `docs/SECURITY.md`「The test commit is trusted input」），不是 worker 繞過。`Cairnwork-Data` 是作者宣告，exec hook 抓的是意外，不是惡意作者。

尚未做：producer 端接線。`module_plugins.py` 讀 `declared_data`（只用來擋改動模組的外掛），但 producer 還沒有用宣告來放寬 untargeted 規則（`deferred_tests.py` 242-245 行），也沒有把 `data_paths` 傳給 `_prepare_run`／`install_plugin`，所以用 trailer 的 test commit 接收端放行、producer 端仍回 `DEFERRED_TESTS_NOT_TARGETED`，exec hook 也不會在真實執行裡啟動。該接線會放寬 untargeted 拒絕，需先有獨立 spec 與跨家設計審查，另開 Design Issue（#1334）追蹤；在那之前本條目是現行行為與設計意圖的說明，不是已生效的防護。

## 已知限制：兩個接受的殘留（#1011、#1369）

兩條都是 layer1 裁定「接受並文件化」，沒有行為改動。

### 「沒看過測試 commit」在物件庫局部損壞時的殘留（#1011）

`deferred_tests.never_seen` 用 `rev-parse --verify --quiet`：只有 git 靜默 exit 1 才算「這台機器沒看過」，其他失敗（逾時、repo 壞）丟 `TEST_COMMIT_EXPOSURE_UNKNOWN`（#1013，`tests/test_never_seen_1011.py` 釘住）。殘留的窄類：物件庫局部損壞時 git 也會靜默 exit 1，但物件其實還在磁碟上，被當成「沒看過」（錯誤放行方向）。

前提是要有能破壞物件庫的同帳號程序，而那個程序本來就能讀同一個 repo，所以風險低。曾考慮在 exit 1 後再跑 `git fsck --connectivity-only`，在真實 clone 量到的時間（各 5 次中位數）：cairnwork 13.85 秒、nexus-new 3.74 秒、knowledge 0.12 秒，超過 2 秒門檻，每個任務多這一步代價過大，所以不做；處置是不擋、列為已知限制。

### 含 `]::` 的 case id 會被報成「沒跑」（#1369）

`p2p_function._without_case`（括號深度）與 `node_ids.without_case`（第一個 `[` 起整段）對 `t.py::test_x[a]::b]` 結果不同；`deferred_tests`、`base_teeth`、`p2p_collect` 用前者，所以一個真的跑過的目標會被報成沒跑。方向是拒絕（fail closed），不是放行。

不能統一成 `node_ids` 版：`t.py::C[variant]::test_y`（參數化類別，`tests/test_bracket_nodeid_1276.py`）與 `t.py::test_f[a]::b]`（case id，`tests/test_node_ids_1309_review.py`）文字同形，單看字串分不出來，統一會把 `C[a]::test_x[b]::1abc]]` 與 `C[c]::test_y[d]::2def]]` 併成同一個 `C`，可能 false pass（PR #1499 因此縮範圍）。根本解是 collect 階段記函式層 key（動 verdict 形狀，HIGH），等真遇到該類 id 再做。處置是不擋、列為已知限制。
