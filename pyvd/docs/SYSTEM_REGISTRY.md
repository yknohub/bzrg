# 📚 مرجع جامع نام‌گذاری، توابع، دیتابیس و قراردادهای CCIL (`v0.1.0-beta`)
این فایل به‌صورت خودکار از روی کدهای زنده سرور تولید شده است تا هنگام توسعه، نام توابع، ستون‌های دیتابیس و ساختار دیکشنری‌ها دقیق و بدون خطا استفاده شوند.

## ۱. قراردادهای نام‌گذاری (Naming Conventions)
* **کانال‌های MCP:** `mcpv1`, `mcpv2`, ... (ذخیره‌شده در `/srv/bzrg/teams/atsh/history/mcp_vault.json` و همگام با `/srv/bzrg/teams/atsh/history/swp_active_keys.json`).
* **شناسه نوتیفیکیشن‌ها:** `/n-YYMMDDPNNN` (مثال: `/n-261203A001` که در آن `A/P/S/I` سطح اولویت و `001` شمارنده روزانه است).
* **ساختار `UI.json` هر ایجنت:** کلید `commands` یک دیکشنری است که هر مقدار آن یک `dict` شامل `{"tool": "<tool_name>", ...}` است (نه رشته خام).
* **روتر Callback تلگرام:** همیشه با پیشوند سرویس شروع می‌شود: `uac:<section>:<action>:<arg>` یا `bot:<action>:<agent>:<arg>`.

## ۲. اسکیمای جداول دیتابیس (`uac.db`)
* **`ccil_token_ledger`**: `id (INTEGER), ts (TEXT), source (TEXT), channel (TEXT), prompt_tokens (INTEGER), completion_tokens (INTEGER)`
* **`sqlite_sequence`**: `name (), seq ()`
* **`chat_sessions_v3`**: `bot_name (TEXT), code (TEXT), chat_id (INTEGER), title (TEXT), status (TEXT), parent_code (TEXT), branch_summary (TEXT), turns_count (INTEGER), created_at (TEXT), updated_at (TEXT), messages_json (TEXT)`
* **`active_chat_ptr_v3`**: `bot_name (TEXT), chat_id (INTEGER), session_code (TEXT)`
* **`tg_msg_log`**: `id (INTEGER), chat_id (INTEGER), message_id (INTEGER), ts (TEXT)`
* **`uac_notifications_v2`**: `id (INTEGER), ts (TEXT), urgency (TEXT), source (TEXT), title (TEXT), body_text (TEXT), dav_note (TEXT), status (TEXT), operator_action (TEXT), post_outcome (TEXT), updated_at (TEXT)`
* **`swp_backup_ledger`**: `id (INTEGER), ts (TEXT), week_tag (TEXT), bot_scope (TEXT), repo_history (TEXT), repo_knowledge (TEXT), sql_shard (TEXT), md_count (INTEGER), status (TEXT)`
* **`notif_msg_map`**: `chat_id (INTEGER), message_id (INTEGER), notif_id (INTEGER)`

* **`unified_sessions`**: `session_id (TEXT), title (TEXT), primary_bot (TEXT), teams_json (TEXT), status (TEXT), msg_count (INTEGER), messages_json (TEXT), tg_msg_ids_json (TEXT), created_at (TEXT), updated_at (TEXT)`

## ۳. فهرست ماژول‌ها، توابع و امضای دقیق آن‌ها
### `services/compiler.py`
`compile_uac()` • `compile_dav()` • `compile_swp()`

### `services/dav/funcs/advise.py`
`get_advice(risk, target, battery_ok)`

### `services/dav/funcs/tg_card.py`
`handle_callback(cb_data)`

### `services/dav/oracle_horizon.py`
`init_db()` • `ingest_approved_decisions(conn)` • `evaluate_due_horizons(conn)` • `summary(conn)` • `main()` • `enqueue_extra_allowance_probe()`

### `services/maus-adapter/maus_adapter.py`
`load_env()` • `get_user_profile(user_id)` • `get_user_db(user_id)` • `check_uac_gate(user_id, role, target)` • `select_core(text, default_core)` • `execute_with_core(user_prof, user_text)` • `_post_llm(req)`

### `services/mcp-hub/mcp_hub.py`
`_get_expected_token(ch)` • `log(msg)` • `forward_rpc(url, payload)` • `check_uac_gate(agent, target)` • `run_native_tool(name, args)`

