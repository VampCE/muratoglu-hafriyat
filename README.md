# Muratoğlu Hafriyat – kayıt ve hakediş sitesi

Flask + PostgreSQL. Eski Streamlit uygulamasının veritabanını kullanır; açılışta yeni tabloları ekler,
eski kayıtları değiştirmez.

## Yayına almadan önce
1. **Veritabanını yedekleyin:** `pg_dump "$DATABASE_URL" > yedek.sql`
2. İlk denemeyi mümkünse boş ya da kopya bir veritabanıyla yapın.
3. GitHub deposunu **private** yapın. WhatsApp dosyalarını ve şifreleri depoya koymayın.

## Yayına alma: Render (ücretsiz) + Supabase
1. Bu klasördeki dosyaları **private** bir GitHub deposuna koyun (`Dockerfile` en üst klasörde olmalı).
2. Supabase'de projeyi açın, üstteki **Connect** düğmesinden **Session pooler** adresini kopyalayın (port 5432).
   "Direct connection" adresi IPv6 ister, Render'dan bağlanmaz. Şifrede özel karakter varsa URL kodlaması gerekir.
3. Render'da **New > Web Service** ile depoyu seçin. Dil: Docker, plan: Free, sağlık adresi: `/saglik`.
   Bölgeyi Supabase bölgenize en yakın seçin.
4. Aşağıdaki değişkenleri Render'ın Environment bölümüne girin ve yayınlayın.
5. Siteye girip şifrenizi değiştirin, sonra `ADMIN_PASSWORD` değişkenini silin.
6. Yeni site düzgün çalışınca eski Streamlit uygulamasını kapatın: girişsiz olduğu için aynı verilere herkes erişebilir.

Site HTTPS üzerinden açılmalıdır (Render bunu kendisi sağlar).

| Ortam değişkeni | Açıklama |
|---|---|
| `DATABASE_URL` | PostgreSQL adresi. Eski uygulamadaki değerin aynısı |
| `SECRET_KEY` | Uzun rastgele metin: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_USER` | İlk yöneticinin kullanıcı adı (boşsa `yonetici`) |
| `ADMIN_PASSWORD` | İlk yöneticinin geçici şifresi, en az 8 karakter. İlk girişte değiştirilir; sonra bu değişkeni silin |

## Bilgisayarda deneme
    pip install -r requirements.txt
    LOCAL=1 DATABASE_URL=postgresql://... ADMIN_PASSWORD=... python app.py    # http://localhost:8000

`LOCAL=1` yalnızca bilgisayarda deneme içindir, yayında kullanmayın.

## İlk kullanım
1. **WhatsApp yükle:** sohbeti “Medyasız” dışa aktarıp yükleyin. Başlangıç tarihi 26.12.2026.
2. **Eşleştirme:** çalışan ve makineler kendiliğinden tanımlanır; şirket önerilerini kontrol edip kaydedin.
3. **Fişler:** kontrol edip onaylayın.
4. **Hakediş:** makine ve birim başına toplu fiyat girin, gereken satırları özelleştirin, PDF/Excel alın.
5. **Kullanıcılar:** her çalışana ayrı hesap açın.

## Testler
    TEST_DATABASE_URL=postgresql://.../bos_db python -m pytest tests    # o veritabanını SİLER

Dosyalar: `parser.py` mesaj okuyucu, `app.py` sayfalar ve yetkiler, `db.py` tablolar, `exports.py` PDF/Excel.
