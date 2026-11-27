"""ask-your-data — Streamlit arayüzü.  Çalıştırmak için:  streamlit run app.py"""
import pandas as pd
import streamlit as st

import agent

st.set_page_config(page_title="ask-your-data", page_icon="📊", layout="centered")

ORNEK_SORULAR = [
    "2026'da en çok ciro getiren 3 ürün hangisi?",
    "Kritik stok seviyesinin altındaki ürünler hangileri?",
    "2025'te aylara göre ciro nasıl değişti?",
    "Şehirlere göre toplam ciro nedir?",
]


def tr_bicimleyici(kolon: pd.Series):
    """Kolondaki tüm sayılar için ortak bir Türkçe biçim seçer:
    tam sayılar '3.565', tutarlar '25.181.510,50', oranlar '0,0612'."""
    sayilar = kolon.dropna()
    if (sayilar == sayilar.round()).all():
        kalip = "{:,.0f}"
    elif (sayilar.abs() < 1).all():
        kalip = "{:,.4f}"
    else:
        kalip = "{:,.2f}"

    def bicimle(x):
        if pd.isna(x):
            return ""
        return kalip.format(x).replace(",", "X").replace(".", ",").replace("X", ".")
    return bicimle


def grafik_ciz(df: pd.DataFrame):
    """Sonuç 'etiket + sayı' şeklindeyse otomatik grafik çizer; değilse hiçbir şey yapmaz."""
    if len(df) < 2 or len(df.columns) < 2:
        return
    etiket = df.columns[0]
    sayisal = [c for c in df.columns[1:] if pd.api.types.is_numeric_dtype(df[c])]
    if not sayisal:
        return
    # Sayı kolonları benzer ölçekteyse (ör. mevcut stok - kritik stok) hepsini birlikte çiz;
    # ölçekler çok farklıysa (ör. ciro - adet) küçük olan görünmez olur, sadece ilkini çiz.
    enbuyukler = df[sayisal].abs().max()
    if len(sayisal) > 1 and enbuyukler.min() > 0 and enbuyukler.max() / enbuyukler.min() <= 10:
        cizilecek = sayisal
    else:
        cizilecek = sayisal[:1]
    veri = df.set_index(etiket)[cizilecek]

    # İlk kolon tarih/ay gibi görünüyorsa çizgi, değilse çubuk grafik
    zaman_gibi = df[etiket].astype(str).str.match(r"^\d{4}(-\d{2})?(-\d{2})?$|^\d{1,2}$").all()
    if zaman_gibi:
        st.line_chart(veri.sort_index())
    else:
        st.bar_chart(veri, horizontal=True, sort=False, stack=False)


st.title("📊 ask-your-data")
st.caption("Şirket verilerine doğal dilde soru sorun. Örnek veri: kablo üretim ve satış veritabanı.")

if "soru" not in st.session_state:
    st.session_state.soru = ""

st.write("**Örnek sorular:**")
kolonlar = st.columns(2)
for i, ornek in enumerate(ORNEK_SORULAR):
    if kolonlar[i % 2].button(ornek, width="stretch"):
        st.session_state.soru = ornek

with st.form("soru_formu"):
    soru = st.text_input("Sorunuz", key="soru", placeholder="Ör. Bu yıl en çok alım yapan müşteri kim?")
    gonder = st.form_submit_button("Sor", type="primary")

if gonder or (soru and st.session_state.get("son_soru") != soru):
    st.session_state.son_soru = soru
    if soru.strip():
        with st.spinner("Veriye bakılıyor..."):
            try:
                st.session_state.sonuc = agent.sor(soru)
            except Exception as e:
                st.session_state.sonuc = None
                st.error(f"LLM servisine şu an ulaşılamıyor, biraz sonra tekrar deneyin.\n\n`{str(e)[:200]}`")

sonuc = st.session_state.get("sonuc")
if sonuc:
    st.markdown("### Cevap")
    st.markdown(sonuc["cevap"])

    if sonuc.get("satirlar") is not None:
        df = pd.DataFrame(sonuc["satirlar"], columns=sonuc["kolonlar"])
        grafik_ciz(df)
        with st.expander(f"Sonuç tablosu ({len(df)} satır)"):
            bicimler = {k: tr_bicimleyici(df[k]) for k in df.select_dtypes("number").columns}
            st.dataframe(df.style.format(bicimler), hide_index=True)

    if sonuc.get("sql") and sonuc["sql"].upper() != "CEVAPLANAMAZ":
        with st.expander("Çalıştırılan SQL"):
            st.code(sonuc["sql"], language="sql")
            if sonuc.get("deneme", 1) > 1:
                st.caption(f"İlk denemede hata alındı, {sonuc['deneme']}. denemede düzeltildi.")

with st.sidebar:
    st.markdown("### Nasıl çalışır?")
    st.markdown(
        "1. Soru, LLM ile SQL sorgusuna çevrilir\n"
        "2. Sorgu güvenlik kontrolünden geçer (sadece `SELECT`)\n"
        "3. Veritabanı **salt okunur** modda sorgulanır\n"
        "4. Hata olursa sorgu otomatik düzeltilir (en fazla 3 deneme)\n"
        "5. Sonuç Türkçe olarak özetlenir\n\n"
        "Sayıları LLM değil, veritabanı hesaplar."
    )