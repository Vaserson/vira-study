"""Перевірка посібників однією командою. Нічого не змінює.

    python scripts/check_guides.py            усе
    python scripts/check_guides.py --quick    без збірки сайту (без перевірки формул)

1. Посилання, рисунки, номери в заголовках callout-ів.
2. Обчислення: кожна рівність «вираз = вираз» у формулах, у тексті й на рисунках.
3. Формули: сайт збирається в тимчасову папку, у HTML не має бути помилок KaTeX.
Рівності зі змінними, словами чи різними одиницями скрипт пропускає.
"""
import html
import pathlib
import re
import subprocess
import sys
import tempfile
from fractions import Fraction as F

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"
PIS = (F(314, 100), F(314159265, 10**8), F(22, 7))

# Навмисно неправильні або особливі записи: (частина назви файлу, рівність так, як її друкує скрипт).
# Рядки з ❌ (приклади помилок) скрипт і так пропускає.
ALLOWED = {("Математика", "8,1:7,2 = 5:4")}  # питання «Чи є пропорцією?», відповідь — ні


class Skip(Exception):
    """Вираз не числовий."""


# ---------- обчислення
TOKEN = re.compile(r"\d+(?:,\d+)?|\\d?frac|\\[a-zA-Z]+|[-+*:/()\[\]{}^|%°]|\S")
SPACES = r"(?<=\d)(?:\\,|\\ |\u00a0|\u202f| )(?=\d{3}(?!\d))"


def periodic(m):
    """0,41(6) → звичайний дріб."""
    whole, start, rep = m.groups()
    top = int(whole + start + rep) - int(whole + start)
    return f"\\frac{{{top}}}{{{(10 ** len(rep) - 1) * 10 ** len(start)}}}"


def clean(t):
    t = t.replace("{,}", ",").replace("\\left", "").replace("\\right", "").replace("\\big", "")
    t = re.sub(SPACES, "", t).replace("\\ldots", "…").replace("...", "…")
    t = re.sub(r"\((?:\\text\{[^{}]*\}|[а-яіїє/]+)(?:\^\{?\d\}?|[²³])?\)", "", t)  # одиниці: (см²)
    t = re.sub(r"(\d+),(\d*)\((\d+)\)", periodic, t)
    t = re.sub(r"\^\{?\\circ\}?|°", "", t).replace("\\%", "%")
    t = re.sub(r"\\[,; ]|~", " ", t)
    t = re.sub(r"\\cdot(?![a-zA-Z])|\\times(?![a-zA-Z])|[·⋅×]", "*", t)
    t = re.sub(r"\\[lr]vert(?![a-zA-Z])", "|", t)
    return t.replace("−", "-").replace("–", "-")


class Parser:
    def __init__(self, text, pi):
        text = re.sub(r"\\(d?frac)\s*(\d)\s*(\d)", r"\\\1{\2}{\3}", text)
        text = re.sub(r"\\(d?frac)\s*(\d)\s*\{", r"\\\1{\2}{", text)
        text = re.sub(r"(\\d?frac\{[^{}]*\})\s*(\d)", r"\1{\2}", text)
        self.t, self.i, self.pi = TOKEN.findall(text), 0, pi

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ""

    def take(self, want=None):
        x = self.peek()
        if not x or (want and x != want):
            raise Skip
        self.i += 1
        return x

    def all(self):
        v = self.sum()
        if self.peek():
            raise Skip
        return v

    def sum(self):
        v = self.product()
        while self.peek() in ("+", "-"):
            v = v + self.product() if self.take() == "+" else v - self.product()
        return v

    def product(self):
        v = self.unary()
        while True:
            p = self.peek()
            if p == "*":
                self.take()
                v *= self.unary()
            elif p in (":", "/"):
                self.take()
                d = self.unary()
                if d == 0:
                    raise Skip
                v /= d
            elif p in ("(", "\\pi"):  # 2(3+4), 20π
                v *= self.unary()
            else:
                return v

    def unary(self):
        if self.peek() in ("-", "+"):
            return -self.unary() if self.take() == "-" else self.unary()
        v = self.atom()
        while self.peek() in ("^", "%"):
            if self.take() == "%":
                v /= 100
            else:
                e = self.group() if self.peek() == "{" else F(self.take())
                if e.denominator != 1 or abs(e) > 20:
                    raise Skip
                v **= int(e)
        return v

    def group(self):
        self.take("{")
        v = self.sum()
        self.take("}")
        return v

    def frac(self):
        self.take()
        a, b = self.group(), self.group()
        if b == 0:
            raise Skip
        return a / b

    def atom(self):
        p = self.peek()
        if re.fullmatch(r"\d+(,\d+)?", p):
            v = F(self.take().replace(",", "."))
            return v + self.frac() if self.peek() in ("\\frac", "\\dfrac") else v
        if p in ("\\frac", "\\dfrac"):
            return self.frac()
        if p == "\\pi":
            self.take()
            return self.pi
        if p == "{":
            return self.group()
        for a, b in ("()", "[]", "||"):
            if p == a:
                self.take()
                v = self.sum()
                self.take(b)
                return abs(v) if a == "|" else v
        raise Skip


