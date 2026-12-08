۱) پاک کردن فایل‌های اضافه از GitHub

اگر فایل‌ها رو فقط روی کامپیوتر خودتون پاک کردید، هنوز روی GitHub هستن تا commit و push کنید. توی پوشهٔ پروژه این‌ها رو بزنید:

powershell
git status --short          # باید خط‌های " D نام‌فایل" رو ببینید
git add -u                  # حذف‌ها (و تغییرات فایل‌های tracked) رو stage می‌کنه
git commit -m "chore: remove extra context files"
git push

اگر git status فایل‌ها رو نشون نمی‌ده و هنوز روی GitHub هستن، یعنی هنوز روی کامپیوتر هم هستن. اون موقع با git rm پاکشون کنید:

powershell
git rm AI_CONTEXT_new_sections.md AI_CONTEXT_section25.md AI_CONTEXT_section28.md AI_CONTEXT_section30.md "AI_CONTEXT_section30 (1).md" AI_CONTEXT.md.bak update_ai_context.py add_section30.py
git commit -m "chore: remove extra context files"
git push

برای اطمینان، بعد از push این رو بزنید. فقط AI_CONTEXT.md باید بیاد:

powershell
git ls-files | findstr /i AI_CONTEXT

نکته: فایل‌ها از تاریخچهٔ commitهای قبلی پاک نمی‌شن، فقط از وضعیت فعلی پروژه می‌رن. برای تمیز بودن پروژه همین کافیه و لازم نیست تاریخچه رو دستکاری کنید.

۲) دستورات ثابت برای هر سکشن جدید

فرض کنید draft اسمش section_jadid.md هست:

powershell
cd "C:\مسیر\پروژه"
git pull
python add_section.py section_jadid.md --dry-run
python add_section.py section_jadid.md --delete-source
python add_section.py check
git add AI_CONTEXT.md
git commit -m "docs: add section N"
git push
--dry-run: فقط نشون می‌ده چی عوض می‌شه. اگه خروجی درست بود، خط بعدی رو بزنید.
--delete-source: draft رو بعد از افزودن پاک می‌کنه، تا فایل اضافه توی پروژه نمونه.
check: مطمئن می‌شه شماره‌ها و revision log سالمن و فایل اضافه‌ای وجود نداره.
git add AI_CONTEXT.md: فقط همین فایل رو add کنید، چون تنها فایل تغییرکرده همینه.

دو گزینهٔ اختیاری وقتی لازم شد:

powershell
--summary 'متن کوتاه برای ردیف revision log'     # پیش‌فرض: عنوان سکشن
--file-row '| `new_file.py` | **(rev N)** توضیح |'   # اگر فایل جدیدی به پروژه اضافه شده

داخل --summary و --file-row از single quote استفاده کنید، چون در PowerShell بک‌تیک داخل double quote خراب می‌شه.

اگر draft اشتباه بود، اسکریپت چیزی نمی‌نویسه و پیام خطا می‌ده. معمولاً دلیلش اینه که خط اول draft با شمارهٔ بعدی نمی‌خونه. پیام خطا شمارهٔ درست رو می‌گه. خط اول باید همیشه این شکل باشه:

## N. عنوان (revision R, YYYY-MM-DD)

که N یکی بیشتر از آخرین سکشن و R یکی بیشتر از آخرین revision هست. در لحظه‌ای که Claude جدید سکشن می‌نویسه، همین فرمت رو از banner بالای AI_CONTEXT.md یاد می‌گیره.

hook فقط روی همین کامپیوتر نصبه. اگر روی کامپیوتر دیگه‌ای کار کردید، یک بار python add_section.py hook رو اونجا هم بزنید.