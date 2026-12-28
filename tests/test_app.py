"""Boş bir PostgreSQL'e karşı çalıştırın (İÇİNDEKİ HER ŞEY SİLİNİR):
   TEST_DATABASE_URL=postgresql://... python -m pytest tests"""
import io
import os
import re
import sys
from datetime import date, datetime, timedelta

import psycopg2
import pytest

URL = os.environ["TEST_DATABASE_URL"]
os.environ.update(DATABASE_URL=URL, LOCAL="1", ADMIN_USER="patron", ADMIN_PASSWORD="cok-gizli-1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OLD = """
CREATE TABLE companies (address text, id serial, is_active boolean default true, name text, phone character varying, tax_no character varying);
CREATE TABLE dump_sites (id serial, is_active boolean default true, name text);
CREATE TABLE employees (id serial, is_active boolean default true, name text);
CREATE TABLE invoices (balance numeric not null, company_id integer not null, created_at timestamp with time zone not null, created_by_id integer, description text, due_date date, id serial, invoice_no character varying not null, issue_date date not null, paid_amount numeric not null, status text not null, subtotal numeric not null, total_amount numeric not null, updated_at timestamp with time zone not null, vat_amount numeric not null, vat_rate numeric not null);
CREATE TABLE jobs (id serial, is_active boolean default true, name text);
CREATE TABLE machines (id serial, is_active boolean default true, name text, plate character varying);
CREATE TABLE payments (amount numeric not null, created_at timestamp with time zone not null, created_by_id integer, id serial, invoice_id integer not null, method text not null, notes text, payment_date date not null, reference character varying);
CREATE TABLE records (company_id integer, created_at timestamp without time zone default now(), created_by_id integer, dump_site_id integer, employee_id integer, id serial, job_id integer, machine_id integer, notes text, quantity numeric, subcontractor_id integer, total numeric, unit_id integer, unit_price numeric, updated_at timestamp with time zone default now(), work_date date not null);
CREATE TABLE subcontractors (company_id integer not null, id serial, is_active boolean default true, name text not null);
CREATE TABLE units (id serial, name text);
CREATE TABLE users (created_at timestamp with time zone not null, email character varying not null, full_name character varying not null, hashed_password character varying not null, id serial, is_active boolean not null, role text not null, updated_at timestamp with time zone not null);
ALTER TABLE companies ADD PRIMARY KEY (id);
ALTER TABLE companies ADD UNIQUE (name);
ALTER TABLE dump_sites ADD PRIMARY KEY (id);
ALTER TABLE dump_sites ADD UNIQUE (name);
ALTER TABLE employees ADD PRIMARY KEY (id);
ALTER TABLE employees ADD UNIQUE (name);
ALTER TABLE invoices ADD PRIMARY KEY (id);
ALTER TABLE jobs ADD PRIMARY KEY (id);
ALTER TABLE jobs ADD UNIQUE (name);
ALTER TABLE machines ADD PRIMARY KEY (id);
ALTER TABLE machines ADD UNIQUE (name);
ALTER TABLE payments ADD PRIMARY KEY (id);
ALTER TABLE records ADD PRIMARY KEY (id);
ALTER TABLE subcontractors ADD PRIMARY KEY (id);
ALTER TABLE subcontractors ADD UNIQUE (company_id, name);
ALTER TABLE units ADD PRIMARY KEY (id);
ALTER TABLE units ADD UNIQUE (name);
ALTER TABLE users ADD PRIMARY KEY (id);
ALTER TABLE invoices ADD FOREIGN KEY (company_id) REFERENCES companies(id);
ALTER TABLE invoices ADD FOREIGN KEY (created_by_id) REFERENCES users(id);
ALTER TABLE payments ADD FOREIGN KEY (created_by_id) REFERENCES users(id);
ALTER TABLE payments ADD FOREIGN KEY (invoice_id) REFERENCES invoices(id);
ALTER TABLE records ADD FOREIGN KEY (company_id) REFERENCES companies(id);
ALTER TABLE records ADD FOREIGN KEY (dump_site_id) REFERENCES dump_sites(id);
ALTER TABLE records ADD FOREIGN KEY (employee_id) REFERENCES employees(id);
ALTER TABLE records ADD FOREIGN KEY (job_id) REFERENCES jobs(id);
ALTER TABLE records ADD FOREIGN KEY (machine_id) REFERENCES machines(id);
ALTER TABLE records ADD FOREIGN KEY (subcontractor_id) REFERENCES subcontractors(id);
ALTER TABLE records ADD FOREIGN KEY (unit_id) REFERENCES units(id);
ALTER TABLE subcontractors ADD FOREIGN KEY (company_id) REFERENCES companies(id);
INSERT INTO companies(name) VALUES ('Alfa Yapı'),('BETA İNŞAAT'); INSERT INTO employees(name) VALUES ('Ali Usta'),('Veli Usta');
INSERT INTO machines(name) VALUES ('JCB Kepçe'),('34ZZ1234'); INSERT INTO jobs(name) VALUES ('Moloz'); INSERT INTO units(name) VALUES ('Saat'),('Sefer');
INSERT INTO records(work_date,company_id,employee_id,machine_id,job_id,quantity,unit_id,unit_price,total) VALUES (current_date,1,1,1,1,2,1,500,1000);
"""
# canlı veritabanındaki gibi: eksik bağlantılı kayıt, adsız tanım, eski not
ODD = """INSERT INTO companies(name) VALUES (NULL); INSERT INTO units(name) VALUES (NULL);
INSERT INTO records(work_date, notes) VALUES (current_date - 300, 'eski not');"""


@pytest.fixture(scope="session")
def A():
    c = psycopg2.connect(URL)
    with c, c.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;" + OLD)
    c.close()
    import app
    app.bootstrap()  # ikinci çalıştırma zararsız olmalı
    return app


def sql(s, a=()):
    c = psycopg2.connect(URL)
    with c, c.cursor() as cur:
        cur.execute(s, a or None)
        r = cur.fetchall() if cur.description else None
    c.close()
    return r


class User:
    def __init__(self, A, name, pw):
        self.c = A.app.test_client()
        r = self.post("/giris", ad=name, sifre=pw)
        assert r.status_code == 302, r.text

    def post(self, url, **d):
        page = self.c.get("/giris" if url == "/giris" else "/sifre").text
        d["csrf"] = re.search(r'name="csrf" value="([^"]+)', page)[1]
        h = {"X-CSRF": d["csrf"]} if url.startswith("/fis/") else {}
        return self.c.post(url, data=d, headers=h, content_type="multipart/form-data")

    def get(self, u):
        return self.c.get(u)


@pytest.fixture(scope="session")
def boss(A):
    b = User(A, "patron", "cok-gizli-1")
    assert b.get("/fisler").status_code == 302  # ilk girişte şifre değişmeli
    b.post("/sifre", eski="cok-gizli-1", yeni="yeni-patron-1", tekrar="yeni-patron-1")
    return b


def make_worker(A, boss, name, emp):
    boss.post("/kullanicilar", ad=name, rol="calisan", calisan=emp)
    tmp = re.search(r"Geçici şifre: (\S+)", boss.get("/kullanicilar").text)[1]
    w = User(A, name, tmp)
    assert w.get("/islerim").status_code == 302  # önce şifre değişmeli
    w.post("/sifre", eski=tmp, yeni="yeni-sifre-1", tekrar="yeni-sifre-1")
    assert w.get("/islerim").status_code == 200
    return w


@pytest.fixture(scope="session")
def ali(A, boss):
    return make_worker(A, boss, "ali", "Ali Usta")


T = date.today()
D = lambda n, h="18:00:00": f"[{(T - timedelta(days=n)):%d.%m.%Y} {h}]"


def chat(*lines):
    return "\n".join(lines).encode()


def upload(boss, data):
    r = boss.post("/yukle", tur="whatsapp", dosya=(io.BytesIO(data), "sohbet.txt"))
    assert r.status_code == 302
    return boss.get("/fisler").text


def slips(where="TRUE"):
    return sql(f"SELECT id, company, machine, quantity::float, unit, status, work_date, employee_id, detail FROM slips WHERE {where} ORDER BY id")


def test_old_data_kept(A):
    assert sql("SELECT count(*), sum(total) FROM records") == [(1, 1000.0)]


def test_auth_walls(A, boss, ali):
    anon = A.app.test_client()
    pages = ["/fisler", "/yukle", "/eslestir", "/kayitlar", "/kayit/yeni", "/kayit/1", "/hakedis", "/hakedis/indir", "/fiyatlar", "/tanimlar", "/kullanicilar"]
    for p in pages:
        assert anon.get(p).status_code == 302, p
        assert ali.get(p).status_code == 403, p
        assert boss.get(p).status_code in (200, 302), p
    for p in ["/fis/1/onayla", "/fis/1/reddet", "/fis/1/gerial", "/fis/1/cogalt", "/fisler/toplu-onay", "/kayitlar", "/hakedis", "/fiyatlar", "/kullanicilar"]:
        assert ali.post(p).status_code == 403, p
    assert boss.c.post("/kayitlar", data={"id": 1}).status_code == 400  # csrf yok
    assert sql("SELECT count(*) FROM records")[0][0] == 1


def test_import_repeat_and_edit(A, boss):
    sql("INSERT INTO app_settings VALUES ('baslangic', %s)", ((T - timedelta(days=3)).isoformat(),))
    first = [f"{D(9)} Ali U: Jcb kepçe alfa yapı moloz 9 saat", f"{D(2)} Ali U: Jcb kepçe alfa yapıya moloz yükleme 1 buçuk saat\nGama evleri kum taşıma 2 saat\n85 litre mazot alındı",
             f"{D(2)} Ali U: Jcb kepçe alfa yapıya moloz yükleme 1 buçuk saat\nGama evleri kum taşıma 2 saat\n85 litre mazot alındı",
             f"{D(1)} Veli: 34 zz 12 34\nBeta inşaat 3 sefer moloz bolluca döküm"]
    upload(boss, chat(*first))
    assert len(slips()) == 4  # eski gün alınmadı, kopya tek sayıldı
    upload(boss, chat(*first))
    assert len(slips()) == 4  # aynı dosya ikinci kez
    upload(boss, chat(*first, f"{D(0, '00:01:00')} Veli: Beta inşaat 2 sefer kum"))
    assert len(slips()) == 5  # yalnızca yeni mesaj
    edited = first[:3] + [first[3].replace("3 sefer", "4 sefer") + " <Bu mesaj düzenlendi>"]
    upload(boss, chat(*edited))
    s = slips("machine='34ZZ1234'")
    assert len(s) == 1 and s[0][3] == 4 and s[0][1] == "BETA İNŞAAT"
    assert slips("company='Alfa Yapı'")[0][2:5] == ("JCB Kepçe", 1.5, "Saat")


def test_match(A, boss):
    boss.post("/eslestir", tur="kisi", ad=["Ali U", "Veli"], calisan_0="Ali Usta", makine_0="", calisan_1="Veli Usta", makine_1="34 ZZ 1234")
    assert all(s[7] for s in slips())
    boss.post("/eslestir", tur="sirket", ipucu="1", sec_0="1", ifade_0="Gama Ev, gamma ev", ad_0="Gama Konut")
    assert slips("company='Gama Konut'")


def form(s, **k):
    d = dict(tarih=s[6].isoformat(), calisan=s[7], sirket=s[1], makine=s[2], is_turu="Moloz", miktar=str(s[3]).replace(".", ","), birim=s[4])
    d["not"] = s[8]
    d.update(k)
    return d


def test_approve_undo_price(A, boss):
    boss.post("/fiyatlar", sirket="", makine="JCB Kepçe", birim="Saat", fiyat="1.000")
    boss.post("/fiyatlar", sirket="Alfa Yapı", makine="jcb kepce", birim="saat", fiyat="1.250,50")
    s = slips("company='Alfa Yapı'")[0]
    assert boss.post(f"/fis/{s[0]}/onayla", **form(s, miktar="")).status_code == 400
    assert boss.post(f"/fis/{s[0]}/onayla", **form(s)).json["ok"]
    assert boss.post(f"/fis/{s[0]}/onayla", **form(s)).status_code == 400  # iki kez olmaz
    assert sql("SELECT unit_price, total, price_source FROM records WHERE id>1") == [(1250.5, 1875.75, "liste")]
    assert boss.post(f"/fis/{s[0]}/gerial").json["ok"]
    assert sql("SELECT count(*) FROM records")[0][0] == 1
    assert boss.post(f"/fis/{s[0]}/onayla", **form(s)).json["ok"]
    g = slips("company='Gama Konut'")[0]
    boss.post(f"/fis/{g[0]}/onayla", **form(g))
    assert sql("SELECT total FROM records r JOIN companies c ON c.id=company_id WHERE c.name='Gama Konut'") == [(2000.0,)]  # genel fiyat


def test_bulk_skips_twins(A, boss):
    n = sql("SELECT count(*) FROM records")[0][0]
    upload(boss, chat(f"{D(1, '20:00:00')} Ali U: Jcb kepçe alfa yapı moloz 6 saat", f"{D(1, '21:00:00')} Veli: Jcb kepçe alfa yapı moloz 6 saat",
                      f"{D(1, '22:00:00')} Ali U: Jcb kepçe alfa yapı moloz 7 saat"))
    ids = [s[0] for s in slips("status='bekliyor'")]
    boss.post("/fisler/toplu-onay", id=ids)
    assert sql("SELECT notes FROM records WHERE quantity=7") == [("Jcb kepçe alfa yapı moloz 7 saat",)]
    assert sql("SELECT count(*) FROM records WHERE quantity=6")[0][0] == 0  # ikizler elle kontrol ister
    assert sql("SELECT count(*) FROM records")[0][0] > n


def test_worker(A, boss, ali):
    veli = make_worker(A, boss, "veli", "Veli Usta")
    ali.post("/islerim", tarih=T.isoformat(), metin="JCB kepçe Alfa yapı kanal kazma 3,5 saat")
    page = ali.get("/islerim").text
    assert "kanal kazma" in page and "₺" not in page and "1250" not in page and "1.250" not in page
    assert "3,5 saat" not in veli.get("/islerim").text
    sid = slips("source='site'")[0][0]
    veli.post(f"/islerim/{sid}/sil")
    assert slips("source='site'")
    ali.post(f"/islerim/{sid}/sil")
    assert not slips("source='site'")


def test_hakedis(A, boss):
    cid = sql("SELECT id FROM companies WHERE name='Alfa Yapı'")[0][0]
    m, u = sql("SELECT (SELECT id FROM machines WHERE name='JCB Kepçe'), (SELECT id FROM units WHERE name='Saat')")[0]
    url = f"/hakedis?sirket={cid}&bas={T - timedelta(days=40)}&bit={T}"
    assert boss.get(url).status_code == 200
    boss.post(url, tur="grup", sakla="sirket", **{f"g_{m}_{u}": "2.000"})
    assert sql("SELECT total FROM records WHERE id=1") == [(1000.0,)]  # elle girilmiş eski fiyat korunur
    assert sql("SELECT total FROM records WHERE quantity=7") == [(14000.0,)]
    rid = sql("SELECT id FROM records WHERE quantity=7")[0][0]
    boss.post(url, tur="satir", **{f"p_{rid}": "2.100", f"t_{rid}": "14.000"})
    assert sql("SELECT total, price_source FROM records WHERE id=%s", (rid,)) == [(14700.0, "elle")]
    boss.post(url, tur="grup", sakla="", **{f"g_{m}_{u}": "3000"})
    assert sql("SELECT total FROM records WHERE id=%s", (rid,)) == [(14700.0,)]
    assert sql("SELECT price::float FROM prices WHERE company_id=%s", (cid,)) == [(2000.0,)]
    q = url.replace("/hakedis?", "/hakedis/indir?") + "&sutun=work_date&sutun=job&sutun=note&sutun=total&avans=999.999&kdv=1&oran=20"
    pdf, x = boss.get(q + "&bicim=pdf"), boss.get(q + "&bicim=xlsx")
    assert pdf.data[:4] == b"%PDF" and x.data[:2] == b"PK"


def test_totals():
    import exports
    r = [{"total": 1000}]
    assert exports.summary(r, 200, 20)[-1] == ("Genel toplam", 960)
    assert exports.summary(r, 1500)[-1] == ("Genel toplam", -500)


def test_excel(A, boss):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["TARİH", "MAKİNE", "İŞ", "MİKTAR", "BİRİM", "BİRİM FYT"])
    wb.active.append(["05.03.2026", "JCB Kepçe", "=1+1", 2, "Saat", 750])
    b = io.BytesIO(); wb.save(b); b.seek(0)
    boss.post("/yukle", tur="excel", sirket="Alfa Yapı", calisan="", dosya=(b, "a.xlsx"))
    assert sql("SELECT work_date, unit_price::float FROM slips WHERE source='excel'") == [(date(2026, 3, 5), 750.0)]


def test_parser():
    from parser import parse_message as P
    t = datetime(2026, 12, 18, 19)
    a = P("34ZZ1234 kamyon Ocak 2.Sefer micir nakliyesi", t)
    assert [(i["miktar"], i["birim"], i["makine"]) for i in a] == [(2, "Sefer", "34 ZZ 1234")]
    a = P("17 Aralık Perşembe\n\nAlfa 1 .5 saat alçı verildi", t)
    assert a[0]["miktar"] == 1.5 and a[0]["tarih"] == date(2026, 12, 17)
    a = P("Beta villa\n(U55 mini kato)\n(4) saat kuyu\n(20) lt yakıt alındı", t)
    assert [(i["tur"], i["miktar"], i["makine"]) for i in a] == [("is", 4, "U55"), ("mazot", 20, "U55")]
    assert P("Bu mesaj silindi.", t) == [] and P("yarım yevmiye Alfa", t)[0]["miktar"] == .5


def test_login_lock(A):
    c = lambda: User(A, "veli", "yanlis")
    for _ in range(8):
        with pytest.raises(AssertionError):
            c()
    with pytest.raises(AssertionError):
        User(A, "veli", "yeni-sifre-1")


# ---------------------------------------------------------------- otomatik tanım, taşeron, PDF
def test_auto_people_machines_company(A, boss):
    lines = [f"{D(i % 3, f'1{i % 9}:0{i % 6}:00')} Can Şoför: 34 QQ 777\nbeta inşaattan {i + 1} sefer moloz" for i in range(12)]
    lines.append(f"{D(1, '09:00:00')} Can Şoför: Delta sitesi 3 sefer kum")
    lines.append(f"{D(1, '09:30:00')} Yeni Kişi: Vinç delta sitesine 2 saat")
    upload(boss, chat(*lines))
    assert sql("SELECT e.name, w.machine FROM wa_senders w JOIN employees e ON e.id=w.employee_id WHERE w.name='Can Şoför'") == [("Can Şoför", "34 QQ 777")]
    assert sql("SELECT count(*) FROM machines WHERE name IN ('34 QQ 777','Vinç')") == [(2,)]
    s = sql("SELECT machine, warnings, id, hint FROM slips WHERE sender='Can Şoför' AND detail LIKE 'Delta%'")[0]
    assert s[0] == "34 QQ 777" and "en sık" in s[1]
    # bir fişte şirket yazılınca aynı ifadeyi taşıyan diğeri kendiliğinden dolar
    x = [r for r in slips(f"id={s[2]}")][0]
    r = boss.post(f"/fis/{x[0]}/onayla", **form(x, sirket="Delta Site Yönetimi"))
    assert r.json["ogrenilen"] == 1
    assert sql("SELECT company FROM slips WHERE sender='Yeni Kişi'") == [("Delta Site Yönetimi",)]
    # dolu gelen şirketi bir kez değiştirmek istisnadır, öğrenileni bozmaz
    y = slips("sender='Yeni Kişi'")[0]
    boss.post(f"/fis/{y[0]}/onayla", **form(y, sirket="Başka Firma"))
    assert sql("SELECT DISTINCT name FROM aliases WHERE phrase LIKE 'delta%'") == [("Delta Site Yönetimi",)]


def test_subcontractors(A, boss):
    ids = dict(sql("SELECT name, id FROM companies"))
    alfa, beta = ids["Alfa Yapı"], ids["BETA İNŞAAT"]
    for c, n in ((alfa, "Kaya Mimarlık"), (alfa, "Sıvacı Rıza"), (beta, "Kaya Mimarlık")):  # aynı ad iki şirkette
        boss.post("/tanimlar", tablo="subcontractors", sirket=c, ad=n)
    upload(boss, chat(f"{D(0, '00:02:00')} Ali U: Jcb kepçe alfa yapıda kaya mimarlığa kum 1 saat\nAlfa yapı sıvacı rızaya alçı 2 saat\nAlfa yapı yol 4 saat"))
    got = {r[0]: r for r in sql("SELECT quantity::int, company, subcontractor, id FROM slips WHERE sent_at::time='00:02' AND sender='Ali U'")}
    assert [got[k][1:3] for k in (1, 2, 4)] == [("Alfa Yapı", "Kaya Mimarlık"), ("Alfa Yapı", "Sıvacı Rıza"), ("Alfa Yapı", None)]
    for k in (1, 2, 4):
        x = slips(f"id={got[k][3]}")[0]
        assert boss.post(f"/fis/{x[0]}/onayla", **form(x, taseron=got[k][2] or "", fiyat="100")).json["ok"]
    sid = {r[1]: r[0] for r in sql("SELECT id, name FROM subcontractors WHERE company_id=%s", (alfa,))}
    base = f"/hakedis?sirket={alfa}&bas={T - timedelta(days=1)}&bit={T}"
    note = lambda q: [n for n in ("kaya mimarlığa", "sıvacı rızaya", "yapı yol") if n in boss.get(base + q).text]
    assert note("") == ["kaya mimarlığa", "sıvacı rızaya", "yapı yol"]
    assert note(f"&taseron={sid['Kaya Mimarlık']}") == ["kaya mimarlığa"]
    assert note(f"&taseron={sid['Kaya Mimarlık']}&taseron={sid['Sıvacı Rıza']}") == ["kaya mimarlığa", "sıvacı rızaya"]
    assert note(f"&taseron=0&taseron={sid['Sıvacı Rıza']}") == ["sıvacı rızaya", "yapı yol"]


def test_old_edit_bugs(A, boss):
    """Eski sürüm: miktar değişince tutar güncellenmiyordu; aynı adlı taşeron karışıyordu."""
    alfa = sql("SELECT id FROM companies WHERE name='Alfa Yapı'")[0][0]
    rid = sql("SELECT r.id FROM records r JOIN subcontractors s ON s.id=subcontractor_id WHERE s.name='Kaya Mimarlık'")[0][0]
    boss.post(f"/kayit/{rid}", tarih=T.isoformat(), calisan=1, sirket="Alfa Yapı", makine="JCB Kepçe", miktar="20", birim="Saat", is_turu="Moloz",
              taseron="Kaya Mimarlık", fiyat="100", tutar="")
    assert sql("SELECT r.total, s.company_id FROM records r JOIN subcontractors s ON s.id=subcontractor_id WHERE r.id=%s", (rid,)) == [(2000.0, alfa)]


def test_excel_twice_is_flagged(A, boss):
    from openpyxl import Workbook
    def up():
        wb = Workbook(); wb.active.append(["TARİH", "MAKİNE", "İŞ", "MİKTAR", "BİRİM", "BİRİM FYT"])
        wb.active.append([T, "JCB Kepçe", "Kazı", 9.5, "Saat", 10])
        b = io.BytesIO(); wb.save(b); b.seek(0)
        boss.post("/yukle", tur="excel", sirket="Alfa Yapı", calisan="", dosya=(b, "a.xlsx"))
    up()
    a = slips("source='excel' AND quantity=9.5")
    boss.post("/fisler/toplu-onay", id=[a[0][0]])
    up()
    b = slips("source='excel' AND quantity=9.5 AND status='bekliyor'")
    boss.post("/fisler/toplu-onay", id=[b[0][0]])
    assert sql("SELECT count(*) FROM records WHERE quantity=9.5") == [(1,)]


def test_rls(A):
    assert sql("SELECT bool_and(relrowsecurity) FROM pg_class WHERE relname = ANY(%s)", (A.db.TABLES,)) == [(True,)]


@pytest.mark.parametrize("yon", ["dikey", "yatay", None])
def test_pdf_never_overflows(yon):
    from pypdf import PdfReader
    import exports
    r = dict(work_date=T, company="Uzunca Adlı İnşaat Sanayi ve Ticaret Limited Şirketi", subcontractor="Çok Uzun Taşeron Mimarlık", machine="Doosan 225 Ekskavatör",
             employee="Abdurrahman Çalışkanoğlu", job="Malzeme Taşıma/İndirme", quantity=1234.5, unit="Yevmiye", unit_price=1234567.89, total=98765432.1,
             dump_site="İBB Odayeri", note="kelime " * 400 + "B" * 300)
    pdf = PdfReader(io.BytesIO(exports.pdf([r, dict(r, note="kısa")] * 3, list(exports.COLUMNS), "Başlık", "Alt", "subcontractor", 0, None, yon)))
    W, H = (float(x) for x in pdf.pages[0].mediabox[2:])
    assert (W > H) == (yon != "dikey")
    from reportlab.pdfbase.pdfmetrics import stringWidth
    seen = 0
    for p in pdf.pages:
        def visit(text, cm, tm, font, size):
            nonlocal seen
            if text.strip():
                x = tm[4] * cm[0] + cm[4]
                assert x >= 29 and x + max(stringWidth(t, "TR", size) for t in text.split("\n")) <= W - 28, text
                seen += len(text.split())
        p.extract_text(visitor_text=visit)
    assert seen > 1200  # uzun açıklama kesilmeden sonraki sayfaya geçer


def test_incomplete_old_rows(A, boss, ali):
    sql(ODD)
    d = T - timedelta(days=300)
    page = boss.get(f"/kayitlar?bas={d}&bit={d}").text
    assert "(şirket boş)" in page and "eski not" in page
    rid = sql("SELECT id FROM records WHERE company_id IS NULL")[0][0]
    for u in (f"/kayit/{rid}", "/fisler", "/hakedis", "/tanimlar", "/fiyatlar", "/eslestir", "/yukle", "/kullanicilar"):
        assert boss.get(u).status_code == 200, u
    boss.post(f"/kayit/{rid}", **{"tarih": d.isoformat(), "calisan": 1, "sirket": "Alfa Yapı", "makine": "Vinç", "miktar": "2", "birim": "Saat",
                                  "is_turu": "Moloz", "fiyat": "10", "tutar": "", "not": "eski not"})
    assert sql("SELECT total::float, notes FROM records WHERE id=%s", (rid,)) == [(20.0, "eski not")]
    assert ali.get(f"/islerim?ay={d:%Y-%m}").status_code == 200


def test_other_tables_untouched(A):
    assert sql("SELECT bool_or(relrowsecurity) FROM pg_class WHERE relname IN ('users','invoices','payments')") == [(False,)]
    assert sql("SELECT count(*) FROM information_schema.columns WHERE table_name='users' AND table_schema='public'") == [(8,)]
