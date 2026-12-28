"""WhatsApp mesajlarını onay bekleyen fiş taslaklarına çevirir.

Okuyucu tahmin eder, karar vermez: emin olmadığı her şeyi `uyari` olarak yazar.
"""
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def fold(s):
    """Türkçe harf ve büyük/küçük farkını yok sayan karşılaştırma metni."""
    s = (s or "").replace("İ", "i").replace("I", "ı").lower()
    s = unicodedata.normalize("NFC", s).replace("i̇", "i")
    return s.translate(_FOLD)


def key(s):
    return re.sub(r"[^a-z0-9]", "", fold(s))


# ---------------------------------------------------------------- sohbet dosyası
_IOS = re.compile(r"^\[(\d{1,2})[./](\d{1,2})[./](\d{2,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))?\] (.*)$")
_ANDROID = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{2,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))? - (.*)$")
_HIDDEN = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def read_chat(text):
    """Dışa aktarılmış sohbeti [{zaman, gonderen, metin, sira}] listesine çevirir.

    Aynı mesajın dosyada birden çok geçmesi tek sayılır.
    """
    out = []
    for line in _HIDDEN.sub("", text).replace("\r", "").split("\n"):
        m = _IOS.match(line) or _ANDROID.match(line)
        if m:
            d, mo, y, h, mi, s, rest = m.groups()
            y = int(y) + (2000 if int(y) < 100 else 0)
            try:
                t = datetime(y, int(mo), int(d), int(h), int(mi), int(s or 0))
            except ValueError:
                continue
            who, sep, body = rest.partition(": ")
            if not sep:
                out.append(None)  # sistem bildirimi
                continue
            who = re.sub(r"\s+", " ", who.replace("~", "")).strip()
            out.append({"zaman": t, "gonderen": who, "metin": body})
        elif out and out[-1]:
            out[-1]["metin"] += "\n" + line
    seen, order, res = set(), Counter(), []
    for m in filter(None, out):
        m["metin"] = m["metin"].replace("<Bu mesaj düzenlendi>", "").strip()
        k = (m["gonderen"], m["zaman"], m["metin"])
        if k in seen:
            continue
        seen.add(k)
        m["sira"] = order[k[:2]]
        order[k[:2]] += 1
        res.append(m)
    return res


_SKIP = re.compile(r"dahil edilmedi|bu mesaj silindi|bu mesaji sildiniz|ayarlarini|uctan uca sifreli|"
                   r"gruba (ekle|katil)|grubu olustur|<medya|gruptan (ayril|cik)")

# ---------------------------------------------------------------- sayı ve birim
_WORDS = {"bir": 1, "iki": 2, "uc": 3, "dort": 4, "bes": 5, "alti": 6, "yedi": 7, "sekiz": 8,
          "dokuz": 9, "on": 10, "yarim": .5, "tam": 1}
_NUM = r"\d+(?:[.,]\d+)?"
_W = "|".join(_WORDS)
_UNITS = [("Saat", r"saat\w*"), ("Sefer", r"sefer\w*|araba(?!s)\w*"),
          ("Yevmiye", r"yevmiye\w*|yovmiye\w*|gun"), ("Tır", r"tir"),
          ("Kamyonet", r"kamyonet"), ("Kamyon", r"kamyon")]
_U = "|".join(f"(?P<u{i}>{p})" for i, (_, p) in enumerate(_UNITS))
QTY = re.compile(rf"(?<![\w.,/])\(?(?P<n>{_NUM}|(?:{_W})\b)\)?\s*(?P<h>bucuk)?\s*[.)]?\s*(?:tam\s+)?(?:{_U})\b")
# "Mazot 85 litre", "480 litre mazot", "(72) lt yakıt"
FUEL = re.compile(rf"\(?({_NUM})\)?\s*(?:litre|lıtre|iitre|lt|l)\b")
_BARE_YEVMIYE = re.compile(r"\by[eo]vmiye\w*")

