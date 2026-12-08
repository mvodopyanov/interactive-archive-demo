"""Сборка интерактивного архива на полностью вымышленных данных."""
import datetime, html, json, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from urllib.parse import quote, unquote

HERE = Path(__file__).resolve().parent
DATA = HERE / "люди.json"
CARDS = HERE / "карточки"
PHOTOS = HERE / "фото"
MEDALS = HERE / "медали"
DOCS = HERE.parent / "Источники" / "Документы и фото"
OUT_HTML = HERE / "index.html"
OUT_PNG = HERE / "Древо — схема.png"
OUT_PDF = HERE / "Древо — схема.pdf"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

BRANCHES = {"P2": ("a", "Демонстрационная ветвь А", "#2f6690"), "P3": ("b", "Демонстрационная ветвь Б", "#a3542a")}
CORE = ("core", "Демо-архив", "#4a4540")
GEN_LABELS = ["Я", "Родители", "Бабушки и дедушки", "Прадеды", "Прапрадеды", "Пра-прапрадеды", "Пра-пра-прапрадеды",
              "Пра-пра-пра-прапрадеды", "Пра×4-прадеды"]
PLACES = HERE / "места"
MEDAL_WORDS = [("красной звезд", "krasnaya_zvezda"), ("отваг", "za_otvagu"), ("боевые заслуги", "za_boevye_zaslugi"), ("i степени", "ov_1"),
               ("ii степени", "ov_2"), ("победу над германией", "za_pobedu"), ("кавказ", "za_oboronu_kavkaza")]
WARN = []
WAITING = []  # подписи к фото, для которых картинки ещё нет в папке


def inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    return s


def md(lines):
    out, para, items = [], [], []

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>"); para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>"); items.clear()

    for ln in lines:
        t = ln.rstrip()
        if not t.strip():
            flush(); continue
        if t.startswith("### "):
            flush(); out.append(f"<h4>{inline(t[4:].strip())}</h4>"); continue
        if re.match(r"^\s*[-•]\s+", t):
            if para:
                out.append("<p>" + inline(" ".join(para)) + "</p>"); para.clear()
            items.append(re.sub(r"^\s*[-•]\s+", "", t)); continue
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>"); items.clear()
        para.append(t.strip())
    flush()
    return "".join(out)


def rel_url(p: Path):
    """Путь к файлу относительно HTML (он лежит в папке Схема), в виде ссылки."""
    p = Path(p).resolve()
    try:
        return "/".join(quote(x) for x in p.relative_to(HERE).parts)
    except ValueError:
        return "../" + "/".join(quote(x) for x in p.relative_to(HERE.parent).parts)


def medal_key(key, name):
    key = (key or "").strip()
    if key and (MEDALS / (key + ".png")).exists() or key and (MEDALS / (key + ".jpg")).exists():
        return key
    low = name.lower()
    for w, k in MEDAL_WORDS:
        if w in low:
            return k
    return ""


def parse_card(pid, text):
    title, short, sections, cur = "", "", {}, None
    for ln in text.splitlines():
        if ln.startswith("# ") and not title and cur is None:
            title = ln[2:].strip(); continue
        if cur is None and ln.lower().startswith("кратко:"):
            short = ln.split(":", 1)[1].strip(); continue
        if ln.startswith("## "):
            cur = ln[3:].strip(); sections[cur] = []; continue
        if cur is not None:
            sections[cur].append(ln)
    card = {"short": short, "life": "", "war": None, "ww1": "", "sources": "", "captions": {}}
    life_parts = []
    for name, lines in sections.items():
        low = name.lower()
        if low.startswith("жизнь"):
            life_parts.insert(0, md(lines))
        elif "первая мировая" in low or "1914" in low:  # своя вкладка «Война 1914–1918»
            card["ww1"] = md(lines)
        elif low.startswith("война"):
            card["war"] = parse_war(pid, lines)
        elif low.startswith("фото"):
            for ln in lines:
                m = re.match(r"^\s*-\s*(.+?)\s*\|\s*(.+)$", ln)
                if m:
                    parts = [x.strip() for x in m.group(2).split(" | ")]
                    card["captions"][photo_key(m.group(1))] = {"cap": parts[0], "credit": " | ".join(parts[1:])}
        elif low.startswith("источник"):
            card["sources"] = md(lines)
        else:
            life_parts.append(f"<h4>{inline(name)}</h4>" + md(lines))
    card["life"] = "".join(life_parts)
    return card


