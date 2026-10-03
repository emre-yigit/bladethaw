# BladeThaw — nasıl çalışır? (takım için Q&A hazırlığı)

## 1. Tek cümlede
Kullanıcı yer, tarih ve saat seçer, "Simulate in Allsolve"e basar. Uygulama o saatin hava koşullarıyla kanadın ısıtılan
ön kenarının **3D ısı transferi modelini Allsolve bulutunda çözdürür** ve sonuca göre "ısıt / ısıtma, rotor dönerken mi
durarak mı, kaç dakika, kaç kWh, kaç €" kararını verir.

## 2. Bir tıklamada sırasıyla ne oluyor?

```
Tarayıcı ──► Bizim sunucu (FastAPI, Python) ──► Allsolve bulutu (SDK ile)
   ▲                 │                                 │
   └── 3D çizim ◄────┴── sonuç dosyalarını indirir ◄───┘
```

| Adım | Nerede | Ne yapılıyor | Fizik sonucu üretiyor mu? |
|---|---|---|---|
| 1 | Open-Meteo | Saatlik sıcaklık, nem, alçak bulut, 80–120 m rüzgâr | Hayır (veri) |
| 2 | Energy-Charts | Ülkenin piyasa bölgesi için saatlik elektrik fiyatı | Hayır (veri) |
| 3 | Bizim kod | Her kanat bölgesinin hava hızı → soğuma katsayısı **h** (formül, bkz. §4) | **Girdi** hesaplıyor |
| 4 | **Allsolve** | Proje, 3D geometri, bölgeler, malzemeler, fizik, sınır koşulları | — |
| 5 | **Allsolve** | Mesh (geometriyi on binlerce küçük elemana bölme) | — |
| 6 | **Allsolve** | **Sonlu elemanlar çözümü**: ısı denklemi, 6 durum × 120 zaman adımı | **Evet, asıl fizik burada** |
| 7 | **Allsolve → bizim kod** | Buz/kanat temas yüzeyindeki her noktanın sıcaklığı, 2 dakikada bir (≈126 dosya) | Allsolve'un sonucu |
| 8 | Bizim kod | Sayım: alanın yüzde kaçı 0 °C üstünde, ne zaman %99.5'e ulaşıyor, kWh, € | Sonuçtan türetiyor |
| 9 | Tarayıcı | Allsolve'un mesh noktalarını Allsolve'un sıcaklıklarıyla boyuyor | Hayır (çizim) |

