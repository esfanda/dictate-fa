"""Puts «؟» at the end of a spoken question the speech model closed with «.».

It reads words only, so a question made by tone of voice alone is not caught.
When unsure it leaves the sentence as it was.
"""
import re

W = r"(?<![\w\u200c])(?:%s)(?![\w\u200c])"
Z = r"[\u200c ]?"

# Question words that make a question wherever they stand.
ASK = re.compile(W % "|".join([
    "چرا", "چطور[یه]?", f"چه{Z}طور[یه]?", f"چ[هی]?{Z}جور[یه]?", f"چه{Z}جوری(?:ه|یه)?", "چگونه",
    "چیه", "چیست", f"چی{Z}(?:ه|هست|هستن|هستند|شد|شده|می.*|بود|کار.*)", "چیکار", f"چی{Z}کار", "چی",
    "کجا", "کجاست", "کجان", "کدوم", "کدام", "کدومه", "کدومشون", "کیه", "کیست",
    "چقد(?:ر|ه|ره)?", f"چه{Z}قدر", f"چند{Z}تاست", "چنده", "چندمه", "ساعت چند", "مگه", "مگر",
    r"چه [آ-ی\u200c]+", f"چه{Z}(?:کسی|چیزی|کاری|وقت)",
]))
START = re.compile(r"^(?:(?:خب|خوب|حالا|الان|ولی|اما|و|پس|راستی|بعد|اوکی|ببین|یعنی|مثلا|مثلاً)[،,]? )*"
                   r"(?:آیا|مگه|مگر|نکنه|به نظرت|به نظر تو)(?![\w\u200c])")
AYA = re.compile(W % "آیا")
TAG = re.compile(r"(?:یا (?:نه|خیر|نیست|نشد|نداره|ندارد|نداریم)|(?<!نه )(?<!نه، )(?<!آره )(?<!آره، )(?<!بله )(?<!بله، )درسته|درست است|مگه نه|نظرت چیه|نظرت|چطور|چی)$")
# «می‌شه…», «می‌تونی…», «داریم…»: a verb first, with the verb asking for something.
VERB = re.compile(r"^(?:(?:خب|حالا|الان|ولی|پس|راستی|بعد|اوکی)[،,]? )*"
                  rf"ن?می{Z}(?:شه|شود|تونی|تونیم|تونید|توانی|توانیم|توانید|تونم|توانم|خوای|خواید|خواهی)(?![\w\u200c])")
# «یه سؤال، اینو روی مک هم می‌تونه…»: he says himself that a question is coming.
CAN = re.compile(rf"^(?:(?:الان|حالا|خب|راستی)[،,]? )*(?:یه|یک) س[ؤو]ال(?![\w\u200c]).*ن?می{Z}(?:تونه|تواند|شه|شود|تونم|تونیم)(?![\w\u200c])")
OR_ONLY = re.compile(r"^یا (?:فقط|نه|اینکه|باید|همین)(?![\w\u200c])")

# «نمی‌دونم چرا…», «بگو چی…», «هر چی…»: the question word sits inside a statement.
INSIDE = re.compile(r"(?:"
                    rf"ن?می{Z}(?:دونم|دانم|دونیم|دانیم|دونه|داند|فهمم|فهمیدم|گم|گویم|گه|گفت|بینم|بینیم)|"
                    r"نفهمیدم|فهمیدم|بفهمم?|بفهمیم|بفهمه|بدونم|بدانم|بدونیم|بدانیم|بدونه|بدونن|بدانند|"
                    r"بگو|بگید|بگی|بگیم|بگه|بگم|گفتم|گفتی|ببین|ببینم|ببینیم|ببینه|ببینید|بنویس|بنویسیم|توضیح|"
                    r"مشخص|معلوم|بررسی|یاد|یادم|چک|پیدا|تحقیق|لیست|نشون|نشان|بپرس|بپرسم|پرسید|پرسیدم|هر|"
                    r"فهرست|هرچی|انتخاب|تعیین|سوالم|سؤالم|متوجه|صحبت|اینکه|این که|مهم|جالب|حرف|فکر|کنجکاو\w*"
                    r")(?![\w\u200c])")


def is_question(sentence):
    s = re.sub(r"[*_`\"«»]", "", sentence).strip()
    s = re.sub(r"[.،,؛:!?؟… ]+$", "", s)
    if not s or re.search(rf"نمی{Z}(?:دونم|دانم)$", s):
        return False
    if START.search(s) or OR_ONLY.search(s):
        return True
    hit = AYA.search(s) or ASK.search(s) or TAG.search(s)
    if hit:
        before = s[:hit.start()]
        return not INSIDE.search(before) and not re.search(r"(?<![\w\u200c])که $", before)
    return bool(VERB.search(s) or CAN.search(s)) and len(s.split()) <= 25


def mark_questions(text, open_end=True):
    """Only a sentence that ends with «.» or with nothing is touched.

    open_end=False leaves an unfinished line alone (a long file cut at pauses).
    """
    parts = re.split(r"(?<=[.!?؟…])(\s+)|(\n+)", text)
    out = []
    for p in parts:
        if p is None:
            continue
        body = p.rstrip()
        if body and not re.search(r"[!?؟…:،]$|\.\.$", body) and (open_end or body.endswith(".")) and is_question(body):
            p = body.removesuffix(".") + "؟" + p[len(body):]
        out.append(p)
    return "".join(out)