def parse_war(pid, lines):
    war = {"facts": [], "intro": "", "path": [], "path_note": "", "awards": [], "docs": [], "more": ""}
    subs, cur, head = {}, None, []
    for ln in lines:
        if ln.startswith("### "):
            cur = ln[4:].strip(); subs[cur] = []; continue
        (subs[cur] if cur else head).append(ln)
    rest = []
    for ln in head:
        m = re.match(r"^\s*-\s*([^:]{2,40}):\s*(.+)$", ln)
        if m:
            war["facts"].append([m.group(1).strip(), inline(m.group(2).strip())])
        else:
            rest.append(ln)
    war["intro"] = md(rest)
    for name, sl in subs.items():
        low = name.lower()
        if low.startswith("боевой"):
            note = []
            for ln in sl:
                m = re.match(r"^\s*-\s*\*\*(.+?)\*\*\s*[—–-]\s*(.+)$", ln)
                if m:
                    war["path"].append([inline(m.group(1)), inline(m.group(2))])
                elif re.match(r"^\s*-\s+", ln):
                    war["path"].append(["", inline(re.sub(r"^\s*-\s+", "", ln))])
                else:
                    note.append(ln)
            war["path_note"] = md(note)
        elif low.startswith("наград"):
            for ln in sl:
                if not re.match(r"^\s*-\s+", ln):
                    continue
                f = [x.strip() for x in re.sub(r"^\s*-\s+", "", ln).split(" | ")]
                f += [""] * (5 - len(f))
                key, name, date, order, text = f[0], f[1], f[2], f[3], " | ".join(f[4:]).strip(" |")
                k = medal_key(key, name)
                img = ""
                if k:
                    for ext in (".png", ".jpg"):
                        if (MEDALS / (k + ext)).exists():
                            img = rel_url(MEDALS / (k + ext))
                if not img:
                    WARN.append(f"{pid}: нет картинки награды «{name}»")
                war["awards"].append({"name": inline(name), "date": inline(date if date != "—" else ""),
                                      "order": inline(order if order != "—" else ""), "text": inline(text), "img": img})
        elif low.startswith("документ"):
            for ln in sl:
                m = re.match(r"^\s*-\s*(.+?)\s*(?:\|\s*(.+))?$", ln)
                if not m:
                    continue
                fn, cap = m.group(1).strip(), (m.group(2) or "").strip()
                p = DOCS / fn
                if not p.exists():
                    WARN.append(f"{pid}: не найден документ «{fn}»"); continue
                war["docs"].append({"src": rel_url(p), "cap": cap or fn})
        else:
            war["more"] += f"<h4>{inline(name)}</h4>" + md(sl)
    return war


def photo_key(name):
    """Ключ подписи: имя файла без расширения картинки (расширение могли поправить с .jpg на .png)."""
    n = name.strip()
    s = Path(n).suffix.lower()
    return n[: -len(s)] if s in IMG_EXT else n


def photos_of(pid, captions):
    """Фото человека. Семейные — подпись «Семейный архив…» или без подписи; остальные (Викисклад, PastVu, музеи) — «фото того времени», портретом не становятся."""
    res, stems = [], set()
    if PHOTOS.exists():
        for d in PHOTOS.iterdir():
            if d.is_dir() and (d.name == pid or d.name.startswith(pid + " ")):
                fs = sorted([f for f in d.iterdir() if f.suffix.lower() in IMG_EXT],
                            key=lambda f: (0 if f.stem.lower() == "портрет" else 1, f.name.lower()))
                for f in fs:
                    stems.add(photo_key(f.name))
                    c = captions.get(photo_key(f.name)) or {}
                    credit = c.get("credit", "")
                    res.append({"src": rel_url(f), "cap": c.get("cap", ""), "credit": credit,
                                "era": bool(credit) and not credit.lower().startswith("семейный архив")})
    WAITING.extend(f"{pid}: {k}" for k in captions if k not in stems)
    return res


