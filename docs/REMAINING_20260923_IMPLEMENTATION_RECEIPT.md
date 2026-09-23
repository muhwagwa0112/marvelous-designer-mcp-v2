# MD-MCP-REMAINING-20260923-r1 구현 영수증

- 기준 commit(작업지시): 14c5c53e6cbe55e3c996a4678812e6d604b505b0
- tested_source_tree: eec0d2374d13f7bc9a6ea1e5027b3ce1d8cc9499 (dirty=False)
- test_run_commit: eec0d2374d13f7bc9a6ea1e5027b3ce1d8cc9499 (run_id=run-20260923T130500-all)
- delivery_commit: c7b3facd58bfe2ff3a1e6ac047c0d5b656babfb2 (dirty=False)
- packaging_only_difference: True (paths=37)
- 변경 파일: 84개
- 검증 gate: code=passed, consumer=passed, host=passed, offline=passed
- required cases: 60, passed=55, failed=0, scoped=0, not_run=5
- qualification_complete: False

## task별 상태

| task | implementation | wiring | verification | delivery | production |
|---|---|---|---|---|---|
| M00 | implemented | implemented | offline | packaged | not_touched |
| M00.offline | RW-001..RW-006 in tests/test_m00_qualification_evidence.py: a dry-run or skip is NOT_RUN with a null return code, an unmapped suite fulfils no case, residuals render from real keys | | | | |
| M00.windows | not applicable: the ledger is host-independent; the host layer is M06 | | | | |
| M01 | implemented | implemented | offline | packaged | not_touched |
| M01.offline | RW-007..RW-012 in tests/test_m01_scene_semantics.py: metadata-only re-read keeps the seal, real changes move it, save-as keeps the document, a managed reopen advances the generation | | | | |
| M02 | implemented | implemented | offline | packaged | not_touched |
| M02.offline | RW-013..RW-020 in tests/test_m02_v4_contract.py against real files, the real state DB and the real entry CAS | | | | |
| M03 | implemented | implemented | offline | packaged | not_touched |
| M03.offline | RW-021..RW-028 in tests/test_m03_broker_integration.py: leadership on a clean store, v4-only inventory union, restore grants, mutation evidence, cancel and late receipt | | | | |
| M04 | implemented | implemented | offline | packaged | not_touched |
| M04.offline | RW-029..RW-034 in tests/test_m04_policy_paths.py: component containment, ref escape refused before any read, real hash verification, deny-all empty allow-lists | | | | |
| M05 | implemented | implemented | offline | packaged | not_touched |
| M05.offline | RW-035..RW-041 in tests/test_m05_fixture_clients.py: 15 channels over 61 frames, independent BVH reader plus real Blender reopen, OpenUSD reopen of the USD cache, bounded discovery | | | | |
| M05.consumer | Blender 4.5.8 and usd-core 25.11 were discovered and probed on this host by the consumer layer | | | | |
| M06 | implemented | implemented | offline, host | packaged | not_touched |
| M06.offline | RW-042..RW-048 in tests/test_m06_host_and_consumer_runner.py | | | | |
| M06.windows | the host layer executed and measured its protections on this Windows host: no user process was started or stopped, an ownership claim without a launch receipt was refused, a shadow teardown preserved a third-party file; native cases stay NOT_RUN_PROTECTED_STATE because no candidate-owned MD was acquired | | | | |
| M07 | implemented | implemented | consumer | packaged | not_touched |
| M07.consumer | RW-053 and RW-054 executed: the generated structural artifact was reopened by a real consumer (OpenUSD in process, Blender in background) and the manifest was checked for not claiming solver quality | | | | |
| M08 | implemented | implemented | offline | packaged | not_touched |
| M08.offline | RW-055..RW-060 in tests/test_delivery_package.py plus the full suite at the delivery commit | | | | |
| M08.delivery | receipt, patch, ZIP and manifest are built from the specification data and this run's ledger and are verified by re-reading them | | | | |

## 검증 (실제 실행)

- code: status=passed executed=True returncode=0 assertions=1 reason=None evidence=docs\remaining_work_20260923\runs\run-20260923T130500-all\code-e6a10f66c485.json
- consumer: status=passed executed=True returncode=0 assertions=3 reason=None evidence=docs\remaining_work_20260923\runs\run-20260923T130500-all\consumer-b85e2c1f7acb.json
- host: status=passed executed=True returncode=0 assertions=5 reason=NATIVE_CASES_NOT_RUN:MD_NOT_RUNNING evidence=docs\remaining_work_20260923\runs\run-20260923T130500-all\host-bff7374e04c7.json
- offline: status=passed executed=True returncode=0 assertions=52 reason=None evidence=docs\remaining_work_20260923\runs\run-20260923T130500-all\offline-merged-e5d878f74a8a.json