def values(side):
    try:
        return [Parser(side, pi).all() for pi in PIS]
    except (Skip, ValueError, ZeroDivisionError):
        return None


def precision(side):
    """Одиниця останнього записаного розряду; для виразу — None."""
    m = re.fullmatch(r"\s*-?(\d+)(?:,(\d+))?\s*(%?)\s*", side)
    if not m:
        return None
    unit = F(1, 10 ** len(m[2])) if m[2] else F(10 ** (len(m[1]) - len(m[1].rstrip("0"))) if int(m[1]) else 1)
    return unit / 100 if m[3] else unit


def compare(a, sign, b):
    """True — правильно, False — помилка, None — не числа."""
    x, y = values(a), values(b)
    if x is None or y is None:
        return None
    if sign == "=":
        return x == y
    unit = precision(b)
    return any(abs(p - q) <= (unit / 2 if unit else abs(p) / 50) for p in x for q in y)


SIGN = re.compile(r"(=|≈|\\approx(?![a-zA-Z]))")
SPLIT = re.compile(r"[;<>≤≥≠→⇒]|\\(?:to|ne|le|ge|lt|gt|quad|qquad|Rightarrow|parallel|perp)(?![a-zA-Z])|\\\\|&|,(?!\d)|(?<!\d),")


def equalities(text, need_operation):
    """Пари сусідніх частин рівності a = b = c."""
    for part in SPLIT.split(clean(text)):
        bits = SIGN.split(part)
        for k in range(0, len(bits) - 2, 2):
            a, sign, b = bits[k].strip(), "=" if bits[k + 1] == "=" else "≈", bits[k + 2].strip()
            if a and b and (not need_operation or re.search(r"[\d)%]\s*[-+*:/]\s*[\d(]", a + " ; " + b)):
                yield a, sign, b


UNIT = r"(?:г/см³|км/год|м/с|[ксдм]?м[²³]?|кг|мг|г|мл|л|грн|год|хв|с|років|роки|рік|років|днів|дні|день|°?C)(?![\w²³/])"
RUN = re.compile(r"[-−(]?\s*\d[\d\s,()+*:/%=≈·⋅×−–-]*[=≈][\d\s,()+*:/%=≈·⋅×−–-]*[\d)%]")
FORMULA = re.compile(r"\$\$(.+?)\$\$|(?<!\\)\$([^$\n]+?)\$", re.S)


def plain_runs(text):
    text = re.sub(r"=\s*\d+\s*°", " ", text)  # підпис «1/4 = 90°»: частина круга, а не рівність чисел
    text = re.sub(r"!?\[\[.*?\]\]|`[^`]*`|\*\*|(?<!\d)\*|\*(?!\d)", " ", text)
    text = re.sub(r"(?<=\d)[ \u00a0]?" + UNIT, " ", text)
    for m in RUN.finditer(text):
        before = text[: m.start()].rstrip(" ")[-1:]
        if not (before.isalpha() and text[m.start() - 1 : m.start()] != " ") and before not in "+*:/·×−^":
            yield m[0]
        elif not before:
            yield m[0]


def check_numbers():
    bad, checked, skipped = [], 0, 0

    def run(where, name, text, plain, after=""):
        nonlocal checked, skipped
        rest = re.match(r"\W*\(?ост(?:ача|\.)?\s*\$?(\d+)", after)
        div = re.search(r"(\d+)\s*:\s*(\d+)\s*=\s*(\d+)\W*$", clean(text)) if rest else None
        if div:  # ділення з остачею
            checked += 1
            a, b, q, left = int(div[1]), int(div[2]), int(div[3]), int(rest[1])
            if a != b * q + left or left >= b:
                bad.append(f"{where}: {a}:{b} = {q} (ост. {left})")
            text = clean(text)[: div.start()]
        for a, sign, b in equalities(text, plain):
            r = compare(a, sign, b)
            if r is None:
                skipped += 1
                continue
            checked += 1
            shown = f"{a} {sign} {b}"
            if not r and not any(f in name and shown == e for f, e in ALLOWED):
                bad.append(f"{where}: {shown}")

    for p in sorted(CONTENT.rglob("*.md")):
        text, rel = p.read_text(encoding="utf-8"), p.relative_to(ROOT)
        for m in FORMULA.finditer(text):
            end = text.find("\n", m.end())
            line = text[text.rfind("\n", 0, m.start()) + 1 : end if end > 0 else None]
            if "❌" not in line:
                run(f"{rel}:{text.count(chr(10), 0, m.start()) + 1}", p.name, m[1] or m[2], False, text[m.end() : m.end() + 20])
        rest = FORMULA.sub(lambda m: "$" + "\n" * m[0].count("\n"), text)
        for i, line in enumerate(rest.split("\n"), 1):
            for t in plain_runs(line) if "❌" not in line else ():
                run(f"{rel}:{i}", p.name, t, True)
    for p in sorted(CONTENT.rglob("*.svg")):
        for t in re.findall(r"<text\b[^>]*>(.*?)</text>", p.read_text(encoding="utf-8"), re.S):
            for r in plain_runs(html.unescape(re.sub(r"<[^>]+>", "", t))):
                run(str(p.relative_to(ROOT)), p.name, r, True)
    return bad, f"перевірено рівностей: {checked}, пропущено нечислових: {skipped}"


