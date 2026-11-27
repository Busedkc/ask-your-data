"""Kablo şirketi için sahte (sentetik) demo veritabanı üretir."""
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

random.seed(42)
DB_PATH = Path(__file__).parent / "kablo.db"

URUNLER = [
    # (kod, ad, kategori, birim_fiyat TL/metre, birim_maliyet)
    ("NYY-3x2.5", "NYY 3x2.5 mm² Yeraltı Kablosu", "Enerji", 48.0, 36.0),
    ("NYY-4x16", "NYY 4x16 mm² Yeraltı Kablosu", "Enerji", 310.0, 245.0),
    ("NYM-3x1.5", "NYM 3x1.5 mm² Antigron Kablo", "Tesisat", 22.0, 16.5),
    ("NYM-3x2.5", "NYM 3x2.5 mm² Antigron Kablo", "Tesisat", 34.0, 25.0),
    ("H05VV-F-3x1", "H05VV-F 3x1 mm² Fleks Kablo", "Tesisat", 18.0, 13.0),
    ("H07RN-F-4x6", "H07RN-F 4x6 mm² Kauçuk Kablo", "Endüstriyel", 165.0, 128.0),
    ("N2XH-5x10", "N2XH 5x10 mm² Halojensiz Kablo", "Enerji", 260.0, 198.0),
    ("CAT6-UTP", "CAT6 UTP Data Kablosu", "Data", 14.0, 9.5),
    ("CAT6A-FTP", "CAT6A F/FTP Data Kablosu", "Data", 27.0, 19.0),
    ("FO-12C-SM", "12 Core Singlemode Fiber Kablo", "Data", 21.0, 14.5),
    ("KOAKS-RG6", "RG6 Koaksiyel Kablo", "Data", 9.0, 6.0),
    ("SOLAR-6", "Solar PV Kablo 6 mm²", "Enerji", 38.0, 27.0),
]

MUSTERILER = [
    # (ad, tip, sehir)
    ("Marmara Elektrik Bayi", "Bayi", "İstanbul"),
    ("Anadolu Yapı Market", "Bayi", "Ankara"),
    ("Ege Enerji Taahhüt", "Taahhüt", "İzmir"),
    ("Trakya Elektrik", "Bayi", "Tekirdağ"),
    ("Bursa Otomasyon", "Endüstriyel", "Bursa"),
    ("Kuzey İnşaat", "Taahhüt", "İstanbul"),
    ("GüneşPark Solar", "Endüstriyel", "Konya"),
    ("Akdeniz Elektrik Bayi", "Bayi", "Antalya"),
    ("Netlink Telekom", "Endüstriyel", "İstanbul"),
    ("Çorlu Tekstil OSB", "Endüstriyel", "Tekirdağ"),
    ("Karadeniz Yapı", "Taahhüt", "Samsun"),
    ("Kocaeli Kablo Ticaret", "Bayi", "Kocaeli"),
    ("Doğu Elektrik", "Bayi", "Erzurum"),
    ("Mavi Data Sistemleri", "Endüstriyel", "Ankara"),
    ("Delta Konut Projeleri", "Taahhüt", "Bursa"),
]

TEMSILCILER = ["Ahmet Yılmaz", "Elif Kaya", "Murat Demir", "Zeynep Şahin"]

# Mevsimsellik: inşaat sezonu (ilkbahar-yaz) daha yoğun
AY_CARPANI = {1: 0.7, 2: 0.75, 3: 0.95, 4: 1.1, 5: 1.2, 6: 1.25,
              7: 1.2, 8: 1.1, 9: 1.05, 10: 0.95, 11: 0.85, 12: 0.75}

# Müşteri tipi -> tercih ettiği kategoriler
TERCIH = {
    "Bayi": ["Tesisat", "Tesisat", "Data", "Enerji"],
    "Taahhüt": ["Enerji", "Enerji", "Tesisat", "Data"],
    "Endüstriyel": ["Endüstriyel", "Enerji", "Data"],
}


