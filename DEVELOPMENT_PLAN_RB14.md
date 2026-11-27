# runboard RB-14 — Projeyi okuyan kurulum: geliştirme planı

Tarih: 2026-11-25. Kaynak: LWIR Realtime çalışmasının kurulumu (2026-11-23 … 25). Bu plan, o kurulumda elle yapılan,
yanlış anlaşılan ya da runboard'un bilmediği her adımı, runboard'un kendisinin yapacağı hâle getirmeyi hedefler.

**Hedef cümlesi:** LWIR Realtime gibi bir klasör açıldığında runboard; paketleri, bölümleri, aynı karelerin farklı
hazırlanmış hâllerini, mevcut planları ve eksikleri kendisi görsün; sihirbazı doğru varsayılanlarla doldursun; kilitten
önce neyin hazır olup neyin olmadığını tek listede göstersin. Kullanıcı hiçbir YAML dosyasını elle yazmasın.

**Başarı ölçütü:** LWIR Realtime kurulumunu sıfırdan tekrar yapınca:
- sihirbaz 4 paketi bulur (`data/work` gibi artıkları almaz),
- "aynı kareler, farklı hazırlama" tasarımını önerir,
- kümeleri `{dir}/images/val` ve `{dir}/images/test` olarak, `test`'i mühürlü doldurur,
- yeniden örnekleme planlarını yazar ve `.gitignore`'u tamamlar,
- kilitten önceki hazırlık listesi her maddeyi yeşil gösterir.

Bunların hiçbiri için elle dosya düzenlemek gerekmez.

---

## 1. Kurulumda ne yaşandı, kökü ne, çözüm ne