### `services/queue_worker.py`
`load_offset()` • `save_offset(pos)` • `get_bot_token(bot_name)` • `tg_send(bot_name, chat_id, text)` • `uac_audit(actor, target)` • `list_available_tools()` • `call_instance(inst_name, source_tag, user_text)` • `_post_llm(req)` • `main()`

### `services/router.py`
`tg_send(method, payload)`

### `services/shared/brain.py`
`_get_r9_key()` • `is_panel_request(text)` • `enqueue_to_muse(source_tag, chat_id, text)` • `_load_sessions()` • `_save_sessions(data)` • `_live_system_context()` • `_exec_tool(name, args)` • `run_conscious_agent(persona, chat_id, user_text, reply_context)`

### `services/shared/research_engine.py`
`_r9_key()` • `_load_state()` • `_save_state(st)` • `_consult_second_model(topic, question)` • `run_shekaft(args)` • `run_baft(args)`

### `services/shared/ui_adapter.py`
`sync_agent_ui_manifests()` • `build_dynamic_bot_menu(bot_group)`

### `services/swp/funcs/drive_arm.py`
`_healthy_remotes()` • `_disk_used_pct()` • `run_offload()`

### `services/swp/funcs/git_arm.py`
`_copy_clean(src, dst, pattern, exclude)` • `run_repo(repo_id)`

### `services/swp/funcs/swp_accounts.py`
`_load_json(p, default)` • `_save_secure(p, data, mode)` • `add_or_update_account(alias, provider, config, secret_token)` • `list_accounts()` • `get_account_with_secret(alias)` • `ensure_github_repo(username, repo_name, token, private)` • `push_file_to_github(alias, local_file, remote_path, commit_msg, repo_name)` • `upload_file_to_gdrive(alias, local_file)` • `upload_file_via_rclone(alias, local_file, remote_subpath)`

### `services/swp/funcs/swp_ledger.py`
`get_swp_db()` • `register_file(agent, file_path, policy, note)` • `list_ledger(limit, agent)`

### `services/swp/funcs/tg_card.py`
`_kb()` • `execute_sync()` • `render_view(view)`

### `services/swp/funcs/vault_io.py`
`_key_hex()` • `_db()` • `set_secret(name, category, value)` • `get_secret(name)` • `list_keys()`

### `services/swp/swp_engine.py`
`load_state()` • `save_state(st)` • `copy_tree_clean(src, dst, pattern, exclude)` • `_inject_git_token(remote_url, token)` • `sync_repo(name, r_cfg, state)` • `get_gdrive_token(sa_json_str)` • `upload_gdrive_file(file_path, folder_id, token)` • `process_drives(d_cfg, state)` • `render_card(view, state)` • `update_telegram_dashboard(view, force_new)` • `run_cycle(notify_tg)`

### `services/swp/swp_lifecycle.py`
`resolve_github_token(alias)` • `ensure_repo_and_push(alias, repo_name, local_dir, commit_msg)` • `_sql_quote(v)` • `hourly_disk_guard()` • `weekly_backup_cycle()`

### `services/swp/vault/vault_manager.py`
`_get_master_key()` • `_init_db()` • `_encrypt(plaintext)` • `_decrypt(cipher_b64)` • `set_secret(name, category, value, tags)` • `get_secret(name)` • `list_metadata()` • `bootstrap_existing()`

### `services/uac/funcs/battery_op.py`
`check_and_reserve(agent, cost, commit)`

### `services/uac/funcs/battery_tehran.py`
`get_active_channel()` • `get_active_shift()` • `set_active_shift(channels)` • `ensure_channel_token(ch)` • `provision_channel(ch)` • `set_active_channel(ch)` • `load_channel_manifest(ch)` • `save_channel_manifest(ch, updates)` • `_format_channel_status_line(ch, active_ch, rep)` • `get_battery_report(ch)` • `render_channels()`

### `services/uac/funcs/chat_session_mgr.py`
`_init_chat_db()` • `_clean_bot(bot_name)` • `_count_turns(msgs)` • `record_tg_message(chat_id, message_id)` • `_load_live_msgs(chat_id)` • `_save_live_msgs(chat_id, msgs)` • `_next_session_code(conn, bot, chat_id)` • `_get_or_create_active(conn, bot, chat_id, default_title)` • `_render_html_file(bot, code, title, msgs, parent_code, branch_summary)` • `manage_chat_session(chat_id, bot_name, action, title, target_code, branch_summary, wipe_tg, wipe_since)` • `export_chat_page(chat_id, close_session)`

