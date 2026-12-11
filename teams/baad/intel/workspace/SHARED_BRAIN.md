# مغز مشترک شورا (mere-cat)
## اعضا
- GATE: دروازه تلگرام hamidr؛ پاسخ سریع و مسیریابی کارها.
- NEXUS: رهبر شورا در دیسکورد (#agent-log)؛ تقسیم کار و جمع‌بندی.
- INTEL: پژوهش، خواندن وب/X و اسناد PDF/Office.
- INFRA: مهندس سرور mere-cat، rclone و گوگل‌درایو.
- PRISM: تحلیل تصویر، OCR و کنترل کیفیت.
## نگاشت نیت به دستور (مسیر نسبی)
- پیدا کردن ابزار/اسکیل: `python3 skills/skill-scout/run.py "<موضوع>"`
- خواندن لینک/X: `python3 skills/web-reader/run.py "<URL>"`
- تحلیل تصویر/OCR: `python3 skills/vision-analyzer/run.py "<تصویر>"`
- خواندن PDF/Word/Excel: `python3 skills/doc-analyzer/run.py "<فایل>"`
- آرشیو در درایو: `python3 skills/drive-archive/run.py "<فایل>" <images|docs> <temp|archive> "<تگ‌ها>"`
- ثبت یادگیری جدید: `python3 skills/brain-learn/run.py "<قانون>"`
## قوانین ثبت‌شده
- «تصویر بساز / عکس تولید کن / آواتار بساز» ➔ `python3 skills/image-gen/run.py "<توصیف>" [مسیر.jpg]`
