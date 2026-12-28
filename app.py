import os
import re
import secrets
import zipfile
from datetime import date, datetime, timedelta
from functools import wraps
from io import BytesIO
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for)
from openpyxl import load_workbook
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import db
import exports
from db import commit, q
from parser import fold, group_hints, is_place, key, link_company, match_name, parse_message, read_chat, stem

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
LOCAL = os.environ.get("LOCAL") == "1"
app.secret_key = os.environ.get("SECRET_KEY") or (secrets.token_hex(32) if LOCAL else None)
if not app.secret_key:
    raise RuntimeError("SECRET_KEY tanımlı değil")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=not LOCAL,
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30), MAX_CONTENT_LENGTH=60 * 1024 * 1024)
app.teardown_appcontext(db.close)

TZ = ZoneInfo("Europe/Istanbul")
ILK_BASLANGIC = "2026-12-26"  # 25 Aralık 2026 Cuma dahil elle girildi
TABLES = {"companies": "Şirket", "employees": "Çalışan", "machines": "Makine", "jobs": "İş türü",
          "units": "Birim", "dump_sites": "Döküm yeri"}
UNITS = ["Saat", "Sefer", "Yevmiye", "Kamyon", "Kamyonet", "Tır"]
PAGE = 40


class Hata(Exception):
    """Kullanıcıya gösterilecek hata."""


# ------------------------------------------------------------------ yardımcılar
def today():
    return datetime.now(TZ).date()


def num(s, name="Sayı"):
    s = (s or "").strip().replace("₺", "").replace(" ", "")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    if not re.fullmatch(r"\d{1,10}(\.\d+)?", s):
        raise Hata(f"{name} anlaşılmadı: {s}")
    return round(float(s), 2)


def day(s, default=None):
    if not s:
        return default
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise Hata("Tarih anlaşılmadı")


def clean(s, n=200):
    return re.sub(r"\s+", " ", s or "").strip()[:n]


def names(table):
    assert table in TABLES
    return q(f"SELECT id, name FROM {table} WHERE name IS NOT NULL ORDER BY name")


def canon(table, name):
    """Yazım farkı varsa tanımlı adı döndürür: '34ul9492' -> '34 UL 9492'."""
    k = key(name)
    return next((r["name"] for r in names(table) if key(r["name"]) == k), None) if k else None


def ensure(table, name):
    name = clean(name)
    if not key(name):
        raise Hata(f"{TABLES[table]} boş olamaz")
    found = canon(table, name)
    if found:
        return q(f"SELECT id FROM {table} WHERE name=%s", (found,), one=True)["id"]
    return q(f"INSERT INTO {table}(name) VALUES (%s) ON CONFLICT (name) DO UPDATE SET name=EXCLUDED.name RETURNING id",
             (name,), one=True)["id"]


def ensure_sub(company_id, name):
    name = clean(name)
    if not key(name):
        return None
    for r in q("SELECT id, name FROM subcontractors WHERE company_id=%s", (company_id,)):
        if key(r["name"]) == key(name):
            return r["id"]
    return q("INSERT INTO subcontractors(company_id, name) VALUES (%s,%s) RETURNING id", (company_id, name), one=True)["id"]


def setting(k, default=None):
    r = q("SELECT value FROM app_settings WHERE key=%s", (k,), one=True)
    return r["value"] if r else default


def set_setting(k, v):
    q("INSERT INTO app_settings VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (k, v))


def list_price(company_id, machine_id, unit_id):
    """Şirkete özel fiyat varsa o, yoksa genel fiyat."""
    r = q("""SELECT price FROM prices WHERE machine_id=%s AND unit_id=%s AND (company_id=%s OR company_id IS NULL)
             ORDER BY company_id NULLS LAST LIMIT 1""", (machine_id, unit_id, company_id), one=True)
    return float(r["price"]) if r else None


app.jinja_env.filters.update(
    tl=exports.tl, qty=exports.qty, inp=lambda v: "" if v in (None, 0) or float(v) == 0 else exports.qty(v),
    gun=lambda d: d.strftime("%d.%m.%Y") if d else "", keyof=key,
    gunadi=lambda d: f"{d.day} " + "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()[d.month - 1]
    + " " + "Pazartesi Salı Çarşamba Perşembe Cuma Cumartesi Pazar".split()[d.weekday()])


# ------------------------------------------------------------------ oturum ve yetki
@app.before_request
def load_user():
    g.user = None
    if request.endpoint in ("static", "saglik"):
        return None
    if session.get("uid"):
        u = q("SELECT * FROM app_users WHERE id=%s AND active", (session["uid"],), one=True)
        if u and u["password_hash"][-16:] == session.get("pw"):
            g.user = u
        else:
            session.clear()
    if request.method == "POST":
        sent = request.form.get("csrf") or request.headers.get("X-CSRF", "")
        if not session.get("csrf") or not secrets.compare_digest(sent.encode(), session["csrf"].encode()):
            abort(400, "Sayfanın süresi dolmuş. Sayfayı yenileyip tekrar deneyin.")
    if g.user and g.user["must_change"] and request.endpoint not in ("sifre", "cikis"):
        return redirect(url_for("sifre"))
    return None


@app.context_processor
def ctx():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    n = 0
    if g.get("user") and g.user["role"] == "yonetici":
        n = q("SELECT count(*) n FROM slips WHERE status='bekliyor' AND kind='is'", one=True)["n"]
    return {"csrf": session["csrf"], "user": g.get("user"), "bekleyen": n, "bugun": today()}


@app.after_request
def headers(r):
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "same-origin"
    if request.endpoint != "static":
        r.headers["Cache-Control"] = "no-store"
    return r


def need(role):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.user:
                return redirect(url_for("giris"))
            if g.user["role"] != role:
                abort(403)
            return f(*a, **k)
        return w
    return deco


yonetici, calisan = need("yonetici"), need("calisan")


@app.errorhandler(Hata)
def hata(e):
    db.conn().rollback()
    if request.headers.get("X-CSRF"):
        return jsonify(ok=False, hata=str(e)), 400
    flash(str(e), "hata")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("ana"))


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def sayfa_hatasi(e):
    msg = {403: "Bu sayfayı açma yetkiniz yok.", 404: "Sayfa bulunamadı.", 413: "Dosya çok büyük.",
           500: "Beklenmeyen bir hata oldu. Kayıt yapılmadı."}.get(e.code, e.description)
    if request.headers.get("X-CSRF"):
        return jsonify(ok=False, hata=msg), e.code
    return f"<!doctype html><meta charset=utf-8><title>Hata</title><p>{msg}</p><p><a href='/'>Ana sayfaya dön</a>", e.code


@app.get("/saglik")
def saglik():
    return "ok"


_DUMMY = generate_password_hash("x")


