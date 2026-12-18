# Legacy feature parity matrix

“完整覆盖”指保留业务能力与计算合同，不要求保留旧 WebUI、HTTP 路由或内部类结构。

| 旧版能力 | 旧版证据 | 新版 CLI 入口 | 目标模块 | 首版要求 |
|---|---|---|---|---|
| 本地物品目录更新 | data update CLI/WebUI、API tests | `data refresh catalog` | Catalog | 显式联网；原子发布；中英文名称 |
| 模式经济数据更新 | optimizer price/market refresh tests | `data refresh economy --mode ...` | Economy | 显式联网；各 mode 独立 staging/publish；不由优化命令隐式触发 |
| 物品搜索 | Items 页、CLI search | `data search` | Catalog | ID/名称/别名；无 FTS 时安全降级 |
| 全局禁用项 | disabled item tests | `data disable/enable` | Platform + Catalog policy | 单一设置源；跨功能一致 |
| 兼容槽位与冲突图 | graph/relationship/conflict tests | `price route` 与 `loadout *` 内部使用 | Catalog | 稳定关系；缺边不能静默放行 |
| 递归获得成本 | requirement 1、acquisition tests | `price route` | Economy | 商人/跳蚤/易货；批次取整；共享限额 |
| 单件物品出售收益 | economy sell tests | `price sell` | Economy | 物品详情独立核算出售收益 |
| 从零武器优化 | optimizer tests | `loadout optimize` | Loadout | 兼容、冲突、属性、预算、稳定平局 |
| 官方默认预设增量改装 | requirement 2、incremental tests | `loadout preset` | Loadout | 只接受 defaultPreset；锁定；净增量成本 |
| 拆件回收 | incremental recovery tests | `loadout preset/reprice` | Loadout + Economy | 冻结双出口证据；不静默换件 |
| 成本/权重敏感性 | requirement 3、sensitivity tests | `loadout sensitivity` | Loadout | 预算点、对数权重、全局时限、部分结果 |
| 头部装备兼容 | head compatibility tests | `loadout head` | Loadout | 复用关系事实，不强行并入武器求解器 |
| 单模式 Market Radar | flea market tests | `market radar` | Market | 模式/语言隔离、历史、置信度和显式刷新 |
| 物品与整套配装跨模式比价 | 2026-12-15 用户取消 | 已移除 | Market | 仅保留按模式独立查询 |
| 行情与差价 | `test_combined_market_preserves_items_and_uses_independent_sell_basis`、`test_unavailable_history_never_uses_low_or_average_as_sale_price` | `market radar`、`market price-gap` | Market | 同一快照与独立售价，按总成本选择路线，市场结果不含利润与产出 |
| 结果查看、数据库保存与文件导出 | rendering/serialization tests | 产生结果的 `loadout ... --save/--save-key`；`result show/list/export` | Platform Result + Export | producer-side save 写不可变数据库结果；`export` 写 JSON/Markdown；原子写且不静默覆盖 |
| 模式切换 | game-mode tests | 全局 `--mode` | Platform | 固定三模式；无跨模式回退 |
| 中英文展示 | locale/i18n contracts | 全局 `--locale` | CLI presentation | 只改标签，不改 ID/数值/hash |
| 后台作业、取消与进度 | job tests | 同步命令 + 结构化进度；长任务可取消 | Platform | 不保留 HTTP token；部分结果明确标记 |
| WebUI 页面 | 桌面端浏览器验收 | 六个工作区 | WebUI | 需求 10 已启用，按本机 2560 × 1440 验收 |
| Windows 启动器 | 启动和关服实测 | 根目录启动WebUI.cmd | WebUI | 使用默认浏览器，关服后 CMD 退出 |
| 实时截图、热键、覆盖层 | 新需求 5 的后续能力 | 首版无入口 | Future desktop companion | 延期，不伪装为已支持 |

本版范围调整（2026-12-14）：需求 5、6 已按用户要求退出当前版本。旧文档和两个原版参考库仅供查阅。WebUI 和启动器已按需求 10 启用，验收以当前六页和 31 项命令为准。

## M3 已落地验收映射

下表把 M3 业务行映射到当前实际 pytest 名称；这些名称替代里程碑实施前的占位验收 ID。共同 CLI 接线、保存、导出和冻结 context 还由 `test_all_six_cli_commands_and_result_lifecycle_use_published_facts` 端到端覆盖。

