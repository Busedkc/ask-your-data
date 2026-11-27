"""ask-your-data: doğal dildeki soruyu SQL'e çevirip veritabanından cevaplayan LangGraph agent'ı.

Akış:  sql_uret -> sql_dogrula -> sql_calistir -> cevap_uret
                     |  hata         |  hata
                     +---- (en fazla 3 deneme) ---> sql_uret
"""
import os
import re
import sqlite3
import warnings
from datetime import date
from pathlib import Path
from typing import TypedDict

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, StateGraph

load_dotenv()
# Bazı modeller sabit sampling ayarı kullanıyor; temperature yok sayılınca çıkan uyarıyı gizle
warnings.filterwarnings("ignore", message=".*sampling parameter.*")

DB_PATH = Path(__file__).parent / "kablo.db"
MAX_DENEME = 3
MAX_SATIR = 200

YASAKLI = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex|truncate)\b",
    re.IGNORECASE,
)


class State(TypedDict, total=False):
    soru: str
    sql: str
    hata: str
    deneme: int
    kolonlar: list[str]
    satirlar: list[tuple]
    cevap: str


# --- Veritabanı yardımcıları ---------------------------------------------------

def baglan() -> sqlite3.Connection:
    """Veritabanını SALT OKUNUR açar: yazma sorguları SQLite seviyesinde reddedilir."""
    if not DB_PATH.exists():
        raise FileNotFoundError("kablo.db bulunamadı. Önce `python generate_data.py` çalıştır.")
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)


def sema_metni() -> str:
    """Tablo şemalarını ve birkaç örnek satırı LLM'e verilecek metne çevirir."""
    with baglan() as con:
        parcalar = []
        for (ad, ddl) in con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"):
            ornek = con.execute(f"SELECT * FROM {ad} LIMIT 3").fetchall()
            parcalar.append(f"{ddl}\n-- örnek satırlar: {ornek}")
    return "\n\n".join(parcalar)


def sql_guvenli_mi(sql: str) -> str | None:
    """Sorun varsa hata mesajı, yoksa None döner."""
    temiz = sql.strip().rstrip(";").strip()
    if not temiz:
        return "Boş sorgu."
    if ";" in temiz:
        return "Tek seferde sadece bir sorgu çalıştırılabilir."
    if not re.match(r"^(select|with)\b", temiz, re.IGNORECASE):
        return "Sadece SELECT sorgularına izin veriliyor."
    if YASAKLI.search(temiz):
        return "Sorguda veri değiştiren bir komut var, izin verilmiyor."
    return None


# --- LLM -----------------------------------------------------------------------

VARSAYILAN_MODELLER = "gemini-3.5-flash-lite,gemini-3.6-flash,gemini-2.5-flash"


def model_listesi() -> list[str]:
    """.env'deki GEMINI_MODEL virgülle ayrılmış liste olabilir: ilki ana model, diğerleri yedek."""
    return [m.strip() for m in os.getenv("GEMINI_MODEL", VARSAYILAN_MODELLER).split(",") if m.strip()]


def llm():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY bulunamadı. .env dosyanı kontrol et.")
    modeller = [
        ChatGoogleGenerativeAI(
            model=ad,
            google_api_key=api_key,
            temperature=0,
            timeout=60,       # cevap gelmezse 60 sn sonra hata ver
            max_retries=1,    # sessizce uzun süre beklemesin
        )
        for ad in model_listesi()
    ]
    # Ana model yoğunsa / hata verirse sıradaki modele geç
    return modeller[0].with_fallbacks(modeller[1:]) if len(modeller) > 1 else modeller[0]


def metin(yanit) -> str:
    """LLM yanıtını düz metne çevirir (içerik bazen parça listesi olarak gelir)."""
    icerik = yanit.content
    if isinstance(icerik, list):
        icerik = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in icerik)
    return icerik.strip()


# --- Graf düğümleri -----------------------------------------------------------

def sql_uret(state: State) -> State:
    onceki_hata = ""
    if state.get("hata"):
        onceki_hata = (
            f"\nÖnceki denemen hatalıydı.\nSorgu: {state.get('sql')}\nHata: {state['hata']}\n"
            "Hatayı düzelterek yeni bir sorgu yaz.\n"
        )
    prompt = f"""Sen bir kablo üretim şirketinin veri analistisin. Kullanıcının sorusunu
aşağıdaki SQLite veritabanında çalışacak TEK bir SELECT sorgusuna çevir.

Kurallar:
- Sadece SQL yaz, açıklama ya da ``` işareti ekleme.
- Bugünün tarihi: {date.today().isoformat()}. "Bu ay", "geçen yıl" gibi ifadeleri buna göre yorumla.
- Tarihler 'YYYY-MM-DD' formatında metin; strftime kullanabilirsin.
- Tutarlar TL cinsinden; sonuçları anlamlı yerlerde ROUND ile yuvarla.
- "En çok", "en az", "en yüksek" gibi sıralama sorularında, sıralamada kullandığın değeri
  (ör. toplam ciro, sipariş sayısı) de SELECT'e ekle; sadece isim döndürme.
- Soru bu veriyle cevaplanamıyorsa sadece CEVAPLANAMAZ yaz.

İş sözlüğü (terimleri buna göre yorumla):
- Ürün alan / sipariş veren / alıcı / "kim aldı" = müşteri (musteriler.musteri_adi).
- Satış temsilcisi şirketin kendi çalışanıdır; ürün almaz, müşterilere satış yapar.
  Sadece soru açıkça temsilci/satışçı/çalışan sorarsa satis_temsilcisi kullan.
- Ciro / satış tutarı / gelir = satislar.tutar_tl toplamı.
- Satış miktarı / kaç metre = satislar.miktar_metre toplamı.
- Sipariş sayısı = satislar tablosundaki kayıt sayısı.

Şema:
{sema_metni()}
{onceki_hata}
Soru: {state['soru']}
SQL:"""
    sql = metin(llm().invoke(prompt))
    sql = re.sub(r"^```(sql)?|```$", "", sql, flags=re.IGNORECASE | re.MULTILINE).strip()
    return {"sql": sql, "hata": "", "deneme": state.get("deneme", 0) + 1}