@app.route("/giris", methods=["GET", "POST"])
def giris():
    if g.user:
        return redirect(url_for("ana"))
    if request.method == "POST":
        name, pw = fold(clean(request.form.get("ad"))), request.form.get("sifre", "")
        u = q("SELECT *, locked_until > now() AS locked FROM app_users WHERE username=%s FOR UPDATE", (name,), one=True)
        good = check_password_hash(u["password_hash"] if u else _DUMMY, pw)
        if u and u["locked"]:
            flash("Çok fazla yanlış deneme oldu. 10 dakika sonra tekrar deneyin.", "hata")
        elif u and good and u["active"]:
            q("UPDATE app_users SET fails=0, locked_until=NULL WHERE id=%s", (u["id"],))
            commit()
            session.clear()
            session.permanent = True
            session["uid"], session["pw"] = u["id"], u["password_hash"][-16:]
            return redirect(url_for("ana"))
        else:
            if u:
                q("""UPDATE app_users SET fails=CASE WHEN fails>=7 THEN 0 ELSE fails+1 END,
                     locked_until=CASE WHEN fails>=7 THEN now()+interval '10 minutes' ELSE locked_until END WHERE id=%s""", (u["id"],))
                commit()
            flash("Kullanıcı adı veya şifre yanlış.", "hata")
    return render_template("giris.html")


@app.post("/cikis")
def cikis():
    session.clear()
    return redirect(url_for("giris"))


@app.route("/sifre", methods=["GET", "POST"])
def sifre():
    if not g.user:
        return redirect(url_for("giris"))
    if request.method == "POST":
        new = request.form.get("yeni", "")
        if not check_password_hash(g.user["password_hash"], request.form.get("eski", "")):
            raise Hata("Mevcut şifre yanlış")
        if len(new) < 8:
            raise Hata("Yeni şifre en az 8 karakter olmalı")
        if new != request.form.get("tekrar"):
            raise Hata("Yeni şifreler aynı değil")
        if new == request.form.get("eski"):
            raise Hata("Yeni şifre eskisinden farklı olmalı")
        h = generate_password_hash(new)
        q("UPDATE app_users SET password_hash=%s, must_change=FALSE WHERE id=%s", (h, g.user["id"]))
        commit()
        session["pw"] = h[-16:]
        flash("Şifreniz değişti.", "tamam")
        return redirect(url_for("ana"))
    return render_template("sifre.html")


@app.get("/")
def ana():
    if not g.user:
        return redirect(url_for("giris"))
    return redirect(url_for("fisler" if g.user["role"] == "yonetici" else "islerim"))


# ------------------------------------------------------------------ fiş oluşturma
def phrases():
    d = {fold(r["name"]): r["name"] for r in names("companies")}
    d.update({r["phrase"]: r["name"] for r in q("SELECT phrase, name FROM aliases WHERE kind='sirket'")})
    return d


def subs_by_company():
    d = {}
    for r in q("SELECT c.name company, s.name FROM subcontractors s JOIN companies c ON c.id=s.company_id"):
        d.setdefault(r["company"], {})[fold(r["name"])] = r["name"]
    return d


def find_sub(text, company, firms, subs):
    """Metindeki taşeronu bulur: (şirket, taşeron, uyarı)."""
    f = fold(text)
    hits = [(c, s) for c, m in subs.items() if (s := match_name(f, m))]
    if not hits:
        return company, None, None
    for c, s in hits:  # hem şirket hem taşeron yazılmışsa kesin
        own = {p: n for p, n in firms.items() if n == c and p != fold(s)}
        if match_name(f, own):
            return c, s, None
    if company is None and len(hits) == 1:
        return hits[0][0], hits[0][1], "Şirket, taşerondan tahmin edildi"
    return company, None, None


def learn(slip, company):
    """Şirketi boş gelen fişte yazılan adı mesajdaki ifadeye bağlar; bekleyen benzer fişler de dolar.
    Dolu gelen şirketin değiştirilmesi istisna sayılır, öğrenilmiş eşleştirmeyi bozmaz."""
    phrase = stem(slip["hint"] or "")
    if slip["company"] or slip["source"] == "excel" or len(key(phrase)) < 4 or all(is_place(w) for w in phrase.split()):
        return 0
    if not q("INSERT INTO aliases VALUES ('sirket',%s,%s) ON CONFLICT DO NOTHING", (phrase, company)):
        return 0
    return rematch()


def auto_define(items):
    """Dosyanın tamamına bakıp kişi, makine ve bilinen şirketleri kendisi tanımlar. items: [(gönderen, taslak)]"""
    done = dict(kisi=0, makine=0, sirket=0)
    pend = {r["sender"] for r in q("SELECT DISTINCT sender FROM slips WHERE status='bekliyor' AND source='whatsapp'")}
    use = {}
    for who, it in items:
        if it["tur"] == "is" and it["makine"]:
            c = use.setdefault(who, {})
            c[it["makine"]] = c.get(it["makine"], 0) + 1
    for w in q("SELECT * FROM wa_senders WHERE employee_id IS NULL AND NOT ignored"):
        if w["name"] not in pend:
            continue
        # yalnızca bir makineyi ağırlıkla kullananlara varsayılan verilir
        c, mac = use.get(w["name"], {}), None
        if sum(c.values()) >= 10 and max(c.values()) >= .6 * sum(c.values()):
            mac = machine_name(max(c, key=c.get))
        eid = ensure("employees", w["name"])
        q("UPDATE wa_senders SET employee_id=%s, machine=coalesce(machine,%s) WHERE name=%s", (eid, mac, w["name"]))
        q("UPDATE slips SET employee_id=%s WHERE sender=%s AND status='bekliyor'", (eid, w["name"]))
        if mac:
            q("""UPDATE slips SET machine=%s, warnings=concat_ws(' · ', nullif(warnings,''), 'Makine yazmıyor, en sık kullandığı seçildi')
                 WHERE sender=%s AND status='bekliyor' AND machine IS NULL AND kind='is'""", (mac, w["name"]))
        done["kisi"] += 1
    for r in q("SELECT DISTINCT machine FROM slips WHERE status='bekliyor' AND kind='is' AND machine IS NOT NULL"):
        if not canon("machines", r["machine"]):
            ensure("machines", r["machine"])
            done["makine"] += 1
    firms = [r["name"] for r in names("companies")]
    for r in q("SELECT DISTINCT hint FROM slips WHERE status='bekliyor' AND kind='is' AND company IS NULL AND hint IS NOT NULL"):
        c = link_company(r["hint"], firms)
        if c and q("INSERT INTO aliases VALUES ('sirket',%s,%s) ON CONFLICT DO NOTHING", (stem(r["hint"]), c)):
            done["sirket"] += 1
    rematch()
    return done


def machine_name(name, alias=None):
    if not name:
        return None
    alias = alias if alias is not None else {r["phrase"]: r["name"] for r in q("SELECT * FROM aliases WHERE kind='makine'")}
    return alias.get(key(name)) or canon("machines", name) or name


