# ask-your-data

Şirket verilerine doğal dilde soru sorup cevap alan bir yapay zekâ asistanı.
"2026'da en çok ciro getiren 3 ürün hangisi?" diye soruyorsunuz; asistan soruyu SQL'e çeviriyor,
veritabanında çalıştırıyor ve sonucu Türkçe bir cevap, tablo ve grafikle gösteriyor.

Örnek veri olarak bir kablo üretim ve satış şirketini taklit eden sentetik bir veritabanı kullanılıyor
(ürünler, müşteriler, satışlar, stok).

![Ana ekran](docs/ekran-1.png)
![Kritik stok sorusu](docs/ekran-2.png)

## Nasıl çalışır?

Agent [LangGraph](https://github.com/langchain-ai/langgraph) ile kuruldu. Her soru şu adımlardan geçiyor:

```mermaid
flowchart LR
    A[Soru] --> B[SQL üret]
    B --> C{Güvenlik<br/>kontrolü}
    C -- geçti --> D[SQL çalıştır<br/>salt okunur]
    C -- reddedildi --> B
    D -- hata --> B
    D -- sonuç --> E[Türkçe cevap üret]
    C -- cevaplanamaz --> F[Bilgi mesajı]
```

1. **SQL üret:** LLM, veritabanı şeması ve şirketin iş terimlerini anlatan bir sözlükle birlikte soruyu tek bir SQL sorgusuna çeviriyor.
2. **Güvenlik kontrolü:** Sadece `SELECT` sorgularına izin veriliyor; tek seferde tek sorgu çalışıyor.
3. **Çalıştır:** Sorgu, veritabanında çalıştırılıyor. Hata alırsa hata mesajı LLM'e geri veriliyor ve sorgu düzeltiliyor (en fazla 3 deneme).
4. **Cevap üret:** LLM, sorgu sonucunu Türkçe olarak özetliyor.

Sayıları LLM değil, veritabanı hesaplıyor. LLM'in işi soruyu SQL'e, sonucu cümleye çevirmek.
Arayüzde her cevabın altında çalıştırılan SQL ve ham sonuç tablosu görünüyor, böylece kullanıcı cevabı kendisi doğrulayabiliyor.

## Güvenlik

- **Salt okunur bağlantı:** Veritabanı `mode=ro` ile açılıyor. LLM yanlışlıkla `DELETE` ya da `DROP` üretse ve güvenlik kontrolü bir şekilde atlansa bile yazma işlemi SQLite seviyesinde reddediliyor.
- **Sorgu kontrolü:** Sadece `SELECT` / `WITH` ile başlayan, tek ifadeli ve veri değiştiren komut içermeyen sorgular çalıştırılıyor.
- **API anahtarı:** Anahtar sadece `.env` dosyasında duruyor; `.env` `.gitignore`'da olduğu için repoya girmiyor.

## Doğruluk değerlendirmesi

Text-to-SQL için yaygın kullanılan **execution accuracy** yöntemiyle ölçüldü: her test sorusu için doğru SQL elle yazıldı,
agent'ın sorgusunun sonucu bu doğru sorgunun sonucuyla karşılaştırıldı. Kolon adı, ürün adı/kodu ve yuvarlama farkları tolere ediliyor;
sayılar ve satır sayısı tutmalı.

Buna ek olarak **sadakat** kontrolü yapılıyor: cevap metnindeki sayıların SQL sonucunda gerçekten bulunup bulunmadığına bakılıyor
(LLM'in sonucu cümleye çevirirken sayı uydurmadığını kontrol etmek için).

| Ölçüm | Sonuç |
|---|---|
| SQL doğruluğu (execution accuracy) | 16/16 |
| Sadakat | 16/16 |

Test seti; basit sorgulardan, JOIN ve tarih filtresi gerektiren sorulara, yüzde değişim gibi hesaplamalara,
belirsiz terim içeren bir soruya ("ürün alan kişi" → müşteri, satış temsilcisi değil) ve veriyle cevaplanamayan bir soruya kadar 16 sorudan oluşuyor.

**Sınırlamalar:** Test seti küçük ve soruları ben yazdım; gerçek kullanıcı sorularıyla genişletilmesi gerekiyor.
Geliştirme sırasında bulunan hatalar (örneğin "kişi" kelimesinin satış temsilcisi olarak yorumlanması) prompt'a eklenen iş sözlüğüyle düzeltildi ve tekrar etmemesi için test setine eklendi.

```bash
python eval.py
```

## Kurulum

```bash
git clone https://github.com/Busedkc/ask-your-data.git
cd ask-your-data

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # .env içine Gemini API anahtarını yaz
python generate_data.py            # örnek veritabanını (kablo.db) oluşturur

python -m streamlit run app.py     # arayüz
python agent.py                    # terminalden soru-cevap
```

Gemini API anahtarı [Google AI Studio](https://aistudio.google.com) üzerinden ücretsiz alınabiliyor.
Model yoğunluk nedeniyle cevap veremezse agent sıradaki modele otomatik geçiyor; model listesi `.env` içinde `GEMINI_MODEL` ile değiştirilebilir.

## Proje yapısı

```
├── agent.py           # LangGraph agent: SQL üretme, doğrulama, çalıştırma, cevap
├── app.py             # Streamlit arayüzü
├── eval.py            # Doğruluk ve sadakat değerlendirmesi
├── generate_data.py   # Sentetik kablo şirketi veritabanı
├── requirements.txt
└── .env.example
```

## Kullanılan teknolojiler

Python, LangGraph, LangChain, Google Gemini, SQLite, Streamlit, pandas

## Gerçek bir şirkete uyarlamak için

- SQLite yerine şirketin kendi veritabanına (SQL Server, PostgreSQL vb.) ya da ERP/CRM sistemine salt okunur bir kullanıcıyla bağlanmak
- Kullanıcı rolüne göre erişilebilecek tablo ve kolonları sınırlamak
- İş sözlüğünü departmanlarla birlikte genişletmek
- Test setini gerçek kullanıcı sorularıyla büyütmek ve her değişiklikte otomatik çalıştırmak