| # | Yaşanan | Kök neden | Çözüm (iş paketi) |
| :- | :--- | :--- | :--- |
| 1 | `runboard.yaml`, `plan.yaml`, `runs.yaml` elle yazıldı; sihirbaz hiç kullanılmadı | Mevcut bir proje klasörü için sihirbazın ne yapacağı belli değildi | P5, P10 |
| 2 | Sihirbaz `data/work/data.yaml`'ı paket sandı | Tarayıcı, görüntüsü olmayan ya da geçici klasördeki `data.yaml`'ları ayırt etmiyor | P1 |
| 3 | Kümeler `clahe=data/packages/clahe/val.txt` gibi var olmayan dosyalarla dolduruldu | Varsayılan küme metni taramadan değil, sabit kalıptan üretiliyor | P1, P2 |
| 4 | Her modeli kendi paketinde ölçmek mümkün değildi (`{dir}` sonradan eklendi) | Araştırma tasarımları "aynı kareler, farklı hazırlama"yı bilmiyor | P3 (✓ `{dir}` 2026-11-25'te eklendi) |
| 5 | Kaggle'da her koşu ilk paketle eğitilecekti | Eğitim şablonu ilk `data.yaml`'ı alıyordu | ✓ 2026-11-25'te düzeltildi |
| 6 | Mühürlü küme kutusundaki örnek metin yazılmış değer sanıldı | Örnek metin, gerçek değerden ayırt edilemiyordu | ✓ 2026-11-25 (P2 bunu varsayılanla tamamen ortadan kaldırır) |
| 7 | Kilitten önce klasörün temiz olup olmadığı, testin hazır olup olmadığı, duman testinin geçip geçmediği elle kontrol edildi | Hazırlık durumu hiçbir yerde toplu görünmüyor | P4 |
| 8 | Duman testi paketlere `labels/*.cache` bıraktı; bunlar Kaggle zip'ine girecekti | Zip yasak listesi yalnızca kullanıcı kurallarını uyguluyor | P8 |
| 9 | Duman testi proje köküne `yolov8s.pt`, `weights/`, `.runboard-tmp/` bıraktı; `.gitignore` elle tamamlandı | Eğitim betiği proje kökünde çalışıyor; sihirbaz `.gitignore` yazmıyor | P5, P8 |
| 10 | İş günlüğü yüzlerce ilerleme çubuğu satırıyla doldu | Günlük okuyucu `\r` ile üzerine yazılan satırları ayrı satır sayıyor, ANSI kodlarını bırakıyor | P7 |
| 11 | Eğitim betiği (`runboard_train.py`) kilidin parmak izlerinde yok | Kilit yalnızca şablon olarak izlenen betikleri kaydediyor | P6 |
| 12 | `runboard.yaml` silinince panel kırmızı bir hata gösterdi | Okunamayan proje için yönlendirme yok | P10 |
| 13 | Eski 4 Kaggle veri seti, tek veri setine geçince sahipsiz kaldı | Panel, Kaggle'daki proje veri setlerini paketlerle karşılaştırmıyor | P9 |
| 14 | Hazır (eğitimsiz) model koşuları sihirbazda yoktu, plandan çıkarıldı | "Eğitim yok, yalnızca değerlendirme" tasarımı ve sınıf eşleme yok | P11 (sonra) |

---

## 2. İş paketleri

Her paket: ne yapılır, kabul ölçütü, test. Dosya adları runboard deposuna göre.

### P1 · Proje tarayıcı 2.0 (`runboard/wizard.py` → `scan`)

Bugün tarayıcı `.py` dosyalarını ve `names` içeren YAML'ları listeliyor. Yeni tarayıcı her YOLO paketi için şunları
çıkarır:

- **Geçerlilik.** `train`/`val` yolları gerçekten var mı, kaç görüntü ve etiket var? Görüntüsü olmayan, `work`, `tmp`,
  `runs`, `.runboard-tmp` gibi geçici klasörlerdeki `data.yaml`'lar `ignored` listesine gider ve nedeni yazılır.
- **Bölümler.** `images/train`, `images/val`, `images/test` (ya da `data.yaml`'daki `test:`) için görüntü ve etiket
  sayıları, görüntü uzantıları.
- **Ortak kareler.** İki ya da daha fazla paketin aynı bölümlerinde uzantısız aynı dosya adları varsa (ör. `.png` ve
  `.jpg` aynı kare), paketler bir **varyant grubu** sayılır ve grubun ortak bölümleri listelenir.
- **Mevcut değerlendirme planları.** `eval/resample-*.json` dosyaları: küme adı, kare sayısı, tur sayısı, tohum ve
  hangi paketin kareleriyle eşleştiği.
- **Git durumu.** Depo mu, temiz mi; `.gitignore`'da eksik olanlar (`runs/`, `.runboard-tmp/`, `*.pt`,
  `__pycache__/`).

Tarama hızlı kalmalı: görüntüler yalnızca sayılır ve adları okunur, dosya açılmaz. Sınırlar korunur (en fazla birkaç
saniye).

**Kabul:** LWIR Realtime klasöründe 4 geçerli paket, 1 yok sayılan paket (`data/work`, "görüntü yok"), 1 varyant
grubu (4 paket; train, val ve test ortak), 2 mevcut plan (val 1.144, test 2.151; dört paketle eşleşiyor).
**Test:** `tests/test_scan.py`: geçici klasörde sahte paketler, artık bir `data.yaml`, png ve jpg varyantları, bir
resample planı.

### P2 · Sihirbaz varsayılanları taramadan (`static/js/08-wizard.js`, `newResearch`)

- Paket listesi yalnızca **geçerli** paketlerden oluşur. Yok sayılanlar, nedenleriyle birlikte katlanmış bir satırda
  gösterilir.
- Varyant grubu varsa ilk tasarım **"Hazırlama karşılaştırması"** (P3) olur, paketleri grubun sırasıyla gelir.
- Protokol kümeleri gerçek bölümlerden dolar:
  - varyant grubunda `val={dir}/images/val, test={dir}/images/test`,
  - tek pakette `val=<paket>/images/val`.
  - `test` bölümü varsa **mühürlü küme varsayılan olarak `test`** olur.
- **Tur sayısı:** mevcut bir plan varsa onun tur sayısı alınır, yoksa 1.000.
- Her alanın altında küçük bir "nereden geldi" notu durur, ör. "taramadan: 4 paketin ortak test bölümü".

**Kabul:** LWIR Realtime'da sihirbazın Protokol ekranı hiçbir elle düzeltme gerektirmez.
**Test:** sihirbazın ön izleme API'si (`/api/wizard/preview`), tarama sonucundan üretilen `spec` ile doğru
`plan.yaml`'ı üretir (Python tarafında `wizard.defaults_from_scan(scan)` fonksiyonu; JS onu kullanır).

### P3 · Yeni tasarım: "Hazırlama karşılaştırması" (`runboard/research.py`, `type: variants`)

Aynı karelerin farklı hazırlanmış hâlleri: girdi yöntemi, ön işleme, sıkıştırma, renk uzayı…

- Her paket için bir koşu (tohumlarla tekrarlanır), `transfer` gibi. Fark değerlendirmede: her koşu yalnızca **kendi
  paketinin** kümelerinde ölçülür (`{dir}`).
- Bir **taban paket** seçilir (ör. `flirjpeg`). Önerilen hipotezler her diğer paket için "X tabanı geçer" biçiminde
  gelir, ör. `R3.test > R4.test and R3s1.test > R4s1.test`.
- Tasarım kartı ne yaptığını söyler: "Her model aynı karelerin kendi yöntemiyle hazırlanmış hâlinde ölçülür; koşular
  eşli karşılaştırılır."
- Protokol `{dir}` kullanmıyorsa ve tasarım `variants` ise sihirbaz uyarır.

**Kabul:** LWIR Realtime'ın bugünkü planı bu tasarımla birebir üretilir.
**Test:** `tests/test_research.py`'ye `variants` vakası: koşular, gruplar, öneriler, uyarı.

### P4 · Kilitten önce hazırlık listesi (`runboard/readiness.py`, yeni; Genel bakış ve Hipotezler sayfası)

Sunucu her ön kayıtlı proje için bir hazırlık listesi hesaplar. Her madde: durum (tamam, eksik, uyarı), kısa açıklama
ve varsa onu çözen düğme.

| Madde | Nasıl anlaşılır | Düğme |
| :--- | :--- | :--- |
| Klasör git'e işlenmiş | `git status --porcelain` boş | (komut gösterilir) |
| Her koşunun her kümesi var | `{dir}` her koşu için açılır, klasör var ve boş değil | — |
| Koşular aynı karelerle ölçülecek | Bir kümenin uzantısız adları her koşuda aynı | — |
| Yeniden örnekleme planları hazır | `eval/resample-<küme>.json` var ve kareleri eşleşiyor | "Planları yaz" |
| Veri kontrolü geçti | `reports/check.json` var ve sorunsuz | "Veri setini kontrol et" |
| Duman testi geçti | Son `smoke` işi en az bir koşuda 0 ile bitti (durum kaydı) | "Duman testi" |
| Veri Kaggle'da | Kaggle arka ucu varsa paket yüklenmiş ve gizli | "Veri sayfası" |
| Plan kilitli | `plan.lock.json` var | "Planı kilitle" |

- Genel bakıştaki adım çubuğunun "Kilit" adımı bu listeyi açar. Hipotezler sayfasında **Planı kilitle** düğmesinin
  hemen üstünde durur.
- Eksik varken kilitlemek yine mümkün, ama onay penceresi eksikleri sayar.

**Kabul:** LWIR Realtime'da (bugünkü hâliyle) hepsi yeşil. Test klasörünü silince "her koşunun her kümesi var" kırmızı
olur ve eksik klasörü adıyla gösterir.
**Test:** `tests/test_readiness.py`: her madde için bir olumlu, bir olumsuz durum.

### P5 · Sihirbaz oluştururken daha fazlasını yazar (`runboard/wizard.py` → `create`)

- **Yeniden örnekleme planları:** kümeler çözülebiliyorsa (ilk koşunun `{dir}`'i ile) `eval/resample-<küme>.json`
  dosyaları hemen yazılır. Böylece kilit onları ilk günden kapsar. Mevcut ve uyumlu bir plan varsa dokunulmaz.
- **`.gitignore`:** klasör bir git deposuysa eksik satırlar (`runs/`, `.runboard-tmp/`, `*.pt`, `__pycache__/`)
  "# runboard" başlığı altında eklenir. Var olanlar tekrarlanmaz.
- **Mevcut proje:** klasörde `runboard.yaml` varsa sihirbaz iki seçenek sunar: "Sadece ekle" (bugünkü) ya da
  "Sihirbazla yeniden kur". İkincisinde eski `runboard.yaml`, `plan.yaml` ve koşu dosyası
  `.runboard-backup/<zaman>/` altına taşınır. Kilitli bir planda bu seçenek kapalıdır ve nedeni yazılır.

**Kabul:** LWIR Realtime'ı yeniden kurunca planlar ve `.gitignore` hazır gelir, yedek klasörü oluşur.
**Test:** `tests/test_wizard_create.py`.

### P6 · Kilit, gönderilen bütün kodu kapsar (`runboard/prereg.py`)

- `code_hashes` şu dosyaları da içerir: şablonlar, her arka ucun `files` listesindeki dosyalar (ör.
  `runboard_train.py`, `rb.py`), yerel komuttaki `.py` dosyası.
- Kilit kaydına `env` eklenir: `setup` satırlarından okunan paket sürümleri (ör. `ultralytics==8.4.191`).
- Kilitten sonra bunlardan biri değişirse, bugünkü şablon değişikliği gibi sapma olarak görünür.

**Kabul:** `runboard_train.py`'de bir satır değişince Hipotezler sayfası değişikliği gösterir.
**Test:** `tests/test_prereg.py`'ye bir vaka.

### P7 · İş günlüğü ilerleme çubuklarını doğru gösterir (`runboard/runtime.py` → `Job._read`, `view`)

- Satırlar yalnızca `\n`'de bölünür. Bir satırın içinde `\r` varsa, terminal gibi son `\r`'den sonrası alınır.
- ANSI kaçış kodları (`\x1b[K`, renkler) silinir.
- İş sürerken, henüz bitmemiş son satır (ör. ilerleme çubuğu) "canlı satır" olarak gösterilir ve sürekli güncellenir.

**Kabul:** LWIR Realtime'ın duman testi günlüğü (452 `\r`, 380 `\x1b[K`) yaklaşık 70 satıra iner; her epoch ve her
doğrulama için tek bir son satır kalır.
**Test:** `tests/test_jobs.py`: `\r\x1b[K` içeren bir günlükten beklenen satırlar.

### P8 · Paketleme ve duman testi hijyeni

- Zip her zaman `*.cache`, `__pycache__/`, `.DS_Store` ve `Thumbs.db` dosyalarını dışarıda bırakır; bunlar günlükte
  sayılır (`runboard/backends/kaggle.py` → `zip_folder`).
- Duman testi `.runboard-tmp/smoke/` içinde çalışır. İndirilen ağırlıklar ve geçici `data.yaml` oraya gider, proje
  köküne bir şey bırakmaz (`templates/runboard_train.py`).

**Kabul:** duman testinden sonra `git status` yalnızca `.runboard-tmp/` gösterir (o da `.gitignore`'da), Kaggle zip'inde
`.cache` yoktur.
**Test:** `tests/test_per_run_sets.py`'ye zip vakası.

### P9 · Kaggle veri setleri envanteri (Veri sayfası)

Veri sayfası, projenin önekiyle başlayan (ör. `lwir-realtime-`, eski `lwir-rt-pkg-`) Kaggle veri setlerini listeler.
Hiçbir paketin kullanmadığı veri setleri "kullanılmıyor" diye işaretlenir ve Kaggle sayfasına bağlantı verilir.
**Silme yok**: runboard yalnızca gösterir, silmeyi kullanıcı Kaggle'da yapar.

**Kabul:** LWIR Realtime'da 4 eski veri seti "kullanılmıyor" görünür. Öneki ayar dosyasında `data.legacy_prefixes`
ile genişletilebilir.
**Test:** Kaggle API'si sahte nesneyle; listeleme ve işaretleme.

### P10 · Okunamayan proje kartı (Projeler sayfası)

Klasörde `runboard.yaml` yoksa ya da okunamıyorsa, kırmızı hata satırı yerine bir kart çıkar: ne oldu (ör. "runboard.yaml
yok"), ve iki düğme: **Sihirbazla kur** (sihirbazı bu klasörle açar) ve **Listeden kaldır**.

**Kabul:** LWIR Realtime'da `runboard.yaml` silindiğinde iki düğmeli kart görünür, sihirbaz klasörü önceden seçili açar.
**Test:** sunucu `errors` girdisine `kind: "missing_manifest"` ekler; tarayıcı testi kartı arar.

### P11 · Sonra: hazır modelle değerlendirme tasarımı

Eğitim yapmayan, hazır ağırlıkları (ör. COCO `yolov8s.pt`) sınıf eşlemesiyle (`person→0; car, bus, truck→1`) ölçen
koşular. `evaluate.py`'ye `--class-map`, araştırma sihirbazına `baseline` tasarımı. Bu sürümde yapılmaz; tasarımı
P3'ten sonra konuşulur.

---

## 3. Sıra ve kilometre taşları

| Taş | Paketler | Neden bu sırada |
| :--- | :--- | :--- |
| **M1 · küçük ve güvenli** | P7, P8, P6, P10 | Kullanıcıya hemen yarar; mevcut davranışı bozmadan eklenir |
| **M2 · projeyi okuma** | P1, P2, P3, P5 | Tarayıcı diğerlerinin temeli; varsayılanlar ve yeni tasarım onun üstüne kurulur |
| **M3 · hazırlık listesi** | P4 | P1 ve P5'in ürettiği bilgiyi kullanır |
| **M4 · envanter** | P9 | Kaggle API'sine bağlı; en son |
| sonra | P11 | Tasarımı ayrıca konuşulacak |

Her taştan sonra: bütün testler (`pytest`), CHANGELOG'un "Unreleased" bölümü, ROADMAP'te RB-14 satırı ve panelde elle
deneme.

## 4. Nasıl kodlanacak

- Kodlama EVREN API üzerinden **deepseek-v4.1-flash** modeline yaptırılır. Her iş paketi ayrı bir istek olur.
- İsteğin içeriği: paketin İngilizce görev tanımı (bu plandan), ilgili dosyaların tam metni ve yanıt biçimi
  (dosya başına SEARCH/REPLACE blokları).
- Yanıt ve modelin düşünme metni geldikçe `.md` ve `.reasoning.txt` dosyalarına yazılır, canlı izlenebilir.
- Bloklar yerel bir betikle uygulanır. Uymayan blok uygulanmaz ve modele geri gönderilir.
- Claude her değişikliği okur ve testleri çalıştırır. Hata varsa test çıktısıyla birlikte modele düzeltme isteği gider;
  iki turda düzelmeyen bir şeyi Claude kendisi düzeltir ve bunu not eder.
- Gönderilen dosyalar yalnızca runboard'un kaynak kodu ve testleridir (depo zaten herkese açık). Kişisel veri, anahtar
  ve proje verisi gönderilmez; gönderimden önce tarama yapılır.

## 5. Yapılmayacaklar

- runboard'un içine bir LLM API'si koymak (yapay zekâ yardımı ayrı bir MCP sunucusu olarak düşünülüyor).
- Kaggle'da veri seti silmek ya da kullanıcı adına koşu başlatmak.
- Kullanıcının kendi dosyalarını, onayı olmadan değiştirmek. Tek istisna `.gitignore`'a eklenen satırlar; bunlar da
  ön izlemede listelenir.

## 6. Açık sorular

- "Hazırlama karşılaştırması" adı panelde anlaşılır mı? Alternatif: "Aynı veri, farklı hazırlama".
- Hazırlık listesindeki eksikler kilidi engellesin mi? Bu planda engellemiyor, onay penceresinde sayıyor.