## case ledger

| case | task | level | verdict | gate | assertion | reason |
|---|---|---|---|---|---|---|
| RW-001 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_001_a_skipped_or_dry_run_layer_is_not_run_with_no_exit_status | - |
| RW-002 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_002_a_measured_host_result_passes_and_does_not_block_promotion | - |
| RW-003 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_003_a_green_suite_without_case_mapping_fulfils_no_case | - |
| RW-004 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_004_mixed_results_keep_their_own_case_states | - |
| RW-005 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_005_residual_rows_are_rendered_from_real_keys | - |
| RW-006 | M00 | targeted_offline | passed | offline | tests/test_m00_qualification_evidence.py::test_rw_006_selection_batches_cover_the_whole_union_without_a_cut | - |
| RW-007 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_007_an_unchanged_scene_re_read_keeps_the_same_seal | - |
| RW-008 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_008_a_real_change_moves_the_hash_and_is_refused_before_native | - |
| RW-009 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_009_a_second_step_resolves_against_the_new_name | - |
| RW-010 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_010_a_managed_save_copy_keeps_the_document_and_moves_no_hash | - |
| RW-011 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_011_a_managed_reopen_advances_the_generation_and_invalidates_refs | - |
| RW-012 | M01 | targeted_offline | passed | offline | tests/test_m01_scene_semantics.py::test_rw_012_a_rollback_is_not_blocked_by_observation_time | - |
| RW-013 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_013_the_read_result_is_the_native_payload_not_a_nested_result | - |
| RW-014 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_014_artifacts_survive_the_projection | - |
| RW-015 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_015_a_late_authentic_receipt_is_settled_and_native_is_not_re_run | - |
| RW-016 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_016_a_signed_receipt_that_names_another_scope_is_refused | - |
| RW-017 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_017_a_conflicting_receipt_stays_recorded_after_the_error | - |
| RW-018 | M02 | targeted_offline | passed | offline | tests/test_candidate_profile_v4.py::test_rw_018_a_completed_backlog_never_starves_a_pending_command | - |
| RW-019 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_019_the_wakeup_consumes_part_of_one_timeout_budget | - |
| RW-020 | M02 | targeted_offline | passed | offline | tests/test_m02_v4_contract.py::test_rw_020_an_async_return_is_not_promoted_to_a_completion | - |
| RW-021 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_021_a_clean_store_records_leadership_without_promoting_trust | - |
| RW-022 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_022_a_v4_only_command_appears_in_the_recovery_inventory | - |
| RW-023 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_023_a_broker_granted_own_checkpoint_can_be_restored | - |
| RW-024 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_024_a_restore_outside_the_grant_scope_never_reaches_native | - |
| RW-025 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_025_a_mutation_claim_without_evidence_is_not_a_completion | - |
| RW-026 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_026_a_cancel_request_is_not_a_finished_cancellation | - |
| RW-027 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_027_a_command_from_a_replaced_leader_is_refused_at_entry | - |
| RW-028 | M03 | targeted_offline | passed | offline | tests/test_m03_broker_integration.py::test_rw_028_a_client_leaving_and_a_broker_restart_settle_the_same_job | - |
| RW-029 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_029_sibling_root_is_rejected | - |
| RW-030 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_030_fixture_ref_escape_is_refused_before_any_read | - |
| RW-031 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_031_tampered_fixture_bytes_refuse_resolution_and_grant | - |
| RW-032 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_032_empty_or_incomplete_manifest_is_never_resolved | - |
| RW-033 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_033_empty_allow_lists_stay_deny_all | - |
| RW-034 | M04 | targeted_offline | passed | offline | tests/test_m04_policy_paths.py::test_rw_034_protected_state_key_db_and_config_are_refused_unchanged | - |
| RW-035 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_035_bvh_channel_count_matches_declared_layout | - |
| RW-036 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_036_bvh_reopens_with_an_independent_reader | - |
| RW-037 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_037_the_usd_cache_reopens_with_openusd_without_errors | - |
| RW-038 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_038_time_axis_and_units_match_the_motion_fixture | - |
| RW-039 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_039_discovery_stops_at_the_declared_budget | - |
| RW-040 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_040_installed_consumers_are_probed_with_real_receipts | - |
| RW-041 | M05 | targeted_offline | passed | offline | tests/test_m05_fixture_clients.py::test_rw_041_a_generated_obj_is_never_a_native_pattern_success | - |
| RW-042 | M06 | host_and_scripted | passed | host | user processes untouched | - |
| RW-043 | M06 | host_and_scripted | passed | host | ownership never granted without a matching receipt | - |
| RW-044 | M06 | host_and_scripted | not_run | host | - | NATIVE_CASES_NOT_RUN:MD_NOT_RUNNING |
| RW-045 | M06 | host_and_scripted | passed | host | acquisition never redirects to a user process | - |
| RW-046 | M06 | host_and_scripted | passed | host | shadow teardown preserves third-party changes | - |
| RW-047 | M06 | host_and_scripted | passed | consumer | consumer availability probed per tool | - |
| RW-048 | M06 | host_and_scripted | passed | host | dry-run performed no process or native work | - |
| RW-049 | M07 | native_or_consumer | not_run | consumer | - | NO_CASE_ASSERTION |
| RW-050 | M07 | native_or_consumer | not_run | consumer | - | NO_CASE_ASSERTION |
| RW-051 | M07 | native_or_consumer | not_run | consumer | - | NO_CASE_ASSERTION |
| RW-052 | M07 | native_or_consumer | not_run | consumer | - | NO_CASE_ASSERTION |
| RW-053 | M07 | native_or_consumer | passed | consumer | static artifact reopened by an available consumer | - |
| RW-054 | M07 | native_or_consumer | passed | consumer | no unobserved quality claim is made | - |
| RW-055 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_055_corruption_is_detected | - |
| RW-056 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_056_the_receipt_states_implementation_and_unrun_layers_apart | - |
| RW-057 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_057_the_case_ledger_covers_every_task_and_case | - |
| RW-058 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_058_a_packaging_only_commit_is_recognised | - |
| RW-059 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_059_residual_rows_use_real_keys_and_no_question_language | - |
| RW-060 | M08 | targeted_offline | passed | offline | tests/test_delivery_package.py::test_rw_060_the_scope_flags_stay_false_and_the_main_branch_is_untouched | - |