### Allsolve'da tam olarak ne kuruluyor (`engine/fem3d.py`)
- **Geometri:** ön kenarın 40 cm'lik dilimi; yarım daire (yarıçap 5 cm). Katmanlar dıştan içe:
  buz (10 mm, ayarlanabilir) · kaplama laminatı 1.5 mm · karbon ısıtıcı mat 0.5 mm (burnun ±60°'si) · cam elyaf (GFRP) kabuk 6 mm.
  İki ısıtıcı mat arasında 2 cm boşluk var (gerçek sistemlerde matlar parça parça döşenir).
- **Malzemeler:** her katmanın yoğunluğu, ısı kapasitesi ve ısı iletkenliği (GFRP 0.35, karbon mat 5, buz 2.2 W/mK).
- **Fizik:** `HeatTransfer`. Isıtıcı bir ısı kaynağı (W/m² ÷ kalınlık). Dış buz yüzeyinde havaya konveksiyon
  (h ve hava sıcaklığı). Başlangıçta her yer dış hava sıcaklığında.
- **Tek iş, 6 durum (variable sweep):** h değeri 6 kez değişiyor. 5 durum rotor dönerken kanadın 5 bölgesi
  (kökten uca hız artıyor), 1 durum rotor durmuşken.
- **Çıktı:** `FieldOutput T_iface`, yani buz/kanat arayüzündeki sıcaklık alanı.

Allsolve'da projeyi açınca görülen **siyah yarım boru bu dilimdir.** Sonuçlar Model sekmesinde değil,
*Simulations → "3D de-icing" → Results → T_iface* altında (6 sweep adımı = 6 durum).
SDK sadece Model sekmesine link verebiliyor (SDK notu #24).

## 3. Neden 70 metrelik kanat yerine 40 cm?
- **Isı yerel hareket eder.** Isı birkaç mm'lik katmanlardan içten dışa geçer; yana doğru ancak birkaç cm yayılır.
  Bir noktadaki buzun ne zaman çözüleceğini o noktanın birkaç cm çevresi belirler, 30 m ötesi değil.
  Mühendislikte buna "temsili kesit" denir. Buz çözme deneyleri de rüzgâr tünelinde kısa kanat kesitleriyle yapılır.
- **Kanat boyunca değişen şeyleri bölgelerle yakalıyoruz:** uca doğru dönüş hızı, dolayısıyla soğuma ve buz birikimi artar.
  Isıtılan dış 25 m'yi 5 bölgeye bölüp her bölgeyi kendi hava hızıyla ayrı çözüyoruz.
- **Bütün kanadı mm hassasiyetinde çözmek** milyarlarca eleman ister: saatler ve büyük maliyet, karar aracı için anlamsız.
- **Gerçekten kaybettiğimiz şeyler:**
  - gerçek profil şekli (ön kenar yarıçapı bölgeye göre değişir, alt ve üst yüzey farklıdır)
  - ısıtıcının kanat genişliği boyunca gerçek kaplaması
  - matlar arası boşluk sıklığı: gerçekte metrelerce matta bir boşluk var, bizde 40 cm'de bir
- **İyileştirme yolu:** gerçek profili (ör. NACA 63-xxx) dışarıda STEP dosyası olarak üretip `add_step_file` ile içe almak
  ve her bölge için ön kenar yarıçapını ayrı vermek. SDK'da poligon/spline çizme yok (SDK notu #16).
- **Şirket için konumu:** sertifikasyon aracı değil; **karar ve tasarım tarama aracı.**
  Doğru değerleri sahadaki ölçümlerle kalibre etmek gerekir (§5).

## 4. Soğuma formülü nedir? Hava akışı simülasyonu gerekir mi?
- **Ne yapıyoruz:** ön kenarı aynı çapta bir silindir gibi düşünüp ders kitabındaki **Churchill–Bernstein** formülünü kullanıyoruz.
  `Re = V·D/ν`, `Nu = f(Re, Pr)`, `h = Nu·k/D`.
  - V = kanadın gördüğü hava hızı: dönerken `√(rüzgâr² + (ω·r)²)`, dururken sadece rüzgâr.
  - Sonuç, yüzey boyunca **ortalama** bir h değeri.
- **Gerçekte ne olur:** h burunda (havanın çarptığı çizgide) en yüksektir, yanlara doğru azalır. Akış türbülanslıdır
  (Re ≈ 460.000), buzun pürüzü h'yi artırır.
- **"Doğrusu" ne olurdu:** profil etrafında türbülanslı hava akışı simülasyonu (CFD, RANS modeli) ile yerel h dağılımını
  hesaplamak. Sektörde buz için LEWICE (NASA) ve FENSAP-ICE (Ansys) gibi özel araçlar kullanılıyor.
- **SDK'da var mı?** Kısmen. SDK'da `LaminarFlow` ve `HeatFluid` fizikleri ile akış-ısı bağlantısı (`LaminarFlowThermalFluid`) var,
  yani akış ile ısı birlikte çözülebilir. **Ama yalnızca laminer akış: türbülans modeli yok.** Kanattaki akış türbülanslı,
  dolayısıyla bu durumu doğru temsil edemez. Bunu SDK önerisi olarak sunabiliriz.
- **SDK ile hemen yapılabilecek iyileştirme:** Allsolve ifadeleri koordinat kullanabiliyor (`x`, `y`, `z`, `sqrt`, `cos`, `acos`).
  Bu sayede h'yi açıya bağlı yazabiliriz: burunda en yüksek, yanlara doğru azalan (silindir için bilinen Frössling dağılımı).
  CFD yapmadan gerçekçiliği artırır ve SDK'nın ifade özelliğini gösterir.

## 5. Gerçekle ne kadar tutuyor? Nasıl doğrularız?
İki ayrı soruyu karıştırmamak önemli:

| Soru | Ne ile cevaplanır | Durum |
|---|---|---|
| (a) Sayfadaki sayılar gerçekten Allsolve'un çözümü mü? | Allsolve'dan yeniden indirip karşılaştırmak | ✅ Yapıldı: fark **0.0 °C** |
| (b) Çözücü ısı denklemini doğru çözüyor mu? | Analitik çözümü bilinen bir test | ✅ Alüminyum küp: teori ile **0.9 °C** içinde |
| (c) Hızlı 2D model ile yeni bir Allsolve koşusu tutarlı mı? | Aynı koşullarda yeni koşu | ✅ **%1–3** fark |
| (d) Modelimiz gerçek buz çözmeyi doğru tahmin ediyor mu? | Deney ve saha verisi | ❌ Henüz yok (en zayıf noktamız) |
| (e) € tasarrufu gerçekçi mi? | SCADA üretim verisi | ❌ Henüz yok; varsayıma dayalı |

**(d) için yayınlanmış veriyle kaba karşılaştırma:**
- Bir laboratuvar düzeneği −5 °C'de **1300 W/m² ile 10 dakikada** buzu eritmiş
  ([Springer](https://link.springer.com/chapter/10.1007/978-981-95-7928-0_46)).
  Bizim model 3000 W/m² ile −6 °C'de 2–8 dakika diyor: **aynı mertebe.**
- Rüzgâr tünelinde kırağı buzunda (rime ice) tam buz çözme için 5–15 m/s rüzgârda **9–13 kW/m²** gerekmiş
  ([MDPI Coatings 2024](https://www.mdpi.com/2079-6412/14/1/94)). Bu bizim varsayılanımızdan (3 kW/m²) yüksek.
  Muhtemel sebepler: buzun erimesi (gizli ısı) modelde yok, soğuma ortalama bir formülden geliyor.
  Yani modelimiz **iyimser olabilir.** Bunu açıkça söylemek güven kazandırır.

**(d) ve (e) için gerçek doğrulama planı:**
1. Yayınlanmış bir deneyin koşullarını (güç, hava hızı, buz kalınlığı, sıcaklık) modele girip ölçülen çözülme süresiyle karşılaştırmak.
2. Bir operatörden ya da Wicetec/VTT'den (WIPS sistemi) ısıtıcı kayıtları + SCADA verisi almak: tahmin edilen ve ölçülen
   ısıtma süresi, enerji, ısıtma sonrası üretim artışı.
3. Buzlanma kaybını IEA Wind Task 19'un SCADA'dan kayıp hesaplama yöntemiyle ölçüp bizim kayıp varsayımımızla kıyaslamak.

**Ekonomi varsayımlarının kaynağı:**
- "Buzluyken üretim kaybı %40" bir girdi.
- Literatür: Finlandiya'da yıllık buzlanma kaybı buz sınıfına göre %0.5–25, aşırı sahalarda kış aylarında %50'yi aşıyor
  ([Aalto](https://aaltodoc.aalto.fi/server/api/core/bitstreams/b6461ab8-10cb-4a2e-8437-d0c020f456ed/content),
  [VTT](https://publications.vtt.fi/pdf/technology/2013/T139.pdf)).
- VTT/Wicetec, WIPS'in buzlanma kayıplarının %90'ını geri kazandırdığını söylüyor
  ([EARTO/VTT](https://www.earto.eu/rto-innovation/vtt-ice-prevention-that-allows-maximum-energy-production/)).

## 6. "Verify against Allsolve" butonu ne yapacak?
- Allsolve sonuçları bulutta saklar. Uygulama onları bir kez indirip kaydeder; sayfa bu kayıttan çizer.
- Buton, jüri önünde **SDK ile Allsolve'a tekrar bağlanır**, rastgele bir durum ve zaman seçer, o sıcaklık dosyasını
  **şimdi** yeniden indirir ve ekrandaki değerlerle nokta nokta karşılaştırır.
- Doğruladığı şey: §5'teki **(a)**, yani "bu renkler Allsolve'un hesabı; biz uydurmadık, değiştirmedik".
- Doğrulamadığı şey: modelin gerçek hayatla uyumu (§5 (d)). İkisini karıştırmayın.

## 7. Q&A — olası sorular, kısa cevaplar
- **Gerçek fizik mi?** Evet. Sonlu elemanlar çözümünü Allsolve yapıyor; sayfa yalnızca çiziyor. Doğrulama: 0.0 °C, 0.9 °C, %1–3.
- **Türbin simüle ediliyor mu?** Hayır, şematik bir çizim. Bölge renkleri o bölgelerin Allsolve sonucundan geliyor.
- **Neden 40 cm?** Isı yerel yayılır; bölgeleri ayrı çözüyoruz; bütün kanat gereksiz pahalı (§3).
- **Soğuma nereden?** Silindir formülü, ortalama h. Doğrusu türbülanslı CFD; SDK'da yalnız laminer akış var (§4).
- **Buz erimesi modelde mi?** Hayır. Arayüz 0 °C'yi geçince buz bırakır kabul ediliyor; bu yüzden süreler iyimser olabilir.
- **Rotoru durdurmak neden işe yarıyor?** Uç bölgede hava hızı 50–70 m/s yerine 7–9 m/s olur; soğuma birkaç kat azalır.
- **Matlar arası şerit neden önemli?** Altında ısıtıcı yok. Dönerken donmuş kalırsa buz tabakasını kanada tutturur.
  Bunu 3D model gösterdi; 2D modelle görülemezdi.
- **Buz kalınlığı nereden?** Kullanıcı girdisi. Gerçekte türbinin buz sensöründen gelir.
  Buzlanma saatleri hava verisinden tahmin ediliyor: sıcaklık ≤ 0.5 °C ve nem ≥ %95 veya alçak bulut ≥ %90.
- **€ tasarrufu nasıl hesaplanıyor?** Bir sonraki buzlanmaya kadar her saat: temiz kanatla üretim × kayıp oranı × o saatin fiyatı.
  Bundan ısıtma enerjisi ve (rotor durursa) durma süresince kaybedilen üretim çıkarılıyor.
- **Neden SDK, neden Allsolve arayüzü değil?** Uzman olmayan bir operatör her saat için tek tıkla 6 durumu çözdürüyor.
  Arayüzde bunu elle kurmak bir uzmanın saatlerini alır. SDK bu tür sektöre özel uygulamaların yapılabilmesini sağlıyor.
- **Ne kadar sürüyor, ne kadar tutuyor?** Yaklaşık 2 dakika, tek bulut işi. Aynı girdiler kayıtlı olduğu için tekrar maliyetsiz.
- **Kim kullanır?** Rüzgâr çiftliği operatörleri (ne zaman, nasıl ısıtılsın) ve ısıtıcı üreticileri (mat boşluğu, güç, kaplama tasarımı).
- **SDK'da en çok ne zorladı?** Bkz. `SDK_NOTES.md` (24 madde). En güçlü 5'i:
  1. dokümandaki yanlış çıktı ifadesi örneği
  2. hataların ancak mesh'ten sonra çıkması
  3. işin ilerlemesinin yüzde olarak verilmemesi
  4. sonuçlara doğrudan link olmaması
  5. alan dosyalarının tek tek indirilmesi

## 8. Bilinen sınırlamalar (sorulmadan söylemek güven verir)
- Yarım daire ön kenar, gerçek profil değil
- Ortalama h (formül); CFD yok
- Buzun erimesi ve kopma mekaniği modelde yok
- Malzeme değerleri tipik literatür değerleri, üretici verisi değil
- Genel bir 4.2 MW türbin güç eğrisi
- Saha verisiyle doğrulama henüz yapılmadı