| 业务能力 | 实际验收测试 |
|---|---|
| 从零武器优化 | `test_optimize_golden_budget_exact_minus_one_and_deterministic_tie`；`test_optimize_production_solver_enforces_cross_branch_route_capacity`；`test_optimize_materialization_rejects_tampered_solver_evidence` |
| 官方默认预设增量改装与拆件回收 | `test_preset_golden_duplicate_instances_locks_net_cost_and_missing_quote`；`test_preset_save_export_runs_only_after_revalidation_and_uses_one_frozen_result` |
| 成本/权重敏感性 | `test_full_golden_has_seven_budget_points_101_logical_cells_and_one_deadline`；`test_incremental_points_use_net_cost_and_joint_preset_single_ledger`；`test_timeout_after_one_approved_point_returns_honest_partial_and_requires_save_partial` |
| 头部装备兼容 | `test_head_service_uses_signed_taxonomy_and_matches_approved_golden`；`test_head_catalog_category_and_slot_conflicts_are_enforced_deterministically` |
| 替代件与完整树重验 | `test_substitute_golden_uses_complete_tree_and_reports_remote_conflict_stably`；`test_applied_substitute_revalidates_and_saves_immutable_child`；`test_shared_production_projection_and_materialization_fail_closed` |
| 重价、父结果不可变与手工违规保存 | `test_stale_result_reprices_to_immutable_child_without_mutating_parent`；`test_only_explicit_manual_tree_may_save_budget_violation`；`test_incremental_sensitivity_manual_reprice_and_human_progress_use_real_adapters` |
| 结果保存/查看/导出 | `test_save_is_idempotent_and_round_trips_frozen_context_and_batches`；`test_platform_result_and_domain_rows_publish_or_rollback_together`；`test_export_is_complete_deterministic_and_does_not_mutate_view`；`test_existing_target_is_never_overwritten` |
| 模式、profile、context 隔离 | `test_result_mode_and_profile_isolation_fail_before_evaluation`；`test_repository_rejects_parent_plan_and_sensitivity_context_scope_mismatch` |
| 进度、取消、deadline 与 partial | `test_optimize_snapshot_drift_cancel_and_revalidation_block_delivery`；`test_preset_cancellation_after_each_external_stage_never_delivers`；`test_explicit_cancel_after_one_approved_point_returns_cancelled_partial`；`test_incremental_sensitivity_manual_reprice_and_human_progress_use_real_adapters` |
| 代表性发布 fixture 性能 | `test_published_catalog_projection_and_solver_meet_local_threshold`；`test_m3_published_catalog_commands_meet_local_threshold` |
| 实际 Catalog 性能 | checksum-bound 输入 + `m3-real-catalog-benchmark.py` + 固定 evidence：5,442 items、497 presets、88,899 relationships、5,442 quotes；Makarov 图 43 reachable items/17 slots/58 candidates/54 explored nodes，公共树 3 nodes；Kiver-M 面罩链 1 层；sensitivity 4 approved points；四命令均 6.583 s 内完成，optimize 因真实缺价诚实为 `FEASIBLE`，其余 `OPTIMAL` |

## M4 已落地验收映射

| 业务能力 | 实际验收测试 |
|---|---|
| 单模式 Market Radar | `test_radar_uses_published_snapshot_history_filters_and_no_network_flag`（含 24h low/high、48h change、source time）；`test_repository_projects_only_typed_published_facts_and_preserves_missing`；`test_radar_scales_to_more_than_five_thousand_items_with_local_budget` |
| 单模式行情参考价与隔离 | `test_radar_basis_selects_reference_and_filter_without_changing_latest_low`、`test_market_rejects_cross_mode_commands_and_filters` |
| 差价速查 | `test_hand_derived_cash_fee_is_rounded_per_unit_before_batch_multiplication`；`test_hand_derived_barter_cost_and_fee_use_whole_batches`；`test_price_gap_cash_and_barter_keep_both_exits_batch_rounding_and_stable_order`；`test_flea_to_trader_uses_selected_flea_price_not_recursive_minimum` |
| Market 保存、查看与导出 | `test_schema_fragment_is_unnumbered_and_saved_result_is_immutable_and_indexed`；`test_explicit_exports_are_utf8_sealed_and_never_overwrite`；`test_delivery_rolls_back_database_and_files_when_second_publish_fails`；`test_market_results_route_show_list_and_export_without_recomputation` |

