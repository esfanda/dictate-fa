# dictate-fa

**Offline Persian dictation for Windows.** Press F9, speak, press F9 again: the text lands where your cursor is, in any app. Free, no limit, no account. [English below](#english)

<p align="center"><img src="card.png" width="460" alt="The recording card: a waveform, a timer and the last two lines of the text"></p>

<div dir="rtl">

## دیکته‌ی فارسی آفلاین برای ویندوز

کلید F9 را بزنید، فارسی حرف بزنید و دوباره F9 را بزنید. متن همان‌جایی نوشته می‌شود که نشانگر هست: مرورگر، تلگرام، ورد یا هر برنامه‌ی دیگر. تبدیل صدا به متن روی خود کامپیوتر شما انجام می‌شود و صدایتان جایی فرستاده نمی‌شود.

### نصب

1. اگر Python و Node.js ندارید، این دو خط را در Terminal ویندوز اجرا کنید:

<div dir="ltr">

```
winget install Python.Python.3.13
winget install OpenJS.NodeJS.LTS
```

</div>

2. در همین صفحه روی **Code** و بعد **Download ZIP** بزنید و فایل را در پوشه‌ای باز کنید که همیشه می‌ماند.
3. روی `install.bat` دو بار کلیک کنید. حدود ۳۸ مگابایت مدل و موتور دانلود می‌شود و برنامه روشن می‌شود. آخرش می‌پرسد که با ویندوز روشن شود یا نه.

اینترنت فقط برای نصب لازم است.

### استفاده

- **F9:** شروع ضبط؛ با زدن دوباره، پایان و نوشتن متن.
- **Esc:** لغو ضبط. فقط وقتی ضبط در جریان است کار می‌کند.
- ضبط بعد از ۱۰ دقیقه خودش تمام می‌شود.
- روشن و خاموش کردن: `start.bat` و `stop.bat`. حذف کامل: `uninstall.bat`، که تاریخچه و فهرست اصلاح شما را هم پاک می‌کند.

### علامت سؤال

علامت سؤال آخر جمله‌های پرسشی را خود برنامه می‌گذارد. این کار را از روی کلمه‌ها انجام می‌دهد؛ سؤالی که فقط با لحن پرسیده شود، معمولا علامت نمی‌گیرد.

### وقتی کلمه‌ای را غلط می‌نویسد

فایل <code dir="ltr">%LOCALAPPDATA%\dictate-fa\corrections.json</code> را باز کنید و شکل غلط و درست کلمه را اضافه کنید. لازم نیست برنامه را دوباره روشن کنید.

<div dir="ltr">

```json
"گیت هاب": "GitHub"
```

</div>

### ضعف‌ها

- کلمه‌ی انگلیسی را معمولا با حروف فارسی می‌نویسد، مگر اینکه در فهرست اصلاح باشد.
- در اسم آدم‌ها اشتباه می‌کند.
- تکرارها و مکث‌های حرف زدن را مرتب نمی‌کند.
- فقط فارسی و فقط ویندوز.

### حریم خصوصی

صدا ذخیره نمی‌شود. متن دیکته‌ها در <code dir="ltr">%LOCALAPPDATA%\dictate-fa\history.jsonl</code> روی کامپیوتر خودتان می‌ماند تا متنی گم نشود؛ هر وقت خواستید پاکش کنید.

این یک پروژه‌ی شخصی است و پشتیبانی آن را قول نمی‌دهم. اگر به دردتان خورد، آزادید تغییرش بدهید. سازنده: [erfandigital.com](https://erfandigital.com)

</div>

## English

Press F9, speak Persian, press F9 again. The text is pasted at the cursor in whatever app is in front. Speech is recognised on your own CPU; nothing is sent anywhere.

**Install:** you need Windows, Python 3.10+ and Node.js 18+ (`winget install Python.Python.3.13` and `winget install OpenJS.NodeJS.LTS`). Download this repository as a ZIP, unpack it somewhere permanent, and double-click `install.bat`. It downloads about 38 MB from Hugging Face at pinned versions and checks their SHA-256. The internet is only needed for this step.

**Use:** F9 starts and stops, Esc cancels, a recording ends by itself after 10 minutes. `start.bat`, `stop.bat` and `uninstall.bat` do what they say; uninstalling also deletes your history and corrections.

**Fix a word it gets wrong:** add the wrong and right spelling to `%LOCALAPPDATA%\dictate-fa\corrections.json`. The app reads the change by itself.

**Question marks:** added at the end of a question from its words. A question made by tone of voice alone usually does not get one.

**Limits:** Persian only, Windows only. English words usually come out in Persian letters unless they are in the corrections file, names are often wrong, and it does not tidy up repeats and pauses.

**Privacy:** audio is never saved. The text of each dictation is kept in `history.jsonl` in the same folder, on your computer only.

**Transcribe a file** (needs ffmpeg): `%LOCALAPPDATA%\dictate-fa\venv\Scripts\python.exe dictation.py --file audio.wav`

This is a personal project, shared as it is, with no promise of support. Made by [erfandigital.com](https://erfandigital.com).

## Built on

- [tinyasr](https://github.com/dkaraush/tinyasr) by dkaraush, the speech engine (Apache-2.0), in the WebAssembly build of [persian-lombalo-live](https://huggingface.co/spaces/lombalo/persian-lombalo-live) (GPL-3.0), whose `engine.js` is also the base of parts of `engine.mjs`
- [Shenava-Rizeh v1.6](https://huggingface.co/Reza2kn/Shenava-Rizeh-v1.6) by Reza2kn, the Persian model (GPL-3.0)
- [Silero VAD](https://github.com/snakers4/silero-vad), speech detection (MIT)
- [Vazirmatn](https://github.com/rastikerdar/vazirmatn) by Saber Rastikerdar, the typeface (OFL-1.1, `fonts/OFL.txt`)

The model and engine are downloaded from their own pages, not copied here. The code in this repository is under GPL-3.0 (`LICENSE`).