def olustur():
    if DB_PATH.exists():
        DB_PATH.unlink()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cur.executescript("""
    CREATE TABLE urunler (
        urun_id INTEGER PRIMARY KEY,
        urun_kodu TEXT UNIQUE NOT NULL,
        urun_adi TEXT NOT NULL,
        kategori TEXT NOT NULL,            -- Enerji, Tesisat, Data, Endüstriyel
        birim_fiyat_tl REAL NOT NULL,      -- metre başına liste satış fiyatı
        birim_maliyet_tl REAL NOT NULL     -- metre başına üretim maliyeti
    );
    CREATE TABLE musteriler (
        musteri_id INTEGER PRIMARY KEY,
        musteri_adi TEXT NOT NULL,
        musteri_tipi TEXT NOT NULL,        -- Bayi, Taahhüt, Endüstriyel
        sehir TEXT NOT NULL,
        satis_temsilcisi TEXT NOT NULL
    );
    CREATE TABLE satislar (
        satis_id INTEGER PRIMARY KEY,
        tarih DATE NOT NULL,               -- YYYY-MM-DD
        musteri_id INTEGER NOT NULL REFERENCES musteriler(musteri_id),
        urun_id INTEGER NOT NULL REFERENCES urunler(urun_id),
        miktar_metre INTEGER NOT NULL,
        iskonto_orani REAL NOT NULL,       -- 0.00 - 0.20
        tutar_tl REAL NOT NULL             -- iskonto sonrası net tutar
    );
    CREATE TABLE stok (
        urun_id INTEGER PRIMARY KEY REFERENCES urunler(urun_id),
        mevcut_stok_metre INTEGER NOT NULL,
        kritik_stok_metre INTEGER NOT NULL,
        guncelleme_tarihi DATE NOT NULL
    );
    """)

    cur.executemany(
        "INSERT INTO urunler (urun_kodu, urun_adi, kategori, birim_fiyat_tl, birim_maliyet_tl) VALUES (?,?,?,?,?)",
        URUNLER)
    cur.executemany(
        "INSERT INTO musteriler (musteri_adi, musteri_tipi, sehir, satis_temsilcisi) VALUES (?,?,?,?)",
        [(a, t, s, random.choice(TEMSILCILER)) for a, t, s in MUSTERILER])

    urunler = cur.execute("SELECT urun_id, kategori, birim_fiyat_tl FROM urunler").fetchall()
    musteriler = cur.execute("SELECT musteri_id, musteri_tipi FROM musteriler").fetchall()

    satislar = []
    gun = date(2025, 1, 1)
    bitis = date(2026, 11, 25)
    while gun <= bitis:
        if gun.weekday() < 6:  # pazar hariç
            ort = 6 * AY_CARPANI[gun.month] * (1.15 if gun.year == 2026 else 1.0)
            for _ in range(max(0, int(random.gauss(ort, 2)))):
                m_id, m_tip = random.choice(musteriler)
                kategori = random.choice(TERCIH[m_tip])
                u_id, _, fiyat = random.choice([u for u in urunler if u[1] == kategori])
                miktar = random.choice([100, 200, 250, 500, 1000, 2000, 5000])
                if m_tip == "Taahhüt":
                    miktar *= 2
                iskonto = round(random.choice([0, 0, 0.03, 0.05, 0.08, 0.10, 0.15]), 2)
                fiyat_yil = fiyat * (1.25 if gun.year == 2026 else 1.0)  # yıllık zam
                tutar = round(miktar * fiyat_yil * (1 - iskonto), 2)
                satislar.append((gun.isoformat(), m_id, u_id, miktar, iskonto, tutar))
        gun += timedelta(days=1)

    cur.executemany(
        "INSERT INTO satislar (tarih, musteri_id, urun_id, miktar_metre, iskonto_orani, tutar_tl) VALUES (?,?,?,?,?,?)",
        satislar)

    stok = []
    kritikteki = set(random.sample([u[0] for u in urunler], 3))  # 3 ürün kritik seviyenin altında
    for u_id, _, _ in urunler:
        kritik = random.choice([5000, 10000, 20000])
        oran = random.uniform(0.3, 0.9) if u_id in kritikteki else random.uniform(1.2, 4)
        mevcut = int(kritik * oran)
        stok.append((u_id, mevcut, kritik, bitis.isoformat()))
    cur.executemany("INSERT INTO stok VALUES (?,?,?,?)", stok)

    con.commit()
    con.close()
    print(f"Oluşturuldu: {DB_PATH} | {len(satislar)} satış kaydı")


if __name__ == "__main__":
    olustur()