### `services/uac/funcs/check_policy.py`
`get_policy(target)`

### `services/uac/funcs/db.py`
`get_db()`

### `services/uac/funcs/dbg_mgr.py`
`load_dbg_state()` • `save_dbg_state(st)` • `set_dbg_mode(mode)` • `set_project_scope(path_str)` • `add_protected_path(path_str)` • `log_dbg_event(kind, target, summary)` • `check_protected_access(target_path, op)` • `get_recent_changes_and_history(limit)`

### `services/uac/funcs/debugger.py`
`inspect_target(raw_path)` • `read_service_logs(svc)` • `sys_overview()` • `debug_kb()` • `render_dbg_history()` • `run_selftest()`

### `services/uac/funcs/gate_eval.py`
`send_red_alert(actor, perm, target)` • `evaluate_request(body)`

### `services/uac/funcs/jit_notify.py`
`send_jit_card(state, actor, perm, target, req_id)`

### `services/uac/funcs/logs_mgr.py`
`_fmt_tehran(ts_iso)` • `_agent_team(ag)` • `render_logs(page, notice)` • `render_log_detail(log_id, back_page)` • `delete_log_page_range(p_start, p_end)` • `export_logs_html()`

### `services/uac/funcs/notif_center.py`
`_classify_prio(urgency, source, title)` • `_sync_from_db_and_logs()` • `render_notif_center(cat, page)` • `render_notif_detail(nid)`

### `services/uac/funcs/notif_ledger.py`
`log_notification(source, title, body_text, urgency, dav_note, status)` • `bind_msg_to_notif(chat_id, message_id, notif_id)` • `get_notif_by_reply(chat_id, reply_msg_id)` • `update_notification_action(notif_id, status, operator_action, post_outcome)` • `get_notification(notif_id)` • `render_notif_list_view(filter_mode, page)` • `render_notif_detail_card(notif_id)`

### `services/uac/funcs/r9_quota.py`
`get_r9_quota_summary()`

### `services/uac/funcs/route_gate.py`
`_match_route(conn, target)` • `evaluate_traffic(agent, target)` • `toggle_route(route_id, force_state)` • `render_routes_panel()` • `select_backend(agent, preferred)`

### `services/uac/funcs/swp_gate.py`
`ask_uac_sync(target)`

### `services/uac/funcs/swp_runner.py`
`run_swp_cycle()`

### `services/uac/funcs/swp_view.py`
`render_swp_panel()`

### `services/uac/funcs/tg_card.py`
`log_notification(category, agent, title, body, dav_insight, target, status, ref_id)` • `create_info_notification(body, advise_fn)` • `create_request(body, advise_fn)` • `handle_callback(cb_data)`

### `services/uac/funcs/tg_client.py`
`tg_call(method, payload)` • `tg_send_document(chat_id, file_path, caption)`

### `services/uac/funcs/token_meter.py`
`log_ccil_tokens(source, channel, in_tok, out_tok)` • `get_token_usage_report(start_date, end_date)`

### `services/uac/funcs/ui_views.py`
`render_home()` • `render_notifications(cat, page)` • `render_notification_detail(nid, cat, page)` • `render_team(tk)` • `render_agent_detail(ag, tk)` • `render_logs(page)`

### `services/uac/funcs/vault_manager.py`
`_load_vault()` • `_save_vault(data)` • `create_next_channel()` • `rotate_channel_token(ch)` • `delete_channel(ch)` • `set_channel_connected(ch, state)` • `render_vault_home()`

### `services/uac/funcs/vault_mgr.py`
`_read_env_val(p, key)` • `_set_env_val(p, key, val)` • `_mask(tok)` • `rotate_r9_key(new_key)` • `rotate_adapter_key()` • `regenerate_mcp_channel(ch)` • `render_vault_home()` • `render_vault_channel(ch)`

### `services/uac/funcs/webhook.py`
`_render_swp_panel()` • `_set_ui_state(mode)` • `_get_ui_state()` • `handle_webhook(body)`

### `services/uac/watchdog_sentinel.py`
`_get_tg_creds()` • `_send_tg_alert(text, notif_id)` • `check_and_heal()`