def add_slips(items, source, message, sent, employee_id, sender=None, start=None):
    """Okunan taslakları bekleyen fiş olarak yazar. (eklenen, tarihi eski olan)"""
    alias = {r["phrase"]: r["name"] for r in q("SELECT * FROM aliases WHERE kind='makine'")}
    firms, subs = phrases(), subs_by_company()
    n = old = 0
    for it in items:
        if start and it["tarih"] < start:
            old += 1
            continue
        sub = None
        if it["tur"] == "is":
            it["sirket"], sub, w = find_sub(it["metin"], it.get("sirket"), firms, subs)
            it["uyari"] += [w] if w else []
        q("""INSERT INTO slips(kind, source, sender, sent_at, message, detail, work_date, employee_id, company, subcontractor, machine,
                               job, quantity, unit, dump_site, hint, warnings)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
          (it["tur"], source, sender, sent, message, it["metin"], it["tarih"], employee_id, it.get("sirket"), sub,
           machine_name(it.get("makine"), alias), it.get("is_turu"), it["miktar"], it["birim"], it.get("dokum"),
           it.get("ipucu"), " · ".join(it["uyari"])))
        n += 1
    return n, old


def import_chat(text):
    msgs = read_chat(text)
    if not msgs:
        raise Hata("Dosyada WhatsApp mesajı bulunamadı. Sohbeti “Dışa aktar” ile alıp .zip veya .txt olarak yükleyin.")
    # iki yönetici aynı anda yüklerse sırayla işlensin
    q("SELECT pg_advisory_xact_lock(727202)")
    start = day(setting("baslangic", ILK_BASLANGIC))
    firms = phrases()
    people = {r["name"]: r for r in q("SELECT * FROM wa_senders")}
    seen = {(r["sender"], r["sent_at"], r["ord"]): r["body"] for r in q("SELECT * FROM wa_messages")}
    out = dict(mesaj=0, bilinen=0, fis=0, eski=0, duzenlenen=0, islenmis=0)
    for m in msgs:
        k = (m["gonderen"], m["zaman"], m["sira"])
        if m["zaman"].date() < start:
            continue
        if seen.get(k) == m["metin"]:
            out["bilinen"] += 1
            continue
        if k in seen:  # mesaj sonradan düzenlenmiş veya silinmiş
            old = q("SELECT id, status FROM slips WHERE sender=%s AND sent_at=%s AND message=%s", (k[0], k[1], seen[k]))
            if any(s["status"] != "bekliyor" for s in old):
                out["islenmis"] += 1
                q("UPDATE wa_messages SET body=%s WHERE sender=%s AND sent_at=%s AND ord=%s", (m["metin"], *k))
                continue
            q("DELETE FROM slips WHERE id = ANY(%s)", ([s["id"] for s in old],))
            q("UPDATE wa_messages SET body=%s WHERE sender=%s AND sent_at=%s AND ord=%s", (m["metin"], *k))
            out["duzenlenen"] += 1
        else:
            q("INSERT INTO wa_messages(sender, sent_at, ord, body) VALUES (%s,%s,%s,%s)", (*k, m["metin"]))
            out["mesaj"] += 1
        p = people.get(m["gonderen"])
        if not p:
            q("INSERT INTO wa_senders(name) VALUES (%s)", (m["gonderen"],))
            p = people[m["gonderen"]] = {"employee_id": None, "machine": None, "ignored": False}
        if p["ignored"]:
            continue
        items = parse_message(m["metin"], m["zaman"], firms, p["machine"])
        n, old_n = add_slips(items, "whatsapp", m["metin"], m["zaman"], p["employee_id"], m["gonderen"], start)
        out["fis"] += n
        out["eski"] += old_n
    last = max(m["zaman"] for m in msgs).strftime("%d.%m.%Y %H:%M")
    set_setting("son_mesaj", last)
    # eski mesajlar fişe dönüşmez ama kimin hangi makineyi kullandığını öğretir
    past = [(m["gonderen"], it) for m in msgs if m["zaman"].date() > last_day(msgs) - timedelta(days=120)
            for it in parse_message(m["metin"], m["zaman"])]
    out["oto"] = auto_define(past)
    return out


def last_day(msgs):
    return max(m["zaman"] for m in msgs).date()


def import_excel(f, company, employee):
    ensure_ok = canon("companies", company)
    if not ensure_ok:
        raise Hata("Önce listeden bir şirket seçin")
    emp = ensure("employees", employee or "Excel")
    ws = load_workbook(f, read_only=True, data_only=True).active
    rows = ws.iter_rows(values_only=True)
    head = [key(str(c or "")) for c in next(rows, [])]
    want = {"tarih": ["tarih"], "makine": ["makine"], "is": ["is", "isturu"], "miktar": ["miktar"], "birim": ["birim"],
            "fiyat": ["birimfyt", "birimfiyat"]}
    pos = {k: next((head.index(n) for n in v if n in head), None) for k, v in want.items()}
    if None in pos.values():
        raise Hata("Excel'de şu sütunlar olmalı: TARİH, MAKİNE, İŞ, MİKTAR, BİRİM, BİRİM FYT")
    n, bad = 0, []
    for i, r in enumerate(rows, 2):
        v = {k: r[p] if p < len(r) else None for k, p in pos.items()}
        if all(x in (None, "") for x in v.values()):
            continue
        try:
            d = v["tarih"]
            if isinstance(d, datetime):
                d = d.date()
            elif not isinstance(d, date):
                m = re.fullmatch(r"\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4})\s*", str(d))  # gün.ay.yıl
                d = date(int(m[3]), int(m[2]), int(m[1]))
            as_num = lambda x: round(float(x), 2) if isinstance(x, (int, float)) else num(str(x or ""))
            miktar, fiyat = as_num(v["miktar"]), as_num(v["fiyat"])
            detail = " · ".join(str(v[k]) for k in ("makine", "is", "miktar", "birim") if v[k] is not None)
            q("""INSERT INTO slips(kind, source, message, detail, work_date, employee_id, company, machine, job, quantity, unit, unit_price)
                 VALUES ('is','excel',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (f"Excel satır {i}", detail, d, emp, ensure_ok, machine_name(clean(str(v["makine"] or ""))) or None,
               clean(str(v["is"] or "")) or "Çalışma", miktar, clean(str(v["birim"] or "")) or None, fiyat))
            n += 1
        except (Hata, TypeError, ValueError):
            bad.append(i)
    return n, bad


@app.route("/yukle", methods=["GET", "POST"])
@yonetici
def yukle():
    if request.method == "POST":
        what = request.form.get("tur")
        if what == "baslangic":
            d = day(request.form.get("baslangic"))
            if not d:
                raise Hata("Tarih seçin")
            set_setting("baslangic", d.isoformat())
            commit()
            flash("Başlangıç tarihi kaydedildi.", "tamam")
            return redirect(url_for("yukle"))
        f = request.files.get("dosya")
        if not f or not f.filename:
            raise Hata("Dosya seçin")
        if what == "excel":
            try:
                n, bad = import_excel(f, request.form.get("sirket"), clean(request.form.get("calisan")))
            except (zipfile.BadZipFile, KeyError, OSError):
                raise Hata("Bu dosya okunabilir bir .xlsx değil")
            commit()
            flash(f"{n} satır onay bekleyen fişlere eklendi." + (f" Okunamayan satırlar: {', '.join(map(str, bad[:30]))}" if bad else ""),
                  "hata" if bad else "tamam")
            return redirect(url_for("fisler"))
        raw = f.read()
        if raw[:2] == b"PK":
            try:
                z = zipfile.ZipFile(BytesIO(raw))
                info = next((i for i in z.infolist() if i.filename.lower().endswith(".txt")), None)
                if not info or info.file_size > 100 * 1024 * 1024:
                    raise Hata("Zip içinde sohbet dosyası (.txt) bulunamadı")
                raw = z.read(info)
            except zipfile.BadZipFile:
                raise Hata("Zip dosyası bozuk görünüyor")
        s = import_chat(raw.decode("utf-8", "replace"))
        commit()
        msg = f"{s['mesaj']} yeni mesaj okundu, {s['fis']} fiş oluştu. {s['bilinen']} mesaj daha önce alınmıştı, atlandı."
        if s["duzenlenen"]:
            msg += f" {s['duzenlenen']} düzenlenen mesajın fişleri yenilendi."
        o = s["oto"]
        if any(o.values()):
            msg += f" Kendiliğinden tanımlandı: {o['kisi']} çalışan, {o['makine']} makine, {o['sirket']} şirket ifadesi."
        flash(msg, "tamam")
        if s["islenmis"]:
            flash(f"{s['islenmis']} mesaj WhatsApp'ta sonradan değişmiş ama fişi zaten işlenmiş. Bunlar değiştirilmedi.", "hata")
        if s["eski"]:
            flash(f"{s['eski']} iş, başlangıç tarihinden önceki günlere ait olduğu için alınmadı.", "bilgi")
        unknown = q("SELECT 1 FROM slips WHERE status='bekliyor' AND kind='is' AND company IS NULL AND hint IS NOT NULL LIMIT 1", one=True)
        return redirect(url_for("eslestir" if unknown else "fisler"))
    return render_template("yukle.html", baslangic=setting("baslangic", ILK_BASLANGIC), son=setting("son_mesaj"),
                           sirketler=names("companies"), calisanlar=names("employees"))


# ------------------------------------------------------------------ eşleştirme
def rematch():
    firms, subs = phrases(), subs_by_company()
    n = 0
    for s in q("SELECT id, detail, hint FROM slips WHERE status='bekliyor' AND kind='is' AND source<>'excel' AND company IS NULL"):
        # satırdan bölünen fişlerde şirket adı yalnızca ipucunda kalmış olabilir
        c = match_name(fold(s["detail"]), firms) or match_name(s["hint"] or "", firms)
        c, sub, w = find_sub(s["detail"], c, firms, subs)
        if c:
            n += q("""UPDATE slips SET company=%s, subcontractor=coalesce(subcontractor,%s),
                      warnings=concat_ws(' · ', nullif(warnings,''), %s) WHERE id=%s""", (c, sub, w, s["id"]))
    return n


@app.route("/eslestir", methods=["GET", "POST"])
@yonetici
def eslestir():
    if request.method == "POST":
        f = request.form
        what = f.get("tur")
        if what == "kisi":
            for i, name in enumerate(f.getlist("ad")):
                emp, mac, ign = clean(f.get(f"calisan_{i}")), clean(f.get(f"makine_{i}")), f.get(f"yoksay_{i}") == "1"
                eid = ensure("employees", emp) if emp and not ign else None
                mac = q("SELECT name FROM machines WHERE id=%s", (ensure("machines", mac),), one=True)["name"] if mac else None
                q("UPDATE wa_senders SET employee_id=%s, machine=%s, ignored=%s WHERE name=%s", (eid, mac, ign, name))
                if ign:
                    q("""UPDATE slips SET status='reddedildi', reject_reason='Kişi yok sayılıyor', reviewed_by=%s, reviewed_at=now()
                         WHERE sender=%s AND status='bekliyor'""", (g.user["id"], name))
                else:
                    q("UPDATE slips SET employee_id=%s WHERE sender=%s AND status='bekliyor'", (eid, name))
                    if mac:
                        q("UPDATE slips SET machine=%s WHERE sender=%s AND status='bekliyor' AND machine IS NULL", (mac, name))
            flash("Kişiler kaydedildi.", "tamam")
        elif what == "sirket":
            for i, _ in enumerate(f.getlist("ipucu")):
                name = clean(f.get(f"ad_{i}"))
                if not name or f.get(f"sec_{i}") != "1":
                    continue
                cid = ensure("companies", name)
                name = q("SELECT name FROM companies WHERE id=%s", (cid,), one=True)["name"]
                for phrase in (f.get(f"ifade_{i}") or "").split(","):
                    phrase = " ".join(fold(phrase).split())
                    if len(key(phrase)) < 3:
                        raise Hata(f"“{phrase}” ifadesi çok kısa, en az 3 harf olmalı")
                    q("INSERT INTO aliases VALUES ('sirket',%s,%s) ON CONFLICT (kind, phrase) DO UPDATE SET name=EXCLUDED.name", (phrase, name))
            flash(f"Kaydedildi, {rematch()} fişin şirketi dolduruldu.", "tamam")
        elif what == "makine":
            for i, m in enumerate(f.getlist("okunan")):
                name = clean(f.get(f"ad_{i}"))
                if not name:
                    continue
                name = q("SELECT name FROM machines WHERE id=%s", (ensure("machines", name),), one=True)["name"]
                q("INSERT INTO aliases VALUES ('makine',%s,%s) ON CONFLICT (kind, phrase) DO UPDATE SET name=EXCLUDED.name", (key(m), name))
                q("UPDATE slips SET machine=%s WHERE machine=%s AND status='bekliyor'", (name, m))
            flash("Makineler kaydedildi.", "tamam")
        elif what == "sil":
            q("DELETE FROM aliases WHERE kind=%s AND phrase=%s", (f.get("kind"), f.get("phrase")))
            flash("Eşleştirme silindi.", "tamam")
        commit()
        return redirect(url_for("eslestir"))
    known = {key(r["name"]) for r in names("machines")}
    macs = [r for r in q("""SELECT machine, count(*) n FROM slips WHERE status='bekliyor' AND kind='is' AND machine IS NOT NULL
                            GROUP BY machine ORDER BY n DESC""") if key(r["machine"]) not in known]
    return render_template(
        "eslestir.html", kisiler=q("""SELECT w.*, e.name AS employee FROM wa_senders w LEFT JOIN employees e ON e.id=w.employee_id
                                      ORDER BY (w.employee_id IS NULL AND NOT ignored) DESC, w.name"""),
        ipuclari=group_hints([(r["hint"], r["ornek"], r["n"]) for r in q(
            """SELECT hint, count(*) n, min(detail) ornek FROM slips WHERE status='bekliyor' AND kind='is' AND company IS NULL
               AND hint IS NOT NULL GROUP BY hint ORDER BY n DESC, hint""")])[:60],
        makineler=macs, ogrenilen=q("SELECT * FROM aliases ORDER BY kind, name, phrase"),
        L_sirket=names("companies"), L_calisan=names("employees"), L_makine=names("machines"))


# ------------------------------------------------------------------ fiş onayı
SIMILAR = """EXISTS (SELECT 1 FROM records r JOIN companies c ON c.id=r.company_id JOIN units u ON u.id=r.unit_id
    JOIN machines m ON m.id=r.machine_id
    WHERE r.work_date=s.work_date AND c.name=s.company AND u.name=s.unit AND r.quantity=s.quantity
      AND (m.name=s.machine OR r.employee_id=s.employee_id))
  OR EXISTS (SELECT 1 FROM slips o WHERE o.id<>s.id AND o.status='bekliyor' AND o.kind='is' AND o.work_date=s.work_date
      AND o.company=s.company AND o.unit=s.unit AND o.quantity=s.quantity AND o.machine=s.machine)"""
READY = f"""(s.kind='is' AND s.warnings='' AND s.quantity>0 AND s.unit IS NOT NULL AND s.job IS NOT NULL
    AND s.employee_id IS NOT NULL AND EXISTS (SELECT 1 FROM companies c WHERE c.name=s.company)
    AND EXISTS (SELECT 1 FROM machines m WHERE m.name=s.machine) AND NOT ({SIMILAR}))"""


def approve(s, f):
    """Bekleyen fişi kayda çevirir. s kilitli satır, f düzeltilmiş alanlar."""
    d, n = f["work_date"], f["quantity"]
    if not d or d > today():
        raise Hata("Tarih boş veya ileri bir gün olamaz")
    if not n or n <= 0:
        raise Hata("Miktar yazın")
    if not f["employee_id"]:
        raise Hata("Çalışan seçin")
    ids = {c: ensure(t, f[c]) for c, t in (("company", "companies"), ("machine", "machines"), ("job", "jobs"), ("unit", "units"))}
    dump = ensure("dump_sites", f["dump_site"]) if clean(f.get("dump_site")) else None
    sub = ensure_sub(ids["company"], f.get("subcontractor"))
    price, src = f.get("unit_price"), "elle"
    if price is None and f.get("total") is None:
        price, src = list_price(ids["company"], ids["machine"], ids["unit"]), "liste"
    total = f["total"] if f.get("total") is not None else round(n * (price or 0), 2)
    if not price and not total:
        src = None
    rid = q("""INSERT INTO records(work_date, company_id, employee_id, machine_id, job_id, quantity, unit_id, dump_site_id,
                                   unit_price, total, subcontractor_id, notes, price_source)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (d, ids["company"], f["employee_id"], ids["machine"], ids["job"], n, ids["unit"], dump, price or 0, total,
             sub, f.get("note") or None, src), one=True)["id"]
    if s:
        q("""UPDATE slips SET status='onaylandi', kind='is', record_id=%s, reviewed_by=%s, reviewed_at=now(), work_date=%s,
             employee_id=%s, company=%s, machine=%s, job=%s, quantity=%s, unit=%s, dump_site=%s, subcontractor=%s, unit_price=%s WHERE id=%s""",
          (rid, g.user["id"], d, f["employee_id"], f["company"], f["machine"], f["job"], n, f["unit"], f.get("dump_site") or None,
           f.get("subcontractor") or None, price, s["id"]))
    return rid


def form_fields():
    f = request.form
    return {"work_date": day(f.get("tarih")), "employee_id": f.get("calisan", type=int), "company": clean(f.get("sirket")),
            "subcontractor": clean(f.get("taseron")), "machine": clean(f.get("makine")), "job": clean(f.get("is_turu")),
            "quantity": num(f.get("miktar"), "Miktar"), "unit": clean(f.get("birim")), "dump_site": clean(f.get("dokum")),
            "unit_price": num(f.get("fiyat"), "Fiyat"), "total": num(f.get("tutar"), "Tutar"), "note": clean(f.get("not"), 500)}


def locked_slip(sid, status):
    s = q("SELECT * FROM slips WHERE id=%s FOR UPDATE", (sid,), one=True)
    if not s:
        raise Hata("Fiş bulunamadı")
    if s["status"] not in status:
        raise Hata("Bu fiş başka bir ekranda işlenmiş. Sayfayı yenileyin.")
    return s


def lists():
    return dict(L_sirket=names("companies"), L_calisan=names("employees"), L_makine=names("machines"), L_is=names("jobs"),
                L_dokum=names("dump_sites"), L_taseron=[r["name"] for r in q("SELECT DISTINCT name FROM subcontractors ORDER BY name")], L_birim=sorted({r["name"] for r in names("units")} | set(UNITS)))


TABS = {"is": "s.status='bekliyor' AND s.kind='is'", "belirsiz": "s.status='bekliyor' AND s.kind='not'",
        "mazot": "s.kind='mazot' AND s.status='bekliyor'", "onaylandi": "s.status='onaylandi'", "reddedildi": "s.status='reddedildi'"}


@app.get("/fisler")
@yonetici
def fisler():
    tab = request.args.get("sekme", "is")
    if tab not in TABS:
        abort(404)
    where, args = [TABS[tab]], []
    emp, d, state = request.args.get("calisan", type=int), day(request.args.get("gun")), request.args.get("durum", "")
    if emp:
        where.append("s.employee_id=%s"); args.append(emp)
    if d:
        where.append("s.work_date=%s"); args.append(d)
    if tab == "is" and state == "hazir":
        where.append(READY)
    elif tab == "is" and state == "eksik":
        where.append(f"NOT coalesce({READY}, FALSE)")
    page = max(request.args.get("s", 1, type=int), 1)
    w = " AND ".join(f"({x})" for x in where)
    total = q(f"SELECT count(*) n FROM slips s WHERE {w}", args, one=True)["n"]
    order = "s.reviewed_at DESC, s.id DESC" if tab in ("onaylandi", "reddedildi") else "s.work_date, s.sent_at NULLS LAST, s.id"
    rows = q(f"""SELECT s.*, e.name AS employee, u.username AS reviewer, coalesce({READY}, FALSE) AS ready,
                 coalesce(({SIMILAR}), FALSE) AS similar
                 FROM slips s LEFT JOIN employees e ON e.id=s.employee_id LEFT JOIN app_users u ON u.id=s.reviewed_by
                 WHERE {w} ORDER BY {order} LIMIT {PAGE} OFFSET %s""", args + [(page - 1) * PAGE])
    counts = {t: q(f"SELECT count(*) n FROM slips s WHERE {c}", one=True)["n"] for t, c in TABS.items()}
    unk = q("SELECT count(*) n FROM wa_senders WHERE employee_id IS NULL AND NOT ignored", one=True)["n"]
    return render_template("fisler.html", tab=tab, rows=rows, counts=counts, total=total, page=page, pages=-(-total // PAGE),
                           emp=emp, gun=d, durum=state, bilinmeyen=unk, **lists())


@app.post("/fis/<int:sid>/onayla")
@yonetici
def fis_onayla(sid):
    s, f = locked_slip(sid, ["bekliyor"]), form_fields()
    approve(s, f)
    n = learn(s, canon("companies", f["company"]))
    commit()
    return jsonify(ok=True, ogrenilen=n)


@app.post("/fis/<int:sid>/reddet")
@yonetici
def fis_reddet(sid):
    locked_slip(sid, ["bekliyor"])
    q("UPDATE slips SET status='reddedildi', reject_reason=%s, reviewed_by=%s, reviewed_at=now() WHERE id=%s",
      (clean(request.form.get("neden")) or None, g.user["id"], sid))
    commit()
    return jsonify(ok=True)


@app.post("/fis/<int:sid>/cogalt")
@yonetici
def fis_cogalt(sid):
    locked_slip(sid, ["bekliyor"])
    q("""INSERT INTO slips(kind, source, sender, sent_at, message, detail, work_date, employee_id, company, subcontractor, machine,
                           job, quantity, unit, dump_site, hint, warnings)
         SELECT kind, source, sender, sent_at, message, detail, work_date, employee_id, company, subcontractor, machine, job, NULL, unit,
                dump_site, hint, 'Elle çoğaltıldı, miktarı yazın' FROM slips WHERE id=%s""", (sid,))
    commit()
    return jsonify(ok=True, yenile=True)


@app.post("/fis/<int:sid>/gerial")
@yonetici
def fis_gerial(sid):
    s = locked_slip(sid, ["onaylandi", "reddedildi"])
    if s["record_id"]:
        q("DELETE FROM records WHERE id=%s", (s["record_id"],))
    q("""UPDATE slips SET status='bekliyor', record_id=NULL, reject_reason=NULL, reviewed_by=NULL, reviewed_at=NULL WHERE id=%s""", (sid,))
    commit()
    return jsonify(ok=True)


@app.post("/fisler/toplu-onay")
@yonetici
def toplu_onay():
    ids = [int(x) for x in request.form.getlist("id") if x.isdigit()]
    done = 0
    for sid in ids:
        # Hazır olma şartı her fişte yeniden sorulur: aynı işi anlatan iki fişten ilki onaylanınca ikincisi durur.
        s = q(f"SELECT s.* FROM slips s WHERE s.id=%s AND s.status='bekliyor' AND {READY} FOR UPDATE OF s", (sid,), one=True)
        if s:
            approve(s, dict(s, total=None, note=s["detail"], unit_price=float(s["unit_price"]) if s["unit_price"] else None,
                            quantity=float(s["quantity"])))
            done += 1
    commit()
    left = len(ids) - done
    flash(f"{done} fiş onaylandı." + (f" {left} fiş tek tek kontrol istiyor." if left else ""), "tamam")
    return redirect(url_for("fisler"))


# ------------------------------------------------------------------ kayıtlar
def load_records(company=None, sub=None, start=None, end=None, employee=None, machine=None, unpriced=False, limit=None):
    w, a = ["TRUE"], []
    if sub:  # 0 = şirketin kendi işi
        w.append("coalesce(r.subcontractor_id, 0) = ANY(%s)"); a.append(sub)
    for col, v, op in (("r.company_id", company, "="), ("r.employee_id", employee, "="),
                       ("r.machine_id", machine, "="), ("r.work_date", start, ">="), ("r.work_date", end, "<=")):
        if v:
            w.append(f"{col}{op}%s"); a.append(v)
    if unpriced:
        w.append("coalesce(r.total,0)=0")
    return q(f"""SELECT r.*, r.notes note, coalesce(c.name,'(şirket boş)') company, sc.name subcontractor,
                        coalesce(m.name,'(makine boş)') machine, coalesce(e.name,'(çalışan boş)') employee,
                        coalesce(j.name,'') job, coalesce(u.name,'') unit, d.name dump_site FROM records r
                 LEFT JOIN companies c ON c.id=r.company_id LEFT JOIN machines m ON m.id=r.machine_id
                 LEFT JOIN employees e ON e.id=r.employee_id LEFT JOIN jobs j ON j.id=r.job_id LEFT JOIN units u ON u.id=r.unit_id
                 LEFT JOIN subcontractors sc ON sc.id=r.subcontractor_id LEFT JOIN dump_sites d ON d.id=r.dump_site_id
                 WHERE {' AND '.join(w)} ORDER BY r.work_date, r.id {'LIMIT %d' % limit if limit else ''}""", a)


@app.route("/kayitlar", methods=["GET", "POST"])
@yonetici
def kayitlar():
    if request.method == "POST":
        ids = [int(x) for x in request.form.getlist("id") if x.isdigit()]
        q("""UPDATE slips SET status='reddedildi', record_id=NULL, reject_reason='Kaydı silindi', reviewed_by=%s, reviewed_at=now()
             WHERE record_id = ANY(%s)""", (g.user["id"], ids))
        n = q("DELETE FROM records WHERE id = ANY(%s)", (ids,))
        commit()
        flash(f"{n} kayıt silindi.", "tamam")
        return redirect(request.full_path)
    a = request.args
    start, end = day(a.get("bas"), today().replace(day=1)), day(a.get("bit"), today())
    f = dict(company=a.get("sirket", type=int), employee=a.get("calisan", type=int), machine=a.get("makine", type=int))
    rows = load_records(start=start, end=end, unpriced=a.get("fiyatsiz") == "1", **f)
    return render_template("kayitlar.html", rows=rows[::-1], bas=start, bit=end, f=f, fiyatsiz=a.get("fiyatsiz") == "1",
                           toplam=sum(float(r["total"] or 0) for r in rows), **lists())


@app.route("/kayit/yeni", methods=["GET", "POST"])
@yonetici
def kayit_yeni():
    if request.method == "POST":
        approve(None, form_fields())
        commit()
        flash("Kayıt eklendi.", "tamam")
        return redirect(url_for("kayit_yeni", tarih=request.form.get("tarih")))
    return render_template("kayit.html", r={"work_date": day(request.args.get("tarih"), today())}, **lists())


@app.route("/kayit/<int:rid>", methods=["GET", "POST"])
@yonetici
def kayit(rid):
    r = next(iter(q("""SELECT r.*, r.notes note, c.name company, sc.name subcontractor, m.name machine, j.name job, u.name unit, d.name dump_site
                       FROM records r LEFT JOIN companies c ON c.id=r.company_id LEFT JOIN machines m ON m.id=r.machine_id
                       LEFT JOIN jobs j ON j.id=r.job_id LEFT JOIN units u ON u.id=r.unit_id LEFT JOIN subcontractors sc ON sc.id=r.subcontractor_id
                       LEFT JOIN dump_sites d ON d.id=r.dump_site_id WHERE r.id=%s""", (rid,))), None)
    if not r:
        abort(404)
    r["manual_total"] = abs(float(r["total"] or 0) - float(r["quantity"] or 0) * float(r["unit_price"] or 0)) > .01
    if request.method == "POST":
        f = form_fields()
        if not f["work_date"] or not f["quantity"] or not f["employee_id"]:
            raise Hata("Tarih, miktar ve çalışan boş olamaz")
        cid = ensure("companies", f["company"])
        price = f["unit_price"] or 0
        total = f["total"] if f["total"] is not None else round(f["quantity"] * price, 2)
        changed = abs(price - float(r["unit_price"] or 0)) > .001 or f["total"] is not None
        q("""UPDATE records SET work_date=%s, company_id=%s, subcontractor_id=%s, machine_id=%s, employee_id=%s, job_id=%s, quantity=%s,
             unit_id=%s, dump_site_id=%s, unit_price=%s, total=%s, notes=%s, price_source=%s WHERE id=%s""",
          (f["work_date"], cid, ensure_sub(cid, f["subcontractor"]), ensure("machines", f["machine"]), f["employee_id"],
           ensure("jobs", f["job"]), f["quantity"], ensure("units", f["unit"]),
           ensure("dump_sites", f["dump_site"]) if f["dump_site"] else None, price, total, f["note"] or None,
           None if not total else "elle" if changed else r["price_source"], rid))
        commit()
        flash("Kayıt güncellendi.", "tamam")
        return redirect(url_for("kayitlar"))
    return render_template("kayit.html", r=r, **lists())


# ------------------------------------------------------------------ hakediş ve fiyatlar
def hakedis_filter(a):
    return dict(company=a.get("sirket", type=int), sub=[int(x) for x in a.getlist("taseron") if x.isdigit()],
                start=day(a.get("bas"), today().replace(day=1)), end=day(a.get("bit"), today()))


def manual(r):
    """Fiyatı elle girilmiş satır (eski uygulamadan gelenler dahil)."""
    return float(r["total"] or 0) != 0 and r["price_source"] != "liste"


@app.route("/hakedis", methods=["GET", "POST"])
@yonetici
def hakedis():
    f = hakedis_filter(request.args)
    rows = load_records(**f) if f["company"] else []
    if request.method == "POST":
        form = request.form
        if form.get("tur") == "grup":
            scope, overwrite, n = form.get("sakla"), form.get("uzerine") == "1", 0
            for k in form:
                m = re.fullmatch(r"g_(\d+)_(\d+)", k)
                price = num(form[k], "Fiyat") if m else None
                if not price:
                    continue
                mid, uid = int(m[1]), int(m[2])
                if scope in ("sirket", "genel"):
                    save_price(f["company"] if scope == "sirket" else None, mid, uid, price)
                for r in rows:
                    if r["machine_id"] == mid and r["unit_id"] == uid and (overwrite or not manual(r)):
                        n += q("UPDATE records SET unit_price=%s, total=round((quantity*%s)::numeric, 2), price_source='liste' WHERE id=%s",
                               (price, price, r["id"]))
            flash(f"{n} satıra fiyat uygulandı.", "tamam")
        else:
            n = 0
            for r in rows:
                if f"p_{r['id']}" not in form:
                    continue
                p, t = num(form[f"p_{r['id']}"], "Fiyat") or 0, num(form.get(f"t_{r['id']}"), "Tutar") or 0
                p0, t0 = round(float(r["unit_price"] or 0), 2), round(float(r["total"] or 0), 2)
                if t != t0:
                    pass                                   # tutar elle yazıldı
                elif p != p0:
                    t = round(p * float(r["quantity"] or 0), 2)
                else:
                    continue
                n += q("UPDATE records SET unit_price=%s, total=%s, price_source=%s WHERE id=%s", (p, t, "elle" if t else None, r["id"]))
            flash(f"{n} satır güncellendi." if n else "Değişen satır yok.", "tamam")
        commit()
        return redirect(request.full_path)
    groups = {}
    for r in rows:
        x = groups.setdefault((r["machine_id"], r["unit_id"]), dict(machine=r["machine"], unit=r["unit"], n=0, qty=0, bos=0, elle=0, total=0))
        x["n"] += 1; x["qty"] += float(r["quantity"] or 0); x["total"] += float(r["total"] or 0)
        x["bos"] += not float(r["total"] or 0); x["elle"] += manual(r)
    for (m, u), x in groups.items():
        x["price"] = list_price(f["company"], m, u)
    subs = q("SELECT id, name FROM subcontractors WHERE company_id=%s ORDER BY name", (f["company"],)) if f["company"] else []
    return render_template("hakedis.html", f=f, rows=rows, groups=dict(sorted(groups.items(), key=lambda kv: (kv[1]["machine"], kv[1]["unit"]))),
                           subs=subs, L_sirket=names("companies"), toplam=sum(float(r["total"] or 0) for r in rows),
                           bos=sum(not float(r["total"] or 0) for r in rows), cols=exports.COLUMNS,
                           acik=["work_date", "machine", "job", "quantity", "unit", "unit_price", "total"], manual=manual)


def part_label(rows, sub):
    if not sub:
        return ""
    parts = sorted({r["subcontractor"] for r in rows if r["subcontractor"]})
    return "  |  Taşeron: " + ", ".join(parts) if parts else ""


@app.get("/hakedis/indir")
@yonetici
def hakedis_indir():
    a = request.args
    f = hakedis_filter(a)
    rows = load_records(**f) if f["company"] else []
    if not rows:
        raise Hata("Bu aralıkta kayıt yok")
    cols = [c for c in exports.COLUMNS if c in a.getlist("sutun")]
    if not cols:
        raise Hata("En az bir sütun seçin")
    avans, kdv = num(a.get("avans"), "Avans") or 0, (num(a.get("oran"), "KDV oranı") or 0) if a.get("kdv") == "1" else None
    name = rows[0]["company"]
    sub = f"{f['start']:%d.%m.%Y} - {f['end']:%d.%m.%Y}  |  Şirket: {name}" + part_label(rows, f["sub"])
    fname = re.sub(r"[^\w -]", "", name).strip() + f" hakediş {f['start']:%d.%m}-{f['end']:%d.%m.%Y}"
    if a.get("bicim") == "xlsx":
        return send_file(BytesIO(exports.xlsx(rows, cols, f"Muratoğlu Hakediş Listesi - {sub}", avans, kdv)), as_attachment=True,
                         download_name=fname + ".xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return send_file(BytesIO(exports.pdf(rows, cols, "Muratoğlu Hakediş Listesi", sub, a.get("ayir"), avans, kdv, a.get("yon"))),
                     as_attachment=True, download_name=fname + ".pdf", mimetype="application/pdf")


def save_price(company_id, machine_id, unit_id, price):
    q("DELETE FROM prices WHERE company_id IS NOT DISTINCT FROM %s AND machine_id=%s AND unit_id=%s", (company_id, machine_id, unit_id))
    q("INSERT INTO prices(company_id, machine_id, unit_id, price) VALUES (%s,%s,%s,%s)", (company_id, machine_id, unit_id, price))


@app.route("/fiyatlar", methods=["GET", "POST"])
@yonetici
def fiyatlar():
    if request.method == "POST":
        f = request.form
        if f.get("sil"):
            q("DELETE FROM prices WHERE id=%s", (f.get("sil", type=int),))
            flash("Fiyat silindi. Eski kayıtlardaki tutarlar değişmedi.", "tamam")
        else:
            price = num(f.get("fiyat"), "Fiyat")
            if not price:
                raise Hata("Fiyat yazın")
            comp = clean(f.get("sirket"))
            if comp and not canon("companies", comp):
                raise Hata(f"“{comp}” adında tanımlı şirket yok")
            save_price(ensure("companies", comp) if comp else None, ensure("machines", f.get("makine")), ensure("units", f.get("birim")), price)
            flash("Fiyat kaydedildi. Bundan sonra onaylanan fişlere uygulanır.", "tamam")
        commit()
        return redirect(url_for("fiyatlar"))
    rows = q("""SELECT p.id, p.price, c.name company, m.name machine, u.name unit FROM prices p LEFT JOIN companies c ON c.id=p.company_id
                JOIN machines m ON m.id=p.machine_id JOIN units u ON u.id=p.unit_id ORDER BY c.name NULLS FIRST, m.name, u.name""")
    return render_template("fiyatlar.html", rows=rows, **lists())


# ------------------------------------------------------------------ tanımlar ve kullanıcılar
@app.route("/tanimlar", methods=["GET", "POST"])
@yonetici
def tanimlar():
    if request.method == "POST":
        t, name = request.form.get("tablo"), clean(request.form.get("ad"))
        if t == "subcontractors":
            rid, cid = request.form.get("id", type=int), request.form.get("sirket", type=int)
            if not key(name) or not (rid or cid):
                raise Hata("Şirket seçip taşeron adını yazın")
            if rid:
                old = q("SELECT * FROM subcontractors WHERE id=%s", (rid,), one=True) or abort(404)
                if any(key(r["name"]) == key(name) for r in q("SELECT name FROM subcontractors WHERE company_id=%s AND id<>%s", (old["company_id"], rid))):
                    raise Hata(f"“{name}” bu şirkette zaten var")
                q("UPDATE subcontractors SET name=%s WHERE id=%s", (name, rid))
                q("""UPDATE slips SET subcontractor=%s WHERE subcontractor=%s AND status='bekliyor'
                     AND company=(SELECT name FROM companies WHERE id=%s)""", (name, old["name"], old["company_id"]))
            else:
                ensure_sub(cid, name)
                rematch()
            commit()
            flash("Taşeron kaydedildi.", "tamam")
            return redirect(url_for("tanimlar") + "#subcontractors")
        if t not in TABLES:
            abort(400)
        rid = request.form.get("id", type=int)
        if rid:
            if not key(name):
                raise Hata("Ad boş olamaz")
            old = q(f"SELECT name FROM {t} WHERE id=%s", (rid,), one=True)
            twin = canon(t, name)
            if not old or (twin and twin != old["name"]):
                raise Hata(f"“{name}” zaten var")
            q(f"UPDATE {t} SET name=%s WHERE id=%s", (name, rid))
            col = {"companies": "company", "machines": "machine", "jobs": "job", "units": "unit", "dump_sites": "dump_site"}.get(t)
            if col:
                q(f"UPDATE slips SET {col}=%s WHERE {col}=%s AND status='bekliyor'", (name, old["name"]))
            if t in ("companies", "machines"):
                q("UPDATE aliases SET name=%s WHERE kind=%s AND name=%s", (name, "sirket" if t == "companies" else "makine", old["name"]))
            if t == "machines":
                q("UPDATE wa_senders SET machine=%s WHERE machine=%s", (name, old["name"]))
        else:
            ensure(t, name)
            if t == "companies":
                rematch()
        commit()
        flash("Kaydedildi.", "tamam")
        return redirect(url_for("tanimlar") + "#" + t)
    return render_template("tanimlar.html", tablolar={t: (label, names(t)) for t, label in TABLES.items()},
                           taseronlar=q("SELECT s.id, s.name, c.name company FROM subcontractors s JOIN companies c ON c.id=s.company_id ORDER BY c.name, s.name"))


@app.route("/kullanicilar", methods=["GET", "POST"])
@yonetici
def kullanicilar():
    if request.method == "POST":
        f = request.form
        uid = f.get("id", type=int)
        temp = secrets.token_urlsafe(7)
        if uid:
            u = q("SELECT * FROM app_users WHERE id=%s", (uid,), one=True) or abort(404)
            if f.get("islem") == "sifre":
                q("UPDATE app_users SET password_hash=%s, must_change=TRUE, fails=0, locked_until=NULL WHERE id=%s", (generate_password_hash(temp), uid))
                flash(f"{u['username']} için geçici şifre: {temp} (yalnızca şimdi gösterilir)", "tamam")
            else:
                if uid == g.user["id"]:
                    raise Hata("Kendi hesabınızı kapatamazsınız")
                q("UPDATE app_users SET active=NOT active WHERE id=%s", (uid,))
                flash("Hesap durumu değişti.", "tamam")
        else:
            name, role = fold(clean(f.get("ad"))), f.get("rol")
            if not re.fullmatch(r"[a-z0-9._-]{3,30}", name):
                raise Hata("Kullanıcı adı 3-30 karakter olmalı; boşluk kullanmayın")
            if role not in ("yonetici", "calisan"):
                raise Hata("Yetki seçin")
            if q("SELECT 1 FROM app_users WHERE username=%s", (name,)):
                raise Hata("Bu kullanıcı adı alınmış")
            emp = ensure("employees", f.get("calisan")) if role == "calisan" else None
            q("INSERT INTO app_users(username, password_hash, role, employee_id) VALUES (%s,%s,%s,%s)", (name, generate_password_hash(temp), role, emp))
            flash(f"{name} açıldı. Geçici şifre: {temp} (yalnızca şimdi gösterilir)", "tamam")
        commit()
        return redirect(url_for("kullanicilar"))
    return render_template("kullanicilar.html", L_calisan=names("employees"),
                           rows=q("SELECT u.*, e.name employee FROM app_users u LEFT JOIN employees e ON e.id=u.employee_id ORDER BY role DESC, username"))


# ------------------------------------------------------------------ çalışan ekranı
@app.route("/islerim", methods=["GET", "POST"])
@calisan
def islerim():
    eid = g.user["employee_id"]
    if request.method == "POST":
        text, d = (request.form.get("metin") or "").strip()[:3000], day(request.form.get("tarih"), today())
        if len(text) < 5:
            raise Hata("Yaptığınız işi yazın")
        if d > today() or d < today() - timedelta(days=45):
            raise Hata("Tarih bugün veya son 45 gün içinde olmalı")
        p = q("SELECT machine FROM wa_senders WHERE employee_id=%s AND machine IS NOT NULL LIMIT 1", (eid,), one=True)
        sent = datetime(d.year, d.month, d.day, 18)
        n, _ = add_slips(parse_message(text, sent, phrases(), p["machine"] if p else None), "site", text, sent, eid)
        if not n:
            raise Hata("Yazı anlaşılamadı, biraz daha ayrıntı yazın")
        commit()
        flash(f"Gönderildi. {n} iş yönetici onayına düştü.", "tamam")
        return redirect(url_for("islerim"))
    ay = day((request.args.get("ay") or today().strftime("%Y-%m")) + "-01")
    son = (ay + timedelta(days=32)).replace(day=1)
    # Fiyat ve tutar bilerek seçilmiyor: çalışan ekranına hiç gönderilmez.
    rows = q("""SELECT r.id, r.work_date, r.quantity, coalesce(c.name,'') company, coalesce(m.name,'') machine,
                coalesce(j.name,'') job, coalesce(u.name,'') unit FROM records r LEFT JOIN companies c ON c.id=r.company_id
                LEFT JOIN machines m ON m.id=r.machine_id LEFT JOIN jobs j ON j.id=r.job_id LEFT JOIN units u ON u.id=r.unit_id
                WHERE r.employee_id=%s AND r.work_date>=%s AND r.work_date<%s ORDER BY r.work_date DESC, r.id DESC""", (eid, ay, son))
    toplam = {}
    for r in rows:
        toplam[r["unit"]] = toplam.get(r["unit"], 0) + float(r["quantity"] or 0)
    fis = q("""SELECT id, status, source, kind, work_date, detail, company, machine, job, quantity, unit, reject_reason FROM slips
               WHERE employee_id=%s AND kind<>'mazot' AND (status='bekliyor' OR (status='reddedildi' AND reviewed_at > now()-interval '14 days'))
               ORDER BY status, work_date DESC, id DESC LIMIT 100""", (eid,))
    return render_template("islerim.html", rows=rows, fis=fis, toplam=toplam, ay=ay, onceki=(ay - timedelta(days=1)).strftime("%Y-%m"),
                           sonraki=son.strftime("%Y-%m") if son <= today() else None)


@app.post("/islerim/<int:sid>/sil")
@calisan
def islerim_sil(sid):
    n = q("DELETE FROM slips WHERE id=%s AND employee_id=%s AND status='bekliyor' AND source='site'", (sid, g.user["employee_id"]))
    commit()
    flash("Silindi." if n else "Bu iş artık silinemiyor.", "tamam" if n else "hata")
    return redirect(url_for("islerim"))


# ------------------------------------------------------------------ ilk kurulum
def bootstrap():
    db.init_db()
    with app.app_context():
        if not q("SELECT 1 FROM app_users WHERE role='yonetici' LIMIT 1"):
            name, pw = fold(os.environ.get("ADMIN_USER", "yonetici")), os.environ.get("ADMIN_PASSWORD")
            if not pw or len(pw) < 8:
                raise RuntimeError("İlk açılış için ADMIN_PASSWORD (en az 8 karakter) tanımlayın")
            q("INSERT INTO app_users(username, password_hash, role) VALUES (%s,%s,'yonetici') ON CONFLICT DO NOTHING", (name, generate_password_hash(pw)))
            commit()


bootstrap()

if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 8000)), debug=False)