def sql_dogrula(state: State) -> State:
    if state["sql"].upper() == "CEVAPLANAMAZ":
        return {"cevap": "Bu soru mevcut veriyle cevaplanamıyor. Satış, ürün, müşteri ya da stokla ilgili bir şey sorabilirsin."}
    hata = sql_guvenli_mi(state["sql"])
    return {"hata": hata or ""}


def sql_calistir(state: State) -> State:
    try:
        with baglan() as con:
            cur = con.execute(state["sql"])
            kolonlar = [d[0] for d in cur.description]
            satirlar = cur.fetchmany(MAX_SATIR)
        return {"kolonlar": kolonlar, "satirlar": satirlar, "hata": ""}
    except sqlite3.Error as e:
        return {"hata": f"SQLite hatası: {e}"}


def cevap_uret(state: State) -> State:
    prompt = f"""Kullanıcının sorusu: {state['soru']}
Çalıştırılan SQL: {state['sql']}
Sonuç kolonları: {state['kolonlar']}
Sonuç satırları (en fazla {MAX_SATIR}): {state['satirlar']}

Bu sonuca dayanarak soruyu Türkçe, kısa ve net cevapla. Sayıları okunur biçimde yaz
(ör. 1.250.000 TL). Sonuçta olmayan bir bilgiyi uydurma. Sonuç boşsa bunu söyle."""
    return {"cevap": metin(llm().invoke(prompt))}


def hata_sonu(state: State) -> State:
    return {"cevap": f"Üzgünüm, {MAX_DENEME} denemede geçerli bir sorgu üretemedim. Son hata: {state['hata']}"}


# --- Yönlendirme --------------------------------------------------------------

def dogrulama_sonrasi(state: State) -> str:
    if state.get("cevap"):
        return "bitir"
    if state["hata"]:
        return "tekrar" if state["deneme"] < MAX_DENEME else "vazgec"
    return "calistir"


def calistirma_sonrasi(state: State) -> str:
    if state["hata"]:
        return "tekrar" if state["deneme"] < MAX_DENEME else "vazgec"
    return "cevapla"


def graf_olustur():
    g = StateGraph(State)
    g.add_node("sql_uret", sql_uret)
    g.add_node("sql_dogrula", sql_dogrula)
    g.add_node("sql_calistir", sql_calistir)
    g.add_node("cevap_uret", cevap_uret)
    g.add_node("hata_sonu", hata_sonu)

    g.set_entry_point("sql_uret")
    g.add_edge("sql_uret", "sql_dogrula")
    g.add_conditional_edges("sql_dogrula", dogrulama_sonrasi,
                            {"calistir": "sql_calistir", "tekrar": "sql_uret", "vazgec": "hata_sonu", "bitir": END})
    g.add_conditional_edges("sql_calistir", calistirma_sonrasi,
                            {"cevapla": "cevap_uret", "tekrar": "sql_uret", "vazgec": "hata_sonu"})
    g.add_edge("cevap_uret", END)
    g.add_edge("hata_sonu", END)
    return g.compile()


def sor(soru: str) -> State:
    return graf_olustur().invoke({"soru": soru, "deneme": 0})


if __name__ == "__main__":
    print("ask-your-data — çıkmak için boş satır gir.")
    print(f"Modeller (sırayla denenir): {', '.join(model_listesi())}\n")
    while soru := input("Soru: ").strip():
        sonuc = {}
        try:
            for adim in graf_olustur().stream({"soru": soru, "deneme": 0}):
                dugum, guncelleme = next(iter(adim.items()))
                print(f"  ✓ {dugum}")
                sonuc.update(guncelleme)
        except Exception as e:
            print(f"\n⚠ LLM servisine ulaşılamadı: {str(e)[:200]}\n  Biraz bekleyip tekrar dene ya da .env'de GEMINI_MODEL'i değiştir.\n")
            continue
        print(f"\nSQL: {sonuc.get('sql')}\n\n{sonuc['cevap']}\n")