# ---------- посилання й callout-и
def check_links():
    files = {p.stem: p for p in CONTENT.rglob("*.md")}
    assets = {p.name for p in CONTENT.rglob("*") if p.is_file()}
    norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[#|^:\\]", " ", s)).strip()
    texts = {n: p.read_text(encoding="utf-8") for n, p in files.items()}
    heads = {n: {norm(h) for h in re.findall(r"^#{1,6} (.+)$", t, re.M)} for n, t in texts.items()}
    bad, count, used = [], 0, set()
    for name, p in files.items():
        for i, line in enumerate(texts[name].splitlines(), 1):
            where = f"{p.relative_to(ROOT)}:{i}"
            for link in re.findall(r"\[\[(.+?)\]\]", line):
                count += 1
                target, _, head = re.split(r"\\?\|", link)[0].partition("#")
                target = target or name
                if target in assets:
                    used.add(target)
                elif target not in files or (head and norm(head) not in heads[target]):
                    bad.append(f"{where}: [[{link}]]")
            if re.search(r"^[> ]*\[!\w+\][+-]?\s+\d+[.)]", line):
                bad.append(f"{where}: неекранований номер у заголовку callout-а")
    for a in sorted(a for a in assets if a.endswith(".svg") and a not in used):
        bad.append(f"{a}: рисунок ніде не вставлено")
    return bad, f"посилань і рисунків: {count}"


# ---------- формули
def check_formulas():
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            f'npx quartz build -o "{pathlib.Path(tmp) / "site"}"',
            shell=True, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        pages = list(pathlib.Path(tmp).rglob("*.html"))
        if r.returncode or not pages:
            return ["сайт не зібрався:\n" + (r.stdout + r.stderr)[-1500:]], "збірка"
        bad, count = [], 0
        for p in pages:
            t = p.read_text(encoding="utf-8")
            count += t.count('class="katex"')
            for m in re.finditer(r'<span class="katex-error"[^>]*>(.*?)</span>', t, re.S):
                bad.append(f"{p.name}: {html.unescape(m[1])[:120]}")
            bad += [f"{p.name}: червоний фрагмент формули {html.unescape(x)[:80]}" for x in re.findall(r'color:#cc0000[^>]*>(.*?)</span>', t)]
        return bad, f"сторінок: {len(pages)}, формул: {count}"


def self_test():
    """Скрипт має ловити помилки: інакше його «0 проблем» нічого не варте."""
    good = [r"48:40=1{,}2", r"3\frac56=\frac{23}{6}", r"100\%:4\cdot3=75\%", r"20\pi\approx62,8", r"-13-(-8)=-5", r"|-3|=3",
            r"2(600+300+450)=2700", r"24\,000:8=3000", r"\frac34=0,75", r"5^2=25", r"10:3\approx3,33", r"\frac5{12}=0,41(6)", r"16-12,56=3,44\ (\text{см}^2)"]
    wrong = [r"48:40=1{,}3", r"3\frac56=\frac{22}{6}", r"100\%:4\cdot3=70\%", r"20\pi=62,8", r"20\pi\approx63,8", r"10:3=3,33", r"-13-(-8)=5"]
    for t, want in [(t, True) for t in good] + [(t, False) for t in wrong]:
        got = [compare(*e) for e in equalities(t, False)]
        assert got == [want], f"самоперевірка скрипта: {t} -> {got}"
    got = [compare(*e) for t in plain_runs("ρ = 27 : 10 = **2,8 г/см³**") for e in equalities(t, True)]
    assert got == [False], f"самоперевірка скрипта, текст: {got}"


def main():
    self_test()
    jobs = [("Посилання", check_links), ("Обчислення", check_numbers)]
    if "--quick" not in sys.argv:
        jobs.append(("Формули", check_formulas))
    total = 0
    for name, job in jobs:
        bad, info = job()
        total += len(bad)
        print(f"{'✗' if bad else '✓'} {name}: проблем {len(bad)} ({info})")
        for b in bad:
            print("   ", b)
    sys.exit(1 if total else 0)


main()