def places_of():
    """Карточки мест рода (папка «места»): те же разделы, что у людей; «## Источники» — отдельной вкладкой."""
    res = []
    for f in sorted(PLACES.glob("*.md")) if PLACES.exists() else []:
        title, short, secs, cur = f.stem, "", [], None
        for ln in f.read_text(encoding="utf-8").splitlines():
            if ln.startswith("# ") and cur is None:
                title = ln[2:].strip(); continue
            if cur is None and ln.lower().startswith("кратко:"):
                short = ln.split(":", 1)[1].strip(); continue
            if ln.startswith("## "):
                cur = [ln[3:].strip(), []]; secs.append(cur); continue
            if cur is not None:
                cur[1].append(ln)
        res.append({"id": f.stem, "title": title, "short": inline(short),
                    "about": "".join(f"<h4>{inline(n)}</h4>" + md(ls) for n, ls in secs if not n.lower().startswith("источник")),
                    "sources": "".join(md(ls) for n, ls in secs if n.lower().startswith("источник"))})
    return res


def life_years(dates):
    """Годы рождения и смерти из поля dates. «около 1885–1893», «1926–1928?» — это годы рождения (слитное тире);
    « — » с пробелами — годы жизни; «в 1923 — …» — не рождение; «† 1971», «† до 2024» — смерть."""
    s = (dates or "").strip()
    ys = [int(y) for y in re.findall(r"(1[6-9]\d\d|20[0-2]\d)", s)]
    if not ys or re.match(r"^(в|после|умер)\b", s):
        return None, None
    if s.startswith("†"):
        return None, ys[0]
    if re.search(r"\d{4}\s*[–-]\s*\d{4}", s) and " — " not in s:   # диапазон года рождения
        return ys[0], None
    if " — " in s and len(ys) > 1:
        return ys[0], ys[-1]
    return ys[0], None


def check_photo_years(P, par, people):
    """«Фото того времени» должно быть снято при жизни человека: не раньше рождения и не позже смерти.
    Без даты рождения — оценка по родителям (не раньше чем через 15 лет после рождения старшего из них)."""
    born, died = {}, {}
    for k, v in P.items():
        born[k], died[k] = life_years(v.get("dates"))
    for _ in range(5):
        for k in P:
            if born[k] is None:
                ps = [born[p] for p in par[k] if p in born and born[p]]
                if ps:
                    born[k] = max(ps) + 15
    for k, pe in people.items():
        for ph in pe["photos"]:
            if not ph["era"]:
                continue
            name = Path(unquote(ph["src"])).stem
            text = name + " " + ph["cap"]
            if "обр." in text:          # «Мосина обр. 1891-30» — год модели оружия, не снимка
                continue
            ys = [int(y) for y in re.findall(r"(1[6-9]\d\d|20[0-2]\d)", text)]
            if not ys:
                continue
            if born[k] and max(ys) < born[k]:
                WARN.append(f"{k}: фото «{name}» снято до рождения (≈{born[k]}) — отдать родителям или старшим")
            if died[k] and min(ys) > died[k]:
                WARN.append(f"{k}: фото «{name}» снято после смерти ({died[k]}) — отдать младшим")


