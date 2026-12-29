# Migration inventory (roadmap DB1)

Source commit `37802991446b` — 38 alembic revision(s), 1 SQL file(s), 1 head(s).

| Revision | Parent | File |
| -------- | ------ | ---- |
| `124fcdff99bf` | `op_truth_0001, d4052dec1a01` | apps/core/alembic_migrations/versions/124fcdff99bf_merge_op_truth_0001_and_d4052dec1a01_.py |
| `2026_08_15_145220` | `(root)` | apps/core/alembic_migrations/versions/2026_08_15_145220_add_system_alerts.py |
| `2026_09_06_120000` | `h3i4j5k6l7m8` | apps/core/alembic_migrations/versions/2026_09_06_120000_add_render_account_state.py |
| `2026_09_12_090000` | `2026_09_06_120000` | apps/core/alembic_migrations/versions/2026_09_12_090000_add_supremeai_connections.py |
| `2026_09_12_190000` | `2026_09_12_090000` | apps/core/alembic_migrations/versions/2026_09_12_190000_add_user_execution_mode.py |
| `2026_09_13_090000` | `2026_09_12_190000` | apps/core/alembic_migrations/versions/2026_09_13_090000_add_crawler_persistence.py |
| `2026_09_13_100000` | `2026_09_13_090000` | apps/core/alembic_migrations/versions/2026_09_13_100000_add_ai_memory_table.py |
| `2026_09_14_120000` | `6250e2a31d38` | apps/core/alembic_migrations/versions/2026_09_14_120000_add_mission_orchestration_tables.py |
| `2026_09_15_120000` | `2026_09_14_120000` | apps/core/alembic_migrations/versions/2026_09_15_120000_create_canonical_run_tables.py |
| `2026_09_15_130000` | `2026_09_15_120000` | apps/core/alembic_migrations/versions/2026_09_15_130000_add_context_metadata_to_chat_attachments.py |
| `2f7b3c5f620e` | `cb8d8501f289` | apps/core/alembic_migrations/versions/2f7b3c5f620e_add_missing_indexes.py |
| `358bcbe79a4a` | `a1b2c3d4e5f6` | apps/core/alembic_migrations/versions/358bcbe79a4a_add_idempotency.py |
| `6250e2a31d38` | `mcp_gw_0001, a7b8c9d0e1f2, k5l6m7n8o9p0` | apps/core/alembic_migrations/versions/6250e2a31d38_m0_merge_alembic_heads_into_single_.py |
| `664fe16e33ca` | `(root)` | apps/core/alembic_migrations/versions/664fe16e33ca_add_ci_reports_table.py |
| `7c4d9e1f2a3b` | `2f7b3c5f620e` | apps/core/alembic_migrations/versions/7c4d9e1f2a3b_add_automation_executions_table.py |
| `a1b2c3d4e5f6` | `cfe7c95dbee2` | apps/core/alembic_migrations/versions/a1b2c3d4e5f6_add_patch_telemetry_table.py |
| `a7b8c9d0e1f2` | `b30b7a512986, k1l2m3n4o5p6` | apps/core/alembic_migrations/versions/a7b8c9d0e1f2_add_execution_record_bridge.py |
| `b30b7a512986` | `(root)` | apps/core/alembic_migrations/versions/b30b7a512986_add_ecosystem_tables.py |
| `cb8d8501f289` | `2026_08_15_145220, tier_s_001` | apps/core/alembic_migrations/versions/cb8d8501f289_merge_heads.py |
| `cfe7c95dbee2` | `ed9761fee64f` | apps/core/alembic_migrations/versions/cfe7c95dbee2_add_sentinel_morphic_schema.py |
| `cust_dir_0001` | `slot_arch_0001` | apps/core/alembic_migrations/versions/2026_11_14_130000_add_customers_table.py |
| `d4052dec1a01` | `b30b7a512986` | apps/core/alembic_migrations/versions/d4052dec1a01_create_decision_metadata.py |
| `ed9761fee64f` | `664fe16e33ca` | apps/core/alembic_migrations/versions/ed9761fee64f_create_system_config.py |
| `f1a2b3c4d5e6` | `358bcbe79a4a` | apps/core/alembic_migrations/versions/f1a2b3c4d5e6_add_api_key_scopes_and_conv_ctx_unique.py |
| `g2b3c4d5e6f7` | `f1a2b3c4d5e6` | apps/core/alembic_migrations/versions/g2b3c4d5e6f7_reconcile_task_history_and_baseline.py |
| `h3i4j5k6l7m8` | `g2b3c4d5e6f7, 7c4d9e1f2a3b` | apps/core/alembic_migrations/versions/h3i4j5k6l7m8_merge_heads.py |
| `j9k0l1m2n3o4` | `h3i4j5k6l7m8` | apps/core/alembic_migrations/versions/j9k0l1m2n3o4_add_missing_live_model_tables.py |
| `k1l2m3n4o5p6` | `j9k0l1m2n3o4` | apps/core/alembic_migrations/versions/k1l2m3n4o5p6_fix_downgrade_upgrade_table_swap.py |
| `k5l6m7n8o9p0` | `j9k0l1m2n3o4` | apps/core/alembic_migrations/versions/k5l6m7n8o9p0_drop_dead_performance_metrics.py |
| `mcp_gw_0001` | `2026_09_13_100000` | apps/core/alembic_migrations/versions/2026_09_14_010000_create_mcp_gateway_tables.py |
| `mcp_reg_0002` | `cust_dir_0001` | apps/core/alembic_migrations/versions/2026_12_07_120000_reconcile_mcp_clients_registry.py |
| `merge_learn_0001` | `u8v9w0x1y2z3` | apps/core/alembic_migrations/versions/2026_09_27_193000_merge_learning_reports.py |
| `op_truth_0001` | `merge_learn_0001` | apps/core/alembic_migrations/versions/2026_09_28_194500_database_operational_truth.py |
| `slot_arch_0001` | `124fcdff99bf` | apps/core/alembic_migrations/versions/2026_10_13_160000_add_client_slots_verified_slots.py |
| `t7u8v9w0x1y2` | `task_records_0001` | apps/core/alembic_migrations/versions/t7u8v9w0x1y2_recreate_performance_metrics.py |
| `task_records_0001` | `2026_09_15_130000` | apps/core/alembic_migrations/versions/2026_09_15_020000_create_task_records.py |
| `tier_s_001` | `ed9761fee64f` | apps/core/alembic_migrations/versions/tier_s_features.py |
| `u8v9w0x1y2z3` | `t7u8v9w0x1y2` | apps/core/alembic_migrations/versions/u8v9w0x1y2z3_create_mcp_audit_events.py |