## 容易遗漏的旧版子流程

下表把第一轮独立审查发现的“藏在大功能里的动作”单独列出。`保留` 表示新版仍需提供相同行为能力；`批准变化` 表示保留用户目的但明确改变交互；`延期` 表示不属于 CLI v1，不能伪装成已实现。

| 子流程 | 处置 | 新版入口/行为 | 合同 | 实际验收测试或后续 ID |
|---|---|---|---|---|
| 优化器价格刷新 | 保留并拆分 | `data refresh economy --mode ... (--input ... | --source-url https://...)`；与 Catalog 刷新分开，只有显式 URL 入口联网，绝不在优化命令里隐式触发 | R7-FR-005、R1 | `test_explicit_local_catalog_and_economy_refresh_cli`；`test_explicit_https_catalog_refresh_is_the_only_network_entry`；`test_read_only_commands_do_not_attempt_network` |
| 启动时数据 bootstrap | 批准变化 | `about/doctor` 只检查；首次使用无库时提示 `db init` 和导入/刷新命令，不自动写库或联网 | R7-FR-001/003 | `test_about_json_has_no_side_effect`；`test_doctor_missing_database_has_no_side_effect` |
| 已发布数据 reload | 保留 | `data reload` 重新打开 active revision/generation；不联网、不建立新 generation | R7-FR-005 | `test_db_and_import_cli_json_flow`；`test_read_only_commands_do_not_attempt_network` |
| 替代件选择 | 保留 | `loadout substitute` 或对应交互命令返回候选及拒绝理由 | R8-FR-002 | `test_substitute_golden_uses_complete_tree_and_reports_remote_conflict_stably` |
| 替换后的完整树重验 | 保留 | 应用替代、重价、保存和打开旧结果都重新验证整树、路线、容量、预算和属性 | R8-FR-003 | `test_applied_substitute_revalidates_and_saves_immutable_child`；`test_optimize_materialization_rejects_tampered_solver_evidence` |
| 手工超预算结果保存 | 保留但失败关闭 | 仅显式 `--allow-violation-save`；保存为 `valid=false` 并列出超额，不能当有效最优解 | R8-FR-004 | `test_only_explicit_manual_tree_may_save_budget_violation`；`test_incremental_sensitivity_manual_reprice_and_human_progress_use_real_adapters` |
| 旧 CLI/页面自动写 `output/` | 批准变化 | 默认只输出到 stdout；产生结果的命令只有显式 `--export-json/--export-markdown` 才写文件，已保存结果只有显式 `result export` 才写文件；目标已存在均不覆盖 | R7-FR-006 | `test_result_export_parser_keeps_display_and_file_formats_separate`；`test_existing_target_is_never_overwritten`；`test_all_six_cli_commands_and_result_lifecycle_use_published_facts` |
| 长任务进度 | 保留目的、改变机制 | 前台输出稳定 phase code，不建立 HTTP job/token | R7-FR-006、P-05 | `test_incremental_sensitivity_manual_reprice_and_human_progress_use_real_adapters` |
| 长任务取消 | 保留 | Ctrl+C 回滚未提交数据；普通求解不发布结果 | R7-FR-006、R8-FR-006 | `test_keyboard_interrupt_and_internal_boundary`；`test_optimize_snapshot_drift_cancel_and_revalidation_block_delivery` |
| 超时/取消后的部分结果 | 保留但逐操作声明 | 只有敏感性与合同批准的批量分析可返回 partial，并区分已证明与未证明 | R7-FR-006、R8-FR-006、P-03 | `test_timeout_after_one_approved_point_returns_honest_partial_and_requires_save_partial`；`test_explicit_cancel_after_one_approved_point_returns_cancelled_partial` |
| 旧 HTTP job supersede/TTL | 延期 | CLI v1 无跨请求 job 或 token；P-01/P-02/P-04 留给 Future service | selected decisions | `FUTURE-SERVICE` |

## 防遗漏验收

- 每个表格行必须至少对应一个新版验收测试或明确的“产品形态变化/延期”决定。
- M7 前，所有旧版正式 CLI 与 WebUI 业务动作都必须映射到本表；仅展示布局和 HTTP 传输层可以不移植。
- 旧版 434 项测试不是新版测试套件；它们只证明拆分前基线和冻结子项目未损坏。
- 已实施里程碑必须使用实际 pytest 名称；尚未实施的后续里程碑可保留计划 ID，但不表示已通过。
