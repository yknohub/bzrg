# 🛠️ مرجع ابزارها، ماژول‌ها و منابع خارجی (CCIL Tools & Attribution)
در این سند، تمام ابزارهای اختصاصی توسعه‌یافته در پروژه `ccil-ai` و ابزارهای متن‌باز متصل به آن با ذکر منبع ثبت شده‌اند.

## ۱. ابزارها و سرویس‌های اختصاصی CCIL
| نام ماژول / ابزار | مسیر در مخزن | شرح عملکرد |
| :--- | :--- | :--- |
| **UAC Governance Core** | `services/uac/` | گلوگاه کنترل دسترسی، تایید مجوزهای JIT (`ASK_USED`) و مدیریت باتری |
| **Unified Vault Manager** | `services/uac/funcs/vault_manager.py` | مدیریت مستقل کلیدهای کانال‌های MCP (`mcp_vault.json`) همگام با SWP |
| **Notification Center** | `services/uac/funcs/notif_center.py` | مرکز رویدادها با شناسه استاندارد `/n-YYMMDDPNNN` و دسته‌بندی اولویت |
| **Unified Session Hub** | `services/session_hub.py` | ثبت یکتای نشست‌های چندتیمی، آمار هفتگی و خروجی Reader/PDF/MD/JSON |
| **Cycle Tracker** | `services/cycle_tracker.py` | ردیاب سیکل‌های ۳ ساعته (#1 تا #56) و محاسبه زمان تخمینی پاسخ |
| **Action-First Bot Runner** | `bots/bot_runner.py` | روتر هوشمند تلگرام با پشتیبانی از سوپر پنل و صف مشترک |
| **Queue Worker** | `services/queue_worker.py` | موتور پردازش صف و اتصال سریع به `9Router` و ابزارهای ایجنت‌ها |

## ۲. ابزارها و پروژه‌های متن‌باز متصل (با ذکر منبع)
| نام ابزار | منبع / مخزن اصلی | نقش در معماری CCIL |
| :--- | :--- | :--- |
| **9Router** | `github.com/decolua/9router` | روتر یکپارچه مدل‌های زبانی، مدیریت کمبوها و استخر پروکسی |
| **OpenMausBot / NullClaw** | `github.com/openmausbot` / `nullclaw` | کلاینت اتصال موبایل (QR Pairing) و هسته اجرایی سبک |
| **NotebookLM MCP CLI** | `pypi.org/project/gemini-notebook-mcp-cli` | اتصال پایگاه دانش NotebookLM از طریق پروتکل MCP |
| **rclone** | `github.com/rclone/rclone` | همگام‌سازی و بکاپ رمزنگاری‌شده در Google Drive |
| **wkhtmltopdf** | `github.com/wkhtmltopdf/wkhtmltopdf` | تبدیل صفحات گزارش و نشست‌ها به فایل PDF استاندارد |