## 미실행·residual

- [R-NATIVE-HOST-NOT-ACQUIRED] No candidate-owned Marvelous Designer process exists on this host: MD was not running during the run, and no candidate launch was performed, so no launch receipt could match an OS observation. RW-044 and RW-049..RW-052 are NOT_RUN_PROTECTED_STATE; the host layer's protection assertions (no process touched, claims refused, shadow teardown preserves third-party files) did execute. A real launch of the user's licensed desktop application is the one step that was deliberately not taken. (task=M06, status=not_run) artifacts=[docs/remaining_work_20260923/QUALIFICATION_LATEST.json]
- [R-CDWO-LEDGER-SUPERSEDED] docs/CLOSED_DECISIONS_VERIFICATION.json recorded code/offline=passed from a returncode-only ladder and rendered eight unresolved residuals as None rows. It is kept as history and is no longer promoted; the remaining-work ledger supersedes it. (task=M00, status=superseded) artifacts=[docs/CLOSED_DECISIONS_VERIFICATION.json,docs/remaining_work_20260923/QUALIFICATION_LATEST.json]
- [R-NATIVE-RESIDUAL-SUITE] Advanced observation cases (RW-049..RW-052) describe MD-side behaviour (pattern rename, fabric assignment, save, reopen, restore, client disconnect, broker restart). Their offline counterparts pass with a scripted native transport, which is an offline-integration result and is not renamed as a native pass. (task=M07, status=not_run) artifacts=[tests/test_m03_broker_integration.py,docs/remaining_work_20260923/QUALIFICATION_LATEST.json]
- [R-FLAKY-DESKTOP-LOCK-TEST] tests/test_v3_desktop_input_lock.py::test_two_instances_serialise_mouse_input_on_the_production_lock failed once in a full-suite run with a torn JSON line in its concurrent journal and passed when re-run alone. It is unrelated to this work (no file in this change touches ui_worker or the desktop input lock) and is recorded here rather than silently retried. (task=M08, status=observed) artifacts=[tests/test_v3_desktop_input_lock.py]
- [R-LEDGER-EVIDENCE-PATHS] Every layer run keeps its own immutable evidence file under docs/remaining_work_20260923/runs/<run_id>/; the projection next to it is replaced atomically and is the only file a reader needs. (task=M00, status=resolved) artifacts=[docs/remaining_work_20260923/QUALIFICATION_LATEST.json]

## 범위

- production=not_touched: 운영 cutover·기본 MCP 전환·기존 plugin 교체·자격증명·원격 push 없음
- 사용자 MD 프로세스는 관측만 했고 kill/reopen/mutation 없음
- native gate는 실제 runner가 수행한 것만 passed이며 나머지는 정확한 NOT_RUN_* 로 남김
