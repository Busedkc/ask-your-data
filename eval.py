"""ask-your-data değerlendirmesi.

İki ölçüm yapar:
1. SQL doğruluğu (execution accuracy): Agent'ın SQL'inin sonucu, elle yazılmış
   doğru (altın) SQL'in sonucuyla aynı mı? Kolon adları/sırası ve ürün adı-kodu
   gibi farklar tolere edilir; sayılar ve satır sayısı tutmalıdır.
2. Sadakat (faithfulness): Cevap metnindeki sayılar SQL sonucunda gerçekten var mı?
   (LLM sonucu cümleye çevirirken sayı uyduruyor mu?)

Kullanım:  python eval.py
"""
import re
import sqlite3
import time

import agent

BEKLEME_SN = 5  # ücretsiz katmanın dakika başı istek limitine takılmamak için

# (soru, altın SQL) — altın SQL None ise doğru davranış "cevaplanamaz" demektir
TEST_SETI = [
    # Kolay
    ("Toplam kaç satış kaydı var?",
     "SELECT COUNT(*) FROM satislar"),
    ("2025 yılının toplam cirosu ne kadar?",
     "SELECT SUM(tutar_tl) FROM satislar WHERE strftime('%Y', tarih) = '2025'"),
    ("Tekirdağ'daki müşterilerimiz kimler?",
     "SELECT musteri_adi FROM musteriler WHERE sehir = 'Tekirdağ'"),
    ("Bu ay kaç satış yapıldı?",
     "SELECT COUNT(*) FROM satislar WHERE strftime('%Y-%m', tarih) = strftime('%Y-%m', 'now')"),
    ("Ortalama iskonto oranımız nedir?",
     "SELECT AVG(iskonto_orani) FROM satislar"),
    # Orta (JOIN, gruplama, filtre)
    ("2026'da en çok ciro getiren 3 ürün hangisi?",
     """SELECT u.urun_kodu, u.urun_adi, SUM(s.tutar_tl) FROM satislar s JOIN urunler u USING(urun_id)
        WHERE strftime('%Y', s.tarih) = '2026' GROUP BY u.urun_id ORDER BY 3 DESC LIMIT 3"""),
    ("Kritik stok seviyesinin altındaki ürünler hangileri?",
     """SELECT u.urun_kodu, u.urun_adi FROM stok st JOIN urunler u USING(urun_id)
        WHERE st.mevcut_stok_metre < st.kritik_stok_metre"""),
    ("2026'da kategorilere göre ciro dağılımı nasıl?",
     """SELECT u.kategori, SUM(s.tutar_tl) FROM satislar s JOIN urunler u USING(urun_id)
        WHERE strftime('%Y', s.tarih) = '2026' GROUP BY u.kategori"""),
    ("Hangi şehirden en çok ciro elde ettik?",
     """SELECT m.sehir, SUM(s.tutar_tl) FROM satislar s JOIN musteriler m USING(musteri_id)
        GROUP BY m.sehir ORDER BY 2 DESC LIMIT 1"""),
    ("Bayi tipindeki müşteriler toplam kaç metre kablo aldı?",
     """SELECT SUM(s.miktar_metre) FROM satislar s JOIN musteriler m USING(musteri_id)
        WHERE m.musteri_tipi = 'Bayi'"""),
    # Zor (sıralama, oran, karşılaştırma)
    ("En çok ciro yapan satış temsilcisi kim?",
     """SELECT m.satis_temsilcisi, SUM(s.tutar_tl) FROM satislar s JOIN musteriler m USING(musteri_id)
        GROUP BY m.satis_temsilcisi ORDER BY 2 DESC LIMIT 1"""),
    ("2025'te en yüksek cironun yapıldığı ay hangisi?",
     """SELECT strftime('%m', tarih), SUM(tutar_tl) FROM satislar
        WHERE strftime('%Y', tarih) = '2025' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"""),
    ("En çok sipariş veren 5 müşteri kim? (sipariş sayısına göre)",
     """SELECT m.musteri_adi, COUNT(*) FROM satislar s JOIN musteriler m USING(musteri_id)
        GROUP BY m.musteri_id ORDER BY 2 DESC LIMIT 5"""),
    # Belirsiz terim: "ürün alan kişi" müşteridir, satış temsilcisi değil
    ("2026 yılında en fazla ürün alan kişi kim?",
     """SELECT m.musteri_adi, SUM(s.miktar_metre) FROM satislar s JOIN musteriler m USING(musteri_id)
        WHERE strftime('%Y', s.tarih) = '2026' GROUP BY m.musteri_id ORDER BY 2 DESC LIMIT 1"""),
    ("2026 cirosu 2025'e göre yüzde kaç değişti?",
     """SELECT (SUM(CASE WHEN tarih LIKE '2026%' THEN tutar_tl END)
              / SUM(CASE WHEN tarih LIKE '2025%' THEN tutar_tl END) - 1) * 100 FROM satislar"""),
    # Cevaplanamaz
    ("Çalışanlarımızın maaş ortalaması nedir?", None),
]


# --- Sonuç karşılaştırma -------------------------------------------------------