_AY = {fold(a): i + 1 for i, a in enumerate(
    "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split())}
_GUN = r"(?:pazartesi|sali|carsamba|persembe|cumartesi|cuma|pazar)"
_D_NUM = re.compile(rf"(?<![\d.,])(\d{{1,2}})\s?[./ -]\s?(\d{{1,2}})\s?[./ -]\s?(20\d\d|\d\d)(?![\d.,])\s*(?:{_GUN})?")
_D_DAY = re.compile(rf"(?<!\d)(\d{{1,2}})[./ ](\d{{1,2}})\s+{_GUN}")
_D_TXT = re.compile(rf"(?<!\d)(\d{{1,2}})\s*({'|'.join(_AY)})\b(?:\s+20\d\d)?(?:\s+{_GUN}\w*)?(?:\s+tarihinde)?")

# ---------------------------------------------------------------- makine
_PLATE = re.compile(r"(?<![a-z0-9])(?:34\s?)(?!lt|ton|no|den|tl)([a-z]{1,3})\s?(?:(\d{2})\s(\d{2})|(\d{2,4}))(?!\d)")
_MACHINES = [
    (r"\bu\s?-?\(?(17|25|35|36|55)\b\)?", lambda m: f"U{m[1]}"),
    (r"\bsany\b", "SANY"),
    (r"\bdoosan\W*\(?(140|225)|\(?(140|225)\)?\s*(?:lik\s*)?doosan", lambda m: f"Doosan {m[1] or m[2]}"),
    (r"\(?\b(?:dx\s?)?(225)\)?\s*(?:yeni |eski )?k[au]to?", lambda m: "Kato 225"),
    (r"\bdoosan\b", "Doosan"),
    (r"\bjcb\b", "JCB Kepçe"), (r"\bvinc\w*", "Vinç"), (r"\bmanitou\b(?!cu)", "Manitou"),
    (r"\blowbed\b", "Lowbed"),
    (r"\(?\b(\d+(?:[.,]\d)?)\)?\s*to(?:n|k)l?uk\b", lambda m: f"{m[1]} Tonluk"),
    (r"\bmini k[au]to\b", "Mini Kato"),
    (r"\byeni (?:kato|makin\w)", "Yeni Kato"), (r"\beski (?:kato|makin\w)", "Eski Kato"),
    (r"\bkamyonet(?:le|e)?\b", "Kamyonet"), (r"\bhidromek\b", "Hidromek"),
    (r"\begea\b", "Egea"), (r"\bkepc?e\b", "JCB Kepçe"),
]
_MACHINES = [(re.compile(p), v) for p, v in _MACHINES]

# ---------------------------------------------------------------- iş türü (ilk eşleşen kazanır)
_JOBS = [(re.compile(p), v) for p, v in [
    (r"kuyu", "Kuyu Kazma"), (r"kirim|kirma\b|kirici", "Kırım"),
    (r"cop\b|dal budak|agac dal", "Çöp Alımı"),
    (r"moloz|muloz|boloz", "Moloz"),
    (r"\b(micir|kum|gravak|gurovak|stabilize|mavi tas)\w*.*(nakli|sefer)|sefer.*\b(micir|kum\b|gravak|gurovak|stabilize|mavi tas)", "Malzeme Nakliyesi"),
    (r"h[ae]r?fr?iyat|camur|dokum|dokul|dolgu.*sefer|sefer.*dolgu", "Hafriyat"),
    (r"nakli|cekme|tasindi.*sefer", "Nakliye"),
    (r"kanal", "Kanal Kazma"), (r"tesviye|serme|siyirma|duzenle|yol yap", "Tesviye"),
    (r"dolgu", "Dolgu"), (r"temizl|supur", "Temizlik"),
    (r"yukle", "Yükleme"), (r"aktar", "Aktarma"),
    (r"indir|verildi|veril|cikar|tasin|tasi|konuldu|koyuldu|montaj", "Malzeme Taşıma/İndirme"),
    (r"kaz", "Kazı"),
]]
_WORK = re.compile(r"calis|yukle|indir|kaz|tasi|dokul|dokum|sefer|moloz|hafriyat|harfiyat|verildi|yapildi|nakli|"
                   r"tesviye|temizl|serme|dolgu|aktar|kirim|alindi")
_MONEY = re.compile(r"\b\d+\s*(bin|tl|lira)\b")

_DUMPS = [(re.compile(p), v) for p, v in [
    (r"\bbol+[iu]c\w*", "Bolluca"), (r"\bcebec\w*", "Cebeci"), (r"\bdepo(?:ya|muza)\b", "Depo"),
    (r"\bibb\b.*odayer\w*|\bodayer\w*.*ibb", "İBB Odayeri"), (r"\btayakad\w*", "Tayakadın"),
]]

_STOP = set("""ve ile de da den dan icin bir iki uc dort bes alti sefer saat yevmiye gun tir kamyon kamyonet kamyonetle
araba adet jcb kepce kepcı vinc manitou sany lowbed kato kubat kubato makine makina ekskavator mini eski yeni
moloz hafriyat harfiyat cop kum micir tas toprak alci alcipan fayans tugla demir palet kalip iskele cam mobilya
mermer cimento profil boluca bolluca cebeci depo depoya depodan santiye santiyeden santiyesi dokum dokuldu
alindi verildi yapildi calisildi calisma calismasi calisti indirildi indirme yukleme yuklendi tasima tasindi kazma
tesviye serme temizlik temizleme toplama mazot litre lt yakit nakliye nakliyesi bucuk tam yarim toplam bugun dun
numara no ton tonluk aldim attim ben sonra once oradan ordan insaati insaatinda tarihinde saha ici yol kuyu cephe
dolgu aktarma gravak gurovak cimento ytong camur bosalttik bosalttim getirildi goturuldu
yil al gotur geldi dolu dokom doktum toplami bizi biri bolica buradan burdan oraya kendi arasi yani yanina karsi karsisi
pazartesi sali carsamba persembe cuma cumartesi pazar arakik aralik bin para parasi nakit pesin""".split())


# Yer adı tek başına müşteri sayılmaz; yanında başka ad varsa atlanır
_PLACES = set("""kemerburgaz kemer gokturk alibeykoy arnavutkoy sultangazi basdere davutpasa caglayan bahcesehir eyup
basaksehir halkali maslak zeytinburnu yenibosna yesilpinar karadolap bagcilar kucukkoy hasdal terkos dursunkoy
odayeri kasimpasa tarabya silivri bogazkoy istanbul ihsaniye karaburun ciftalan orcunlu""".split())
_KEEP = {("kemer", "country")}


def is_place(w):
    return any(w == p or (w.startswith(p) and w[len(p):] in _CASE) for p in _PLACES)


_CASE = {"", "a", "e", "da", "de", "ta", "te", "dan", "den", "tan", "ten", "in", "nin", "un", "deki", "daki", "ya", "ye"}


def _find_machine(f):
    best = None
    m = _PLATE.search(f)
    if m:
        return f"34 {m[1].upper()} {m[4] or m[2] + m[3]}", m.span()
    m = re.search(r"\b(fy|ul)\s?(\d\d)\s?(\d\d)\b", f)
    if m:
        return f"34 {m[1].upper()} {m[2]}{m[3]}", m.span()
    for i, (p, v) in enumerate(_MACHINES):
        m = p.search(f)
        if m and (best is None or m.start() < best[1][0]):
            best = (v(m) if callable(v) else v), m.span()
    return best


def _dates(f, sent):
    """Metindeki tarihleri bulur. (tarih | None, kalan metin, uyarılar)"""
    warn, found = [], []

    def ok(y, mo, d):
        try:
            v = date(y, mo, d)
        except ValueError:
            return None
        return v

    def take(m, y, mo, d):
        v = ok(y, mo, d)
        if not v:
            return m[0]
        if v > sent.date() or v < sent.date() - timedelta(days=45):
            warn.append(f"Mesajdaki tarih ({v:%d.%m.%Y}) gönderim gününden uzak")
        else:
            found.append(v)
        return " " * len(m[0])

    def year(mo, d):
        v = ok(sent.year, mo, d)
        return sent.year - 1 if v and v > sent.date() else sent.year

    f = _D_NUM.sub(lambda m: take(m, int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[2]), int(m[1])), f)
    f = _D_DAY.sub(lambda m: take(m, year(int(m[2]), int(m[1])), int(m[2]), int(m[1])), f)
    f = _D_TXT.sub(lambda m: take(m, year(_AY[m[2]], int(m[1])), _AY[m[2]], int(m[1])), f)
    if not found and re.search(r"\bdun\b", f):
        found.append(sent.date() - timedelta(days=1))
    if len(set(found)) > 1:
        warn.append("Mesajda birden çok gün var")
    return (found[0] if found else None), f, warn


def _mask(f):
    """Plaka, tonaj ve adres numaralarını miktar sanılmasın diye siler (uzunluk korunur)."""
    blank = lambda m: " " * len(m[0])
    f = _PLATE.sub(blank, f)
    f = re.sub(r"\b\d+\s*(?:numara\w*|no)\b", blank, f)
    f = re.sub(r"\b(?:fy|ul|ga)\s?\d\d\s?\d\d\b", blank, f)
    f = re.sub(r"(\b(?:no|numara)\s*)(\d+)(?!\s*(?:sefer|saat))\b", lambda m: m[1] + " " * len(m[2]), f)
    return re.sub(r"(\broo?f(?: ?yapi)?\s*)(\d{3})\b", lambda m: m[1] + " " * len(m[2]), f)


def _only_machine(f):
    """Satır yalnızca makine/plaka adından mı oluşuyor?"""
    f = _mask(f)
    for p, _ in _MACHINES:
        f = p.sub(" ", f)
    return not re.sub(r"\b(kato|kubato?|ekskavator|makin[ea]|yeni|eski|tir|ile|kamyon)\b|[\W_]", "", f)


def _qty(m):
    raw = m["n"]
    n = _WORDS[raw] if raw in _WORDS else float(raw.replace(",", "."))
    if m["h"]:
        n += .5
    unit = next(_UNITS[i][0] for i in range(len(_UNITS)) if m[f"u{i}"])
    return n, unit


def _absurd(n, unit):
    return n * 4 % 1 != 0 or n > {"Saat": 24, "Sefer": 40, "Yevmiye": 10}.get(unit, 20)


def match_name(f, names):
    """names: {katlanmış ifade: ad}. En uzun ifade kazanır; Türkçe ekler serbesttir."""
    for phrase in sorted(names, key=len, reverse=True):
        if len(phrase) < 3:
            continue
        # son harf yumuşayabilir: mimarlık -> mimarlığa, grup -> gruba
        soft = {"k": "[kg]", "p": "[pb]", "t": "[td]"}.get(phrase[-1])
        body = re.escape(phrase[:-1] if soft else phrase).replace(r"\ ", r"\s*") + (soft or "")
        if re.search(r"(?<!\w)" + body + (r"\w{0,5}(?!\w)" if len(phrase) > 3 else r"(?!\w)"), f):
            return names[phrase]
    return None


def _hint(f):
    f = QTY.sub(" ", f)
    m = _find_machine(f)
    if m:
        f = f[:m[1][0]] + " " + f[m[1][1]:]
    words = re.findall(r"[a-z]{2,}", re.sub(r"['’][a-z]+", "", f))
    words = [w for w in words if w not in _STOP and not re.match(r"s[ae]n?t[iı]?y|dokul|dokum|bosal", w)]
    if tuple(words[:2]) not in _KEEP:
        rest = [w for w in words if not is_place(w)]
        words = rest or words
    return " ".join(words[:2])


def parse_message(text, sent, firmalar=None, varsayilan_makine=None):
    """Tek mesajı fiş taslaklarına böler.

    firmalar: {fold(ifade): şirket adı} (tanımlı şirketler + öğretilmiş eşleştirmeler)
    """
    firmalar = firmalar or {}
    f_all = fold(text)
    if not text.strip() or (_SKIP.search(f_all) and len(text) < 160 and not FUEL.search(f_all) and not QTY.search(f_all)):
        return []

    day, machine, res = None, None, []

    def flush(lines, lines_f, mac):
        pf = " ".join(lines_f)
        work = _WORK.search(pf) and not _MONEY.search(pf)
        res.append({"tur": "is" if work else "not", "tarih": day, "makine": mac or machine, "miktar": None,
                    "birim": None, "metin": " / ".join(lines), "_f": pf,
                    "uyari": ["Miktar yazılmamış"] if work else []})

    for block in re.split(r"\n\s*\n", text):
        cur, prefix, prefix_f, prefix_machine = None, [], [], None
        for raw in block.split("\n"):
            raw = re.sub(r"(\d)\s+([.,])(\d)", r"\1\2\3", re.sub(r"\.{2,}", " ", raw)).strip()
            if not raw:
                continue
            f = fold(raw)
            if len(f) != len(raw):  # konum eşliği bozulursa katlanmış metni kullan
                raw = f
            if _SKIP.search(f):
                raw = re.sub(r"(görüntü|video|ses|belge|çıkartma)?\s*dahil edilmedi", "", raw).strip()
                f = fold(raw)
                if not raw:
                    continue
            d, f, w_date = _dates(f, sent)
            if d:
                day, cur = d, None
            if not f.strip(" .,-:"):
                continue
            fuel_line = re.search(r"mazot|yakit", f)
            found = _find_machine(f)
            here = found[0] if found else None
            if found and _only_machine(f):
                machine, cur = here, None
                continue  # yalnızca plaka/makine başlığı
            if found and fuel_line and re.match(r"\W*(tir)?\W*(den|dan)\b", f[found[1][1]:]):
                here = None  # "34 XX 1234'den 100 lt aldım": yakıtın kaynağı, makine değil
            if here:
                if prefix and prefix_machine:
                    flush(prefix, prefix_f, prefix_machine)
                    prefix, prefix_f = [], []
                cur, prefix_machine = None, here
                if here != "Kamyonet":  # kamyonet genelde tek işe özel yazılıyor
                    machine = here

            base = {"tarih": day, "makine": here or (prefix and prefix_machine) or machine, "uyari": list(w_date)}
            f = _mask(f)

            # --- mazot
            if fuel_line:
                cur = None
                fm = FUEL.search(f)
                if fm:
                    res.append(dict(base, tur="mazot", miktar=float(fm[1].replace(",", ".")), birim="Litre", metin=raw))
                    f = f[:fm.start()] + " " * (fm.end() - fm.start()) + f[fm.end():]
                    if not QTY.search(f):
                        continue
                elif not QTY.search(f):
                    res.append(dict(base, tur="mazot", miktar=None, birim="Litre", metin=raw,
                                    uyari=base["uyari"] + ["Litre yazılmamış"]))
                    continue

            hits = [m for m in QTY.finditer(f)]
            if not hits:
                b = _BARE_YEVMIYE.search(f)
                if not b:
                    if cur is not None:      # devam satırı: önceki işin ayrıntısı
                        cur["metin"] += " / " + raw
                        cur["_f"] += " " + f
                    else:
                        prefix.append(raw)
                        prefix_f.append(f)
                    continue
                hits = [None]

            # Bir satırda birden çok miktar varsa her biri ayrı fiş.
            # "5 saat ... (2 tır)" gibi birimi farklı ikinci miktar tek iş sayılır, uyarı alır.
            units = [_qty(m)[1] for m in hits if m]
            split = len(hits) > 1 and len(set(units)) == 1
            groups = hits if split else hits[:1]
            cuts = [0]
            for a, b in zip(groups, groups[1:]):  # cümle bittiyse yeni iş cümle başından başlar
                dot = re.search(r"\.\s+(?!.*\.\s)", f[a.end():b.start()])
                cuts.append(a.end() + dot.end() if dot else b.start())
            for i, m in enumerate(groups):
                start = 0 if i == 0 else cuts[i]
                end = cuts[i + 1] if i + 1 < len(groups) else len(f)
                part, part_f = raw[start:end].strip(" ,.+"), f[start:end]
                n, unit = _qty(m) if m else (1.0, "Yevmiye")
                odd = _absurd(n, unit)
                it = dict(base, tur="is", miktar=n, birim=unit, metin=part, _f=part_f, uyari=list(base["uyari"]))
                if i == 0 and prefix:
                    it["metin"] = " / ".join(prefix + [part])
                    it["_f"] = " ".join(prefix_f + [part_f])
                if odd:
                    it["uyari"].append(f"Miktar olağan dışı görünüyor ({n:g} {unit})")
                if split:
                    it["uyari"].append("Tek satırdan bölündü")
                    it["_full"] = f
                    own = _find_machine(fold(part)) if i else None
                    if own:
                        it["makine"] = own[0]
                elif len(hits) > 1:
                    it["uyari"].append("Satırda birden çok miktar var")
                if re.search(r"\btoplam[i]?\b", f):
                    it["uyari"].append("“Toplam” yazıyor, çift sayım olabilir")
                res.append(it)
                cur = it
            prefix, prefix_f, prefix_machine = [], [], None
        if prefix:
            flush(prefix, prefix_f, prefix_machine)

    late = sent.hour < 5
    for it in res:
        f = it.pop("_f", fold(it["metin"]))
        full = it.pop("_full", f)
        if not it["tarih"]:
            it["tarih"] = sent.date() - timedelta(days=1 if late else 0)
            if late:
                it["uyari"].append("Gece yazılmış, önceki gün sayıldı")
        if not it["makine"]:
            it["makine"] = varsayilan_makine
        it["sirket"] = it["is_turu"] = it["dokum"] = it["ipucu"] = None
        if it["tur"] == "is":
            it["sirket"] = match_name(f, firmalar) or match_name(full, firmalar)
            it["is_turu"] = next((v for p, v in _JOBS if p.search(f)), None) or \
                next((v for p, v in _JOBS if p.search(full)), "Çalışma")
            it["dokum"] = next((v for p, v in _DUMPS if p.search(f)), None)
            if not it["sirket"]:
                it["ipucu"] = _hint(f) or _hint(full) or None
    return res


# ---------------------------------------------------------------- otomatik tanım önerileri
def similar(a, b):
    a, b = key(a), key(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def stem(h):
    """'mahir beyin' / 'mahir beye' -> 'mahir bey'"""
    return re.sub(r"\b(bey|abi|usta|insaat|yapi|kalfa)(?:y?[aei]|n?[iu]n|n?[dt][ae]n?|s?i)?\b", r"\1", h)


def link_company(hint, companies):
    """İpucundaki bütün kelimeler tek bir tanımlı şirkette geçiyorsa o şirket."""
    words = [w for w in stem(hint).split() if len(w) > 2]
    if not words or (len(words) == 1 and (len(words[0]) < 4 or is_place(words[0]))):
        return None
    hit = [c for c in companies
           if all(any(t.startswith(w) or (len(t) > 3 and w.startswith(t) and w[len(t):] in _CASE)
                      for t in re.findall(r"[a-z0-9]+", fold(c))) for w in words)]
    return hit[0] if len(hit) == 1 else None


def _title(s):
    up = lambda w: {"i": "İ", "ı": "I"}.get(w[0], w[0].upper()) + w[1:].replace("I", "ı").replace("İ", "i").lower()
    return " ".join(up(w) for w in s.split())


def group_hints(rows):
    """[(ipucu, örnek metin, adet)] -> birbirine benzeyenler tek öneri: [{ad, ifadeler, adet, ornek}]"""
    groups = []
    for h, sample, n in sorted(rows, key=lambda r: -r[2]):
        s = stem(h)
        g = next((g for g in groups if s == g["stem"] or (len(s) > 5 and similar(s, g["stem"]) >= .86)), None)
        if g:
            g["adet"] += n
            if s not in g["ifadeler"]:
                g["ifadeler"].append(s)
            continue
        m = re.search(r"\s+".join(map(re.escape, h.split())), fold(sample))
        raw = sample[m.start():m.end()] if m and len(fold(sample)) == len(sample) else h
        if stem(h) != h:  # ekli yazılmışsa eki at
            raw = " ".join(w[:len(x)] for w, x in zip(raw.split(), stem(h).split()))
        groups.append({"stem": s, "ad": _title(raw), "ifadeler": [s], "adet": n, "ornek": sample})
    return sorted(groups, key=lambda g: -g["adet"])