def build():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    merged = {k for k, v in data["people"].items() if v.get("merged_into")}
    P = {k: v for k, v in data["people"].items() if k not in merged}
    root = data["root"]
    par = {k: [x[0] for x in v.get("parents", [])] for k, v in P.items()}
    link = {k: {x[0]: x[1] for x in v.get("parents", [])} for k, v in P.items()}

    direct = {}

    def walk(pid, g):
        direct[pid] = {"gen": g}
        ps = [p for p in par[pid] if p in P]
        if len(ps) >= 2:
            direct[pid]["father"], direct[pid]["mother"] = ps[0], ps[1]
            walk(ps[0], g + 1); walk(ps[1], g + 1)
        elif len(ps) == 1:
            direct[pid]["single"] = ps[0]
            walk(ps[0], g + 1)
    walk(root, 0)
    for pid, d in list(direct.items()):
        if "father" in d:
            direct[d["father"]]["role"] = "h"; direct[d["mother"]]["role"] = "w"
        elif "single" in d:
            direct[d["single"]]["role"] = "s"
    direct[root]["role"] = "root"

    branch = {}

    def paint(pid, b):
        branch[pid] = b
        d = direct[pid]
        for k in ("father", "mother", "single"):
            if k in d:
                paint(d[k], b)
    for pid in direct:
        branch[pid] = "core"
    for r, (b, _, _) in BRANCHES.items():
        if r in direct:
            paint(r, b)

    placed = set(direct)
    sibs, side = {}, {}
    for pid, d in direct.items():
        ps = set(par[pid])
        if ps:
            sibs[pid] = [c for c in P if c not in direct and par[c] and set(par[c]) <= ps and not P[c].get("offtree")]
            for c in sibs[pid]:
                branch[c] = branch[pid]; placed.add(c)
    below = {"spouses": [s for s in P[root].get("spouses", []) if s in P and s not in placed], "kids": []}
    placed.update(below["spouses"])
    below["kids"] = [c for c in P if c not in placed and root in par[c] and set(par[c]) <= {root, *below["spouses"]}]
    placed.update(below["kids"])
    for pid in direct:
        for s in P[pid].get("spouses", []):
            if s in placed:  # пара уже нарисована (Борис и Акулина) или это жена корня
                continue
            kids = [c for c in P if c not in direct and c not in placed and set(par[c]) == {pid, s}]
            side.setdefault(pid, []).append({"spouse": s, "kids": kids})
            for c in [s] + kids:
                branch[c] = branch[pid]; placed.add(c)
    up = {}
    for pid in direct:
        for grp in side.get(pid, []):
            s = grp["spouse"]
            ps = [p for p in par[s] if p in P and p not in placed]
            if not ps:
                continue
            sb = [c for c in P if c != s and c not in placed and par[c] and set(par[c]) <= set(ps)]
            up[s] = {"parents": ps, "sibs": sb}
            for c in ps + sb:
                branch[c] = branch[pid]; placed.add(c)
    def spouses_of(c):
        own = [s for s in P[c].get("spouses", []) if s in P]
        return own + [o for o, v in P.items() if c in v.get("spouses", []) and o not in own]

    def grow(c):
        sp = [s for s in spouses_of(c) if s not in placed]
        placed.update(sp)
        kids = [k for k in P if k not in placed and c in par[k] and set(par[k]) <= {c, *spouses_of(c)}]
        placed.update(kids)
        for x in sp + kids:
            branch[x] = branch[c]
        if sp or kids:
            under[c] = {"spouses": sp, "kids": kids}
        for k in kids:
            grow(k)
    under = {}
    for c in ([c for pid in direct for c in sibs.get(pid, [])] + [k for pid in direct for g in side.get(pid, []) for k in g["kids"]]
              + [c for u in up.values() for c in u["sibs"]]):
        grow(c)
    for k in P:
        if k not in placed and P[k].get("offtree"):
            branch[k] = P[k].get("branch", "core")  # «не на схеме»: только карточка и строка в общем списке
        elif k not in placed:
            WARN.append(f"{k} ({P[k].get('surname')} {P[k].get('name')}) — не нашлось места на древе")

    fam = {}
    for k in P:
        ps = [p for p in par[k] if p in P]
        ch = [c for c in P if k in par[c]]
        sp = []
        for c in ch:
            for p in par[c]:
                if p != k and p in P and p not in sp:
                    sp.append(p)
        for s in P[k].get("spouses", []):
            if s not in sp:
                sp.insert(0, s)
        for o, v in P.items():
            if k in v.get("spouses", []) and o not in sp:
                sp.append(o)
        full = [c for c in P if c != k and ps and set(par[c]) == set(ps)]
        half = [c for c in P if c != k and ps and c not in full and set(par[c]) & set(ps)]
        fam[k] = {"parents": ps, "spouses": sp, "children": ch, "sibs": full, "half": half}

    cards = {}
    for f in sorted(CARDS.glob("*.md")) if CARDS.exists() else []:
        pid = f.stem.split(" ")[0]
        if pid in P:
            cards[pid] = parse_card(pid, f.read_text(encoding="utf-8"))
        elif pid in merged:
            continue
        else:
            WARN.append(f"карточка «{f.name}»: нет человека {pid} в люди.json")
    people = {}
    for k, v in P.items():
        c = cards.get(k) or {"short": "", "life": "", "war": None, "ww1": "", "sources": "", "captions": {}}
        if k not in cards:
            WARN.append(f"{k}: нет файла карточки в «карточки/»")
        ph = photos_of(k, c["captions"])
        people[k] = {
            "surname": v.get("surname", ""), "name": v.get("name", ""), "maiden": v.get("maiden", ""),
            "rel": v.get("rel", ""), "dates": v.get("dates", ""), "place": v.get("place", ""),
            "status": v.get("status", "unk"), "short": inline(c["short"]) if c["short"] else inline(v.get("note", "")),
            "life": c["life"], "war": c["war"], "ww1": c["ww1"], "sources": c["sources"], "photos": ph,
            "branch": branch.get(k, "core"), "offtree": bool(v.get("offtree")),
        }
    check_photo_years(P, par, people)
    branches = {b: {"name": n, "color": col} for _, (b, n, col) in BRANCHES.items()}
    branches[CORE[0]] = {"name": CORE[1], "color": CORE[2]}
    roots = {b: r for r, (b, _, _) in BRANCHES.items() if r in direct}
    months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    t = datetime.date.today()
    return {
        "root": root, "people": people, "direct": direct, "link": link, "sibs": sibs, "side": side, "up": up, "under": under, "below": below,
        "fam": fam, "branches": branches, "branchRoots": roots, "genLabels": GEN_LABELS, "check": data.get("check", []),
        "places": places_of(),
        "date": f"{t.day} {months[t.month - 1]} {t.year} года",
    }


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    D = build()
    tpl = (HERE / "шаблон_схемы.html").read_text(encoding="utf-8")
    page = tpl.replace("/*__DATA__*/null", json.dumps(D, ensure_ascii=False)).replace("__DATE__", D["date"])
    OUT_HTML.write_text(page, encoding="utf-8")
    nwar = sum(1 for p in D["people"].values() if p["war"])
    nww1 = sum(1 for p in D["people"].values() if p["ww1"])
    nph = sum(len(p["photos"]) for p in D["people"].values())
    print(f"HTML: {OUT_HTML.name} — людей {len(D['people'])}, с вкладкой «Война 1941–1945» {nwar}, «Война 1914–1918» {nww1}, фото {nph}")
    for w in WARN:
        print("  ⚠", w)
    if WAITING:
        print(f"  (подписей к фото без самих картинок — {len(WAITING)}: картинки ещё не положены в папки «фото/…»)")
    if "--без-картинки" in sys.argv:
        return
    prof = Path(tempfile.mkdtemp(prefix="chrome_schema_"))
    base = [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
            f"--user-data-dir={prof}", "--virtual-time-budget=6000"]
    url = OUT_HTML.as_uri() + "?static=1"
    try:
        dump = subprocess.run(base + ["--dump-dom", url], capture_output=True, timeout=120)
        m = re.search(rb'data-stage-w="(\d+)" data-stage-h="(\d+)"', dump.stdout)
        w, h = (int(m.group(1)), int(m.group(2))) if m else (3200, 3000)
        un = re.search(rb'data-unplaced="([^"]*)"', dump.stdout)
        if un and un.group(1):
            print("  ⚠ без места на древе (карточка уехала в угол):", un.group(1).decode())
        subprocess.run(base + [f"--window-size={w},{h}", f"--screenshot={OUT_PNG}", url],
                       check=True, timeout=180, capture_output=True)
        print("PNG:", OUT_PNG.name, f"{w}×{h}")
        subprocess.run(base + ["--no-pdf-header-footer", f"--print-to-pdf={OUT_PDF}", url],
                       check=True, timeout=180, capture_output=True)
        print("PDF:", OUT_PDF.name, OUT_PDF.stat().st_size // 1024, "КБ")
    except Exception as e:
        print("картинку и PDF собрать не удалось:", e)
    finally:
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    main()