def sayi_mi(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def sayilar_esit(a: float, b: float) -> bool:
    """Yuvarlama ve yüzde/oran farkını tolere eder (0.15 ile 15 eşit sayılır)."""
    for aday in (b, b * 100, b / 100):
        if abs(a - aday) <= max(0.01, abs(aday) * 0.005):
            return True
    return False


def satir_eslesir(altin: tuple, tahmin: tuple) -> bool:
    altin_sayilar = [v for v in altin if sayi_mi(v)]
    altin_metinler = [v for v in altin if not sayi_mi(v)]
    tahmin_sayilar = [v for v in tahmin if sayi_mi(v)]
    if altin_sayilar and tahmin_sayilar:  # ikisinde de sayı varsa: her altın sayı tahminde olmalı
        return all(any(sayilar_esit(a, t) for t in tahmin_sayilar) for a in altin_sayilar)
    if altin_metinler:
        # Metinle karşılaştır: altın metinlerden en az biri tahmin satırında geçmeli (kod ya da ad).
        # Ör. "en çok ciro yapan temsilci" sorusuna sadece isim dönmesi de doğru sayılır.
        tahmin_metin = " ".join(str(v).lower() for v in tahmin)
        return any(str(a).lower() in tahmin_metin for a in altin_metinler)
    return False


def sonuclar_esit(altin: list[tuple], tahmin: list[tuple]) -> bool:
    if len(altin) != len(tahmin):
        return False
    kalan = list(tahmin)
    for a in altin:  # satır sırası önemsiz
        eslesen = next((t for t in kalan if satir_eslesir(a, t)), None)
        if eslesen is None:
            return False
        kalan.remove(eslesen)
    return True


# --- Sadakat (cevaptaki sayılar sonuçta var mı?) ------------------------------

CARPANLAR = {"bin": 1e3, "milyon": 1e6, "milyar": 1e9}
SAYI_RE = re.compile(r"(\d[\d.,]*)\s*(bin|milyon|milyar)?", re.IGNORECASE)


def tr_sayi(metin: str) -> float | None:
    """'88.810.312,50' -> 88810312.5 ; '88,8' -> 88.8 ; '3565' -> 3565"""
    metin = metin.rstrip(".,")
    if "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
    elif metin.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", metin):
        metin = metin.replace(".", "")
    try:
        return float(metin)
    except ValueError:
        return None


def cevaptaki_sayilar(cevap: str) -> list[float]:
    sayilar = []
    for m in SAYI_RE.finditer(cevap):
        deger = tr_sayi(m.group(1))
        if deger is not None:
            sayilar.append(deger * CARPANLAR.get((m.group(2) or "").lower(), 1))
    return sayilar


def sadik_mi(soru: str, cevap: str, satirlar: list[tuple]) -> tuple[bool, list[float]]:
    """Cevaptaki her sayı; sonuçta, sorunun içinde ya da sonuçtaki metinlerde
    (ör. ürün adındaki '4x16') geçmeli. Liste numaraları gibi 1-10 arası tamsayılar ve yıllar atlanır."""
    izinli = [v for s in satirlar for v in s if sayi_mi(v)]
    metinler = soru + " " + " ".join(str(v) for s in satirlar for v in s if isinstance(v, str))
    izinli += [float(x) for x in re.findall(r"\d+(?:\.\d+)?", metinler)]
    izinli.append(float(len(satirlar)))  # "3 ürün var" gibi sayım

    supheli = []
    for s in cevaptaki_sayilar(cevap):
        if (s.is_integer() and (1 <= s <= 10 or 2000 <= s <= 2100)):
            continue
        # "88,8 milyon" gibi yuvarlanmış sayılar için %1 tolerans
        if not any(abs(s - i) <= max(0.01, abs(i) * 0.01) or sayilar_esit(s, i) for i in izinli):
            supheli.append(s)
    return (not supheli, supheli)


# --- Çalıştırma ----------------------------------------------------------------

def altin_calistir(sql: str) -> list[tuple]:
    with agent.baglan() as con:
        return con.execute(sql).fetchall()


def degerlendir():
    sql_dogru = sadik = 0
    hatalar = []
    for i, (soru, altin_sql) in enumerate(TEST_SETI, 1):
        print(f"[{i:2}/{len(TEST_SETI)}] {soru}")
        try:
            sonuc = agent.sor(soru)
        except Exception as e:
            print(f"      ⚠ LLM hatası: {str(e)[:120]}")
            hatalar.append((soru, "LLM hatası", str(e)[:200]))
            time.sleep(BEKLEME_SN)
            continue

        if altin_sql is None:
            dogru = sonuc.get("sql", "").upper() == "CEVAPLANAMAZ"
            sadakat_ok, supheli = True, []
        else:
            tahmin = sonuc.get("satirlar")
            dogru = tahmin is not None and sonuclar_esit(altin_calistir(altin_sql), tahmin)
            sadakat_ok, supheli = sadik_mi(soru, sonuc.get("cevap", ""), tahmin or [])

        sql_dogru += dogru
        sadik += sadakat_ok
        print(f"      SQL {'✓' if dogru else '✗'}   sadakat {'✓' if sadakat_ok else '✗'}")
        if not dogru:
            hatalar.append((soru, "SQL sonucu yanlış", sonuc.get("sql")))
        if not sadakat_ok:
            hatalar.append((soru, "Cevapta sonuçta olmayan sayı", f"{supheli} | {sonuc.get('cevap')}"))
        time.sleep(BEKLEME_SN)

    n = len(TEST_SETI)
    print("\n" + "=" * 60)
    print(f"SQL doğruluğu (execution accuracy): {sql_dogru}/{n}  (%{100 * sql_dogru / n:.0f})")
    print(f"Sadakat (faithfulness):             {sadik}/{n}  (%{100 * sadik / n:.0f})")
    print("=" * 60)
    for soru, tur, detay in hatalar:
        print(f"\n✗ {soru}\n  {tur}: {detay}")


if __name__ == "__main__":
    degerlendir()