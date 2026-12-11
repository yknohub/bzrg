# قرارداد یکپارچه صف و پاسخ تلگرام (CCIL Unified Queue Contract)

این فایل قرارداد استاندارد صف بین **همه ربات‌های تلگرام**، **`queue_worker`**، **`codr0`** و **همه کانال‌های میوز (`mcpv1..mcpv15`)** است. با اضافه شدن هر بات یا ایجنت جدید در `/srv/bzrg/teams/aabb/<bot_name>/` هیچ تغییری در `queue_ops.py`، `tg_ops.py` یا جاب میوز لازم نیست.

1. **ورود پیام از هر بات (`bot_runner.py`):**
   - هر بات پیام کاربر را با فرمت `source = "<bot_name>:<dept>/<agent>"` در `/srv/bzrg/muss/agents/codr0/queue/inbox.jsonl` ثبت می‌کند.
2. **مسیریابی مغز (`queue_worker.py`):**
   - اگر مغز ایجنت در UAC روی `9router` باشد، `queue_worker` پاسخ را می‌فرستد.
   - اگر مغز ایجنت روی `mcpv` باشد، `queue_worker` پیام را در صف برای میوز نگه می‌دارد.
3. **تحویل یکسان به میوز (`queue_ops.py` → `gw_queue_read`):**
   - میوز همیشه فقط ۵ منبع استاندارد (`tg1`, `tg0`, `muss_spokesperson`, `nuls_spokesperson`, `uac_spokesperson`) + `system:<ch>` را می‌بیند.
   - `queue_ops.py` به‌طور خودکار نگاشت `update_id → <source اصلی بات>` را در `reply_routes.json` ذخیره می‌کند.
4. **بازگشت پاسخ به همان بات (`tg_ops.py` → `gw_telegram_send`):**
   - `tg_ops.py` با استفاده از `update_id`، `<bot_name>` اصلی را از `reply_routes.json` پیدا کرده و توکن را به‌صورت پویا از `/srv/bzrg/teams/aabb/<bot_name>/.env` (یا سرویس `ccil-<bot_name>.service`) می‌خواند، پاسخ را از همان بات می‌فرستد و در `session_hub` ثبت می‌کند.


## قرارداد `/fix` در ccil-sync/3.0
- پاکت `/fix` ارسالی به گیت‌وی (`7060/sync_send`) شامل snapshot فایل نیست؛ میوز در صورت نیاز باید محتوای مسیر را مستقیماً با `sync_tool` بخواند.

## قرارداد `msg_id` و `progress` در `ccil-sync/3.1`
- پاسخ نهایی (`kind='final'`) باید `msg_id` مستقل داشته باشد (مثلاً `<req_msg_id>:f`).
- پیام `kind='progress'` هرگز نباید `status='delivered'` بگیرد (فقط `status='progress'`).

## قرارداد شناسنامه فایل (Phase 11 — SWP File Governance)
- **هر ابزار/باتی که فایل می‌سازد باید شناسنامه ثبت کند** (`register_file()` در `swp_ledger.py` با پارامتر اختیاری `meta` در جدول `file_cards` در `swp.db`).
