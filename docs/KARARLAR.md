# FixCrew: Proje Kararları

Tarih: 2026-12-25 · Durum: K-01 ile K-110 arası Esma tarafından onaylandı

FixCrew, GitHub issue'sundaki hatayı kanıtlayan, düzelten, test eden ve PR açan çok ajanlı bir yazılım ekibidir. Kod bu kararlara uyar. Değişiklik gerekirse önce bu belge güncellenir.

## Onaylanan kararlar

| No | Konu | Karar |
|---|---|---|
| K-01 | Biçim | Önce GitHub Action. Ajanların beyni ayrı bir Python paketi; sonra GitHub App'e taşınabilir. |
| K-02 | Kullanıcılar | İsteyen herkes, kendi reposunda kendi API anahtarıyla. |
| K-03 | Private repo | Desteklenir, varsayılan kapalı. Kullanıcı gizlilik uyarısını görüp bilerek açar; ücretli API anahtarı önerilir. |
| K-04 | Düzeltmeyi başlatma | Yalnızca issue'ya `ai-fix` etiketi konunca. |
| K-05 | Düzeltme yetkisi | Yalnızca repoya yazma yetkisi olanlar. Soru sorma yetkisi için: K-24. |
| K-06 | İnsan onayı | PR'da. Plan onayı ayarla açılabilir. |
| K-07 | PR yorumuyla düzeltme | v2'de. Ayrıntılar: K-72 ile K-86. |
| K-08 | Ekip | Dedektif, Planlayıcı, Kodcu, Testçi, Eleştirmen. |
| K-09 | Yönetim | LangGraph ile sabit akış ve kurallı geri dönüşler. |
| K-10 | Deneme sayısı | Varsayılan 3; kullanıcı sınırsıza kadar artırabilir. |
| K-11 | Harcama | Token ve süre limiti dolunca her durumda durur. Limitler ayarlanabilir. |
| K-12 | Çözülemezse | Bulgular issue'ya yazılır. |
| K-13 | Modeller | NVIDIA anahtarı zorunlu, Gemini önerilen ek (araştırma sonrası değişti, önce tersiydi). Bütün modellere istek atılır, yerele model indirilmez. Görev dağılımı: K-45. |
| K-14 | Kod çalıştırma | İnternetsiz ve anahtarları görmeyen Docker kutusunda. |
| K-15 | Yasak dosyalar | `.github/`, gizli dosyalar ve kullanıcının listesi. |
| K-16 | Birleştirme | FixCrew kendi PR'ını asla birleştirmez. |
| K-17 | Mevcut testler | v1'de değiştirilemez, yalnızca yeni test eklenir. v2'de izinle; izin her oturumda yeniden istenir. |
| K-18 | Diller | v1 Python (pytest), v1.1 JavaScript ve TypeScript (Jest/Vitest). |
| K-19 | İş türü | Hata düzeltme, hatanın nedenini açıklama, fikir verme, kod kanıtlı soru-cevap (RAG). |
| K-20 | Sohbet | v1'de issue'da `/ask`, v2'de web paneli. |
| K-21 | Boyut ve günlük limit | PR başına 5 dosya ve 200 satır, repo başına günde 10 düzeltme (sorular için: K-28). Hepsi ayarlanabilir. |
| K-22 | Görünüm ve dil | Tek canlı durum yorumu; web paneli v2'de. Bot issue'nun dilinde yazar. README İngilizce. |
| K-23 | Ölçüm, lisans, isim | 20 hatalık kendi setimiz, SWE-bench ve tek ajanla karşılaştırma. MIT. FixCrew. |

**Amaç:** Öncelikle CV projesi; geliştirilirse gerçek kullanım.

## FixPilot'tan alınan kararlar (onaylandı)

Önceki FixPilot projesi FixCrew ile birleştirildi. FixCrew'un issue çözme akışı v1, FixPilot'un PR incelemesi v2'dir.

| No | Konu | Karar |
|---|---|---|
| K-31 | Anlatım | Hata öğrenci diliyle anlatılır: neden hata, ne zaman ortaya çıkar, düzeltmenin gerekçesi, artıları ve eksileri. |
| K-32 | Statik analiz | v1'de ruff ve bandit bulguları ajanlara ipucu olarak verilir. |
| K-33 | Komut satırı | v1'de bilgisayarda denemek için `fixcrew` komutu bulunur. |
| K-34 | Geliştirme | Sahte modelle testler; her biri çalıştırılıp test edilen küçük adımlar. |
| K-35 | Repo | Herkese açık. |
| K-36 | Ortam | pip + venv, Python 3.12. |
| K-37 | RAG | Kesinlikle v1'de. |
| K-38 | PR inceleme | v2'de ikinci mod. |
| K-39 | Web paneli | v2'de localhost'ta: geçmiş sayfası, geri alma ve butonlar. |
| K-40 | Panel onayı | Panelden kod değiştirirken iki aşamalı onay istenir; bu kural kapatılamaz. |

## SRS yazılırken netleşen kararlar (onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-24 | `/ask` yetkisi | Repoya okuma veya yazma erişimi olan herkes sorabilir. Repo sahibi bunu FixCrew ayarından (`ask_permission`) yalnızca yazma yetkililerle sınırlayabilir. | Projeyi anlamak isteyen herkes sorabilsin (Esma'nın kararı). |
| K-25 | Limitlerin başlangıç değeri | Çalışma başına 500.000 token ve 30 dakika | Tahmini başlangıç; 20 hatalık setin sonucuna göre ayarlanır. |
| K-26 | Hata kanıtlanamazsa | Varsayılan: koda dokunulmaz, bulgular issue'ya yazılır. Ayarla (`unproven_fix: draft_pr`) bir katkıcı gibi, "kanıtlanmadı" uyarılı taslak PR açabilir. İnsan onaylayıp birleştirmeden hiçbir şey koda girmez. | Kanıtsız düzeltme güvenilmez; son karar insanda (Esma'nın kararı). |
| K-27 | Plan onayı yöntemi | Plan yazılınca çalışma biter; yazma yetkili biri `ai-fix-approved` etiketi koyunca sürer | Action'ı saatlerce açık bekletmemek için. |
| K-28 | Günlük sayım | Günde 10 düzeltme ve ayrıca 30 soru; kişi başına günde en fazla 5 soru; hepsi ayarlanabilir; gün UTC'ye göre | Soru sormak düzeltme hakkını bitirmesin. |
| K-29 | Boyut sayımı | Yeni testler de 5 dosya ve 200 satıra dahil | PR'ın tamamı kolay okunur kalsın. |
| K-30 | SWE-bench kapsamı | Tamamı değil, önceden sabitlenmiş 20 görevlik alt küme | Maliyet ve süre. |

## Ajan mimarisi (onaylandı)

| No | Konu | Karar |
|---|---|---|
| K-41 | Haberleşme | Ajanlar doğrudan sohbet etmez; ortak LangGraph durumuna yapılandırılmış formlar yazar. Sırayı kod belirler. Canlı yorum bunu ekip konuşması gibi gösterebilir. |
| K-42 | Özgürlük | Dedektif ve Kodcu repoda arama yapıp dosya okuyabilir. Planlayıcı ve Eleştirmen tek seferde cevap verir. Testçi yapay zekâ değildir, testleri çalıştıran koddur. |
| K-43 | Yeniden planlama | 2 başarısız denemeden sonra iş bir kez Planlayıcı'ya döner; sonraki deneme yeni planla yapılır. |
| K-44 | Kodcu'nun hafızası | Son yama ve son hata tam, daha eskiler tek satırlık özet olarak verilir. |

## Modeller, RAG ve genel mimari (onaylandı)

| No | Konu | Karar |
|---|---|---|
| K-45 | Görev başına model (K-60 ile değişti) | Dedektif ve Kodcu: Kimi K3.1 Pro (NVIDIA). Planlayıcı ve Eleştirmen: Gemini 4 Hydrogen. Sohbet: GLM-5.3-Flash (NVIDIA). Kod arama: Nemotron 3.5 Embed 8B (NVIDIA). Yedek: MiniMax M3.1 Flash (NVIDIA). Hepsi ayarlanabilir; seçimler kendi ölçümümüzle sınanır. |
| K-46 | Gemini anahtarı yoksa | Bütün görevler Nemotron 3.5 Super VL kullanır, yedeği GLM-5.3-Flash'tır (K-60). |
| K-47 | Bilgi kaynakları | Tek arama motoru, iki kaynak: kod ve proje bilgisi (README, belgeler, issue'lar, PR'lar). İndeks yerel SQLite dosyasında; kelime ve anlam araması birlikte. Ajanlar da aynı motoru kullanır. |
| K-48 | Sohbetin cevaplayacağı sorular | Genel bilgi ("en çok hangi dil kullanılmış?"), belirli kod ("şu class'taki şu fonksiyon nasıl çalışıyor?") ve özellik özeti ("kullanıcı panelinde neler var?"). Cevap hem koddan hem README gibi belgelerden üretilir ve her zaman kanıt gösterir. |
| K-49 | Katmanlar | Girişler, çekirdek ve bağlantılar ayrıdır. Çekirdek Gemini'yi, NVIDIA'yı veya GitHub'ı doğrudan tanımaz. |
| K-50 | Eleştirmenin gördükleri | Issue, teşhis, yama ve test sonucu. Kodcu'nun açıklamasını görmez; o açıklama PR'da insana gösterilir. |
| K-51 | Servis hataları | En fazla 4 yeniden deneme, sonra yedek model. O da olmazsa bulgular issue'ya yazılır. Yedek kullanıldıysa PR'da belirtilir. |
| K-52 | Sohbetin derinliği | Sohbet projeyi kodu anlayan bir insan gibi bilir: mimari, çalışma prensipleri, backend, frontend, veritabanı (ör. ACID), roller (ör. superadmin var mı?), butonlar. Kodun akışını adım adım izleyerek anlatabilir. Hızdan çok doğruluk önemlidir. |
| K-53 | Uzmana devretme | Arama tek başına yetmezse soru, kodu anlayan bir uzman ajana iletilir. Uzman repoyu araştırıp cevabı üretir, sohbet kanıtlarıyla kullanıcıya sunar. |
| K-54 | Uzman ajan | Soru başına en fazla 15 adım ve 5 dakika. Dolunca bulduklarını ve eksik kalanı söyler. Modeller: K-60. |
| K-55 | Proje haritası | Bir kez çıkarılıp saklanır; kod değişince yalnızca ilgili kısmı yenilenir. |
| K-56 | Sohbet dilleri | v1'den itibaren Python, JavaScript, TypeScript, HTML ve CSS. Hata düzeltme v1'de yalnızca Python'dur (K-18). |
| K-57 | Sohbet güvenliği | Modele anahtar verilmez; sohbet yalnızca okur, kod çalıştırmaz. |
| K-58 | Sohbet hafızası | Aynı issue'daki önceki sorular hatırlanır, başka issue'lara karışmaz. Soru sayısı sınırı yoktur; ayrılan bağlam alanı dolunca en eski konuşmalar düşer. |
| K-59 | Canlı yorum görünümü | Deneme sayısı ve her ajan için durum simgeli satır: tamamlandı, çalışıyor, bekliyor. |

## Kodlarken alınan kararlar (K-61 ile K-71 arası 2026-12-25'te, K-60 2026-12-26'da onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-60 | Model sırası (2026-12-26'da kesinleşti) | Dedektif, Kodcu ve uzman: Gemini 3.5 Flash, Nemotron 3.5 Super VL, Gemini 4 Hydrogen, GLM-5.3-Flash. Planlayıcı ve Eleştirmen: Gemini 4 Hydrogen önde, gerisi aynı sıra. Basit sorular: Gemini 3.5 Flash-Lite önde. Kimi, MiniMax ve Inkling varsayılan listeden çıktı, `models` ayarıyla seçilebilir. GLM yavaş olduğu için son çaredir ve ona daha uzun süre tanınır. | 25 Aralık'ta 14 denemede Kimi ve MiniMax hiç, GLM 11 kez (3-5 dakikada), Nemotron 14 kez (6-16 saniyede) cevap verdi. |
| K-61 | Gemini kotası | Gemini 4 Hydrogen, tek istekle iş gören Planlayıcı ve Eleştirmen'e ayrılır; çok istek yapan ajanlarda en son yedektir. | Ücretsiz planda günde 20 istek veriyor (Google'ın hata mesajından okundu). |
| K-62 | Cevap vermeyen model | Bir süre atlanır; üst üste başarısız oldukça süre uzar, en fazla 6 saat. | Her soruda aynı zaman aşımını beklememek için. |
| K-63 | Panelde gönderme izni | Panel ve komut satırı, koddan parçaların NVIDIA ve Google'a gideceğini söyleyip repo başına bir kez izin alır. | Yerel klasörün private olup olmadığı bilinemez (K-03'ün yerel karşılığı). |
| K-64 | Yerelde günlük sınır | Günlük düzeltme ve soru sınırları yalnızca GitHub'da uygulanır. | Yerelde anahtar da bilgisayar da kullanıcının kendisinin. |
| K-65 | Karakterler | Ekip, mesleğine göre giyinmiş özgün kaplumbağalardır. Yapay zekâ olmayan Testçi robottur. | Ninja Turtles karakterleri telifli olduğu için kopyalanmadı. |
| K-66 | PR inceleme tetiği (K-70 ile değişti) | Yazma yetkili biri PR'a `ai-review` etiketi koyar. PR kodu yalnızca okunur, çalıştırılmaz; PR onaylanmaz. | K-04 ve K-38 ile uyumlu, fork'lardan gelen PR'larda da güvenli. |
| K-67 | Model ayarı | `.fixcrew.yml` içindeki `models` ile her görevin modelleri değiştirilebilir. | K-13 ve FR-35. |
| K-68 | Issue'larda arama | Issue ve PR'lar yalnızca GitHub'daki `/ask` içinde, gerektiğinde kelimeyle aranır; indekse yazılmaz. | Yerelde GitHub anahtarı istenmez, indeks küçük kalır. |
| K-69 | Test aracı | `test_runner` ayarı `auto`, `pytest`, `jest` veya `vitest` olur. `auto`, Python projesinde pytest'i, yoksa `package.json` içindeki aracı seçer. | K-18. İki dilli repolarda kullanıcı seçebilsin diye. |
| K-70 | PR inceleme tetiği | İncelemeyi, yazma yetkili birinin PR'a yazdığı `/review` yorumu başlatır. `ai-review` etiketi kaldırıldı. | GitHub herkese açık repolarda `pull_request_target` olayını varsayılan olarak engelliyor. Yorum olayı, kullanıcının güvenlik ayarını gevşetmeden ve fork PR'larında da çalışır. |
| K-71 | Açıklama dili | Türkçe issue'da açıklamalar Türkçe istenir. İngilizce gelirse bir kez geri çevrilir; yine İngilizce gelirse kabul edilir. | İlk gerçek denemede Türkçe issue'ya İngilizce açıklama geldi. Doğru bir düzeltme yalnızca dili yüzünden kaybolmasın. |

## PR yorumuyla düzeltme ve sağlamlık (K-72 ile K-101 arası 2026-12-25'te onaylandı, henüz kodlanmadı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-72 | `/fix` ile başlatma | Yazma yetkili birinin PR'a yazdığı `/fix <istek>` yorumu başlatır. Issue'da `/fix` yazılırsa `ai-fix` etiketi önerilir. | Her yorum kota harcamasın; K-04 korunsun. |
| K-73 | Hangi PR'lar | Repodaki bütün açık PR'lar. Fork'tan gelenler hariç. | Eldeki GitHub izni fork'a yazamaz. |
| K-74 | Test şartı | Davranış değişiyorsa önce başarısız olan bir test şarttır. Davranış aynı kalıyorsa mevcut testlerin geçmesi yeter. Türü Dedektif seçip yazar; emin değilse "değişiyor" sayar. | Ad değiştirmek gibi isteklerin başarısız testi olamaz. |
| K-75 | Test yazılamazsa | Davranış değişikliği kanıtlanamazsa commit atılmaz, neyin eksik olduğu yazılır. | K-26 ile aynı. |
| K-76 | Kayıt | Her `/fix` dala tek ve yeni bir commit ekler, geçmiş değiştirilmez. Dal bu arada değiştiyse üzerine yazılmaz, çalışma durur. Aynı PR'daki istekler sırayla işlenir. | Kimsenin işi kaybolmasın, geri alma kolay olsun. |
| K-77 | Çalışmayan durumlar | Kapalı PR, önceden bozuk testler, `.github/` ve gizli dosyalar için commit atılmaz; nedeni ve ne yapılacağı yazılır. | K-15, K-16. |
| K-78 | Mevcut testler | İzin ayrı komutla verilir: `/fix-tests <istek>`. Yalnızca o çalışmada geçerlidir, değişen testler listelenir. | İzni model değil insan versin (K-17). |
| K-79 | Sınırlar | 5 dosya ve 200 satır sınırı her `/fix` için ayrı sayılır. `/fix`, `ai-fix` ile aynı günlük haktan düşer. | Büyük PR'larda da çalışsın, kota korunsun. |
| K-80 | Satır yorumları | İlk sürüm satır yorumlarını okur ama `/fix` genel yorumdan başlar. Satır altından başlatma, gerçek GitHub'da denendikten sonra eklenir. | `pull_request_target` sürprizi tekrarlanmasın. |
| K-81 | Diğer workflow'lar | FixCrew'un commit'i repodaki diğer workflow'ları başlatmaz; sonuç yorumu bunu söyler. Ek anahtar istenmez. | GitHub kuralı. İleride GitHub App ile çözülebilir. |
| K-82 | `main` ile çakışma | Çalışma durur ve çakışmanın nedeni anlatılır. Çözüm üretilebiliyorsa "Çözüm üreteyim mi?" diye sorulur. Kullanıcı kabul ederse ajanlar çözer. | Kullanıcı çakışmayı elle çözmekle uğraşmasın (Esma'nın kararı). |
| K-83 | Onaydan sonra değişiklik | Çalışır. Sonuç yorumu neyin nasıl değiştiğini kısaca gösterir ve GitHub'daki değişen satırlara giden bir bağlantı verir. | İnceleyen kişi yalnızca yeni kısma tek tıkla baksın (Esma'nın kararı). |
| K-84 | Belirsiz istek | Tahmin edilmez. Somut seçenekli tek bir soru sorulur, cevapta önceki konuşma hatırlanır. | Kullanıcı ayrıntılı yazmamış olabilir. |
| K-85 | Hesap içeren değişiklik | Test sınır değerlerini de dener: sıfır, eksi sayı, tam sınır, hemen altı ve üstü. | Hesap hataları çoğu zaman sınırda çıkar. |
| K-86 | Yazılımcı dili | Önce terim sözlüğü ve yaklaşık 50 örnek mesajla ölçüm. Yalnızca bu yetmezse fine-tune. | Kısaltmalar, resmî ve günlük dil, eksik yazılmış istekler anlaşılsın. |
| K-87 | Büyük repolar | Birkaç büyük açık kaynak repoda denenir, sonuç kötü çıksa da README'ye yazılır. | Yalnızca küçük repolarda ölçüldü. |
| K-88 | Sıra | 1. Sağlamlık: kurulum yardımı (`fixcrew init`, `fixcrew doctor`), `/ask` ile açılan issue, model sırası, indeksin GitHub'da saklanması, bilinen yanlış cevap, yarıda kesilen çalışma. 2. `/fix`. 3. Uygulama (K-97). 4. Yazılımcı dili. 5. Büyük repolar. | Yeni özellik sağlam temele eklensin. |
| K-89 | "Bitti" ölçütü | Her durumun testi vardır; her hata mesajı kullanıcının ne yapacağını söyler; gerçek GitHub'da denenmiştir; bilinen eksikler README'dedir. | Model yanılabilir, sistem kullanıcıyı yarı yolda bırakmaz. |
| K-90 | Ürün yönü | FixCrew yalnızca komut beklemez, sıradaki mantıklı adımı da önerir. Kullanıcı kabul etmeden bir şey yapmaz. Düğmelerle kullanılabilen, GitHub'ı kolaylaştıran bir araç olur; uzun vadeli hedef GitHub eklentisidir. | Esma'nın hedefi. |
| K-91 | Konum | FixCrew "bütün izinleri al, her şeyi yap" türü genel bir asistan değildir. GitHub'da çok vakit geçiren kişinin sık yaptığı işlerde (kod düzeltme, PR açma, inceleme) yanında çalışan bir ekiptir. Kullanıcı projesini ve hatalarını başka modellere kopyalayıp baştan anlatmak zorunda kalmaz. | Daha derli toplu, güvenli ve kolay çalışma (Esma'nın tanımı). |
| K-92 | Sıradaki adım | Yalnızca bir işlemden sonra büyük olasılıkla yapılacak adım önerilir (ör. push'tan sonra PR), sonuç başına en fazla 2-3 öneri. Öneriyi PR'ın gerçek durumuna bakan kod seçer. Kod tamamlayıcı gibi: önerir, kullanıcı kabul etmeden yapmaz. | Durup dururken öneri rahatsız eder. |
| K-93 | GitHub'daki kutular | FixCrew'un yorumlarındaki ☐ kutusu, önerilen işi başlatır; yalnızca yazma yetkili kullanabilir. Önce deneme reposunda doğrulanır, çalışmazsa kısa komutlar kullanılır. | Uygulaması olmayanlar da tek tıkla kullanabilsin. |
| K-94 | Geri alma | Her `/fix` sonucunda değişikliği revert commit'iyle geri alma seçeneği bulunur. | Terminal gerekmesin, geçmiş silinmesin. |
| K-95 | Çakışma çözümü | Testlerden geçen çözüm yalnızca PR'ın dalına yeni commit olarak eklenir. İki taraf birbiriyle çelişiyorsa seçimi kullanıcı yapar. | `main`'e dokunulmasın, kimsenin niyeti tahmin edilmesin. |
| K-96 | `/fix` kapsamı | PR'ın konusuyla ilgili küçük davranış değişikliklerini de yapar (5 dosya, 200 satır). Sıfırdan büyük özellik kapsam dışıdır. Benzer hataları başka yerde aramak isteğe bağlı, düşük önceliklidir. | Büyük özelliğin doğruluğunu kanıtlamak çok daha zor. |
| K-97 | Uygulama | Mevcut panel üzerine adım adım: önce tarayıcıdan yüklenebilir panel, sonra kurulum dosyası, en son GitHub App. GitHub'da ve web'de temel işlerin hepsi yapılabilir; uygulama bunların üzerine kolaylık ekleyen ekstradır. | Uygulamayı indirmeyen de eksik kalmasın. |
| K-98 | Düğmeler | Uygulamadaki düğme GitHub'a kullanıcının adına yorum yazar, işi oradaki ekip yapar. | Yetki ve güvenlik kontrolleri tek yerde kalsın. |
| K-99 | İzleme ve gizlilik | Yalnızca kullanıcının seçtiği repolar izlenir; commit, dal, issue ve PR durumuna bakılır. Tuş vuruşları ve başka programlar izlenmez. | Güven. |
| K-100 | Bildirimler | Aynı konu için tek bildirim; "Sonra" ve "Bunu bir daha gösterme" seçenekleri vardır. | Rahatsız etmesin. |
| K-101 | Son tıklama | Birleştirme düğmesi yalnızca GitHub'daki birleştirme sayfasını açar. | Son karar her zaman kullanıcıda (K-16). |

## Kolay kurulum (K-102 ile K-107 arası 2026-12-25'te, K-108 2026-12-26'da onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-102 | Dosya ekleme | `fixcrew init` dosyaları `main`'e doğrudan değil, PR ile ekler. `fixcrew doctor` hiçbir şeyi değiştirmez. | Son tıklama kullanıcıda. |
| K-103 | Kurulumsuz ekleme | GitHub'ı dosya adı ve içeriği dolu açan bir bağlantı. Önce denenecek, henüz yapılmadı. | Bilgisayara kurmak istemeyenler için. |
| K-104 | PyPI | FixCrew PyPI'da yayımlanacak; en sona bırakılabilir, henüz yapılmadı. | `pipx install fixcrew` yetsin. |
| K-105 | Sürüm | Kullanıcılar `fixcrew@v1` kullanacak. Yalnızca gerçek GitHub'da denenen sürüm `v1` olur, henüz yapılmadı. | `main`'deki bir hata herkesi aynı anda bozmasın. |
| K-106 | Anahtarlar | Ekranda görünmez, dosyaya ve kayda yazılmaz, önce küçük bir istekle denenir. Var olan anahtarın üzerine yazılmaz. | Güvenlik. |
| K-107 | Dil | Bilgisayarın dili Türkçeyse Türkçe, değilse İngilizce; `--lang` ile seçilebilir. | Bazı sistemler dilini bildirmiyor. |
| K-108 | Bekleyen kurulum | Kurulum PR'ı açıksa `doctor` "dosya yok" yerine PR'ı birleştirmeyi önerir ve bağlantısını verir. | İlk gerçek denemede kullanıcıyı yanlış adıma yönlendirdi. |

## Düzeltme güvenilirliği (K-109 2026-12-26'da onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-109 | Eski davranış kontrolü | Eleştirmen "Eskiden çalışan hangi durum bozulabilir?" diye sorar ve test yazar. Testler Docker'da eski ve yeni kodda çalışır; eskide geçip yenide kalan varsa düzeltme geri döner. | Bir ölçümde ekip hatayı düzeltti ama boş listeyi bozdu ve bunu kimse fark etmedi. Kararı modelin tahmini değil, gerçek test verir. |

## Soruyla açılan issue (K-110 2026-12-26'da onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-110 | `/ask` ile açılan issue | Başlık veya açıklama `/ask` ile başlıyorsa FixCrew issue'nun altına cevap yazar. İzinler ve günlük sınırlar aynıdır. Issue'yu kapatmaz. Sonradan düzenlenirse yeniden cevaplamaz. | Yeni gelen biri doğal olarak issue açıp soruyor; düzenlemeler günlük hakkı harcamasın. |

## Rehber'in cevapları (K-111 ile K-113 2026-12-27'de onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-111 | Birimler ve açıklamalar | Rehber birimi koddan kontrol eder, para birimi uydurmaz, koddaki açıklamaya güvenmeyip kodla karşılaştırır ve çelişkiyi söyler. | Gerçek bir cevapta 20,00'lik ürün "2.000 TL" oldu ve yanlış bir açıklama doğru sanıldı. Kural hatayı azaltır, bitirmez. |
| K-112 | Cevabın altındaki satır | Süre, token ve kullanılan modeller. | Yavaş veya zayıf bir cevabın nedeni görülebilsin. |
| K-113 | Cevabı temizleme | Bozuk bağlantıları ve boş "Eksik kalan" satırını model değil kod düzeltir. Metin yalnızca "yok" diyorsa silinir, devamı varsa korunur. | Kod her seferinde aynı sonucu verir; gerçek bir uyarı gizlenmesin. |

## Yarıda kalan çalışmalar (K-114 2026-12-27'de onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-114 | İptal, süre dolması, çökme | Son bir temizlik adımı yorumu "Yarıda kaldı" yapar; tamamlanmış cevaba dokunmaz. Makine çökerse sonraki çalışma düzeltir. Günlük hak geri verilmez. | Kullanıcı gelmeyecek bir cevabı beklemesin; başlatıp iptal ederek sınır aşılmasın. |

## Saklanan indeks (K-115 2026-12-27'de onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-115 | İndeksin GitHub'da saklanması | `push` ile çalışan ayrı bir iş hazırlar ve saklar, diğer işler okur. Soru işine `cache-mode: write` verilmez. | GitHub Haziran 2026'dan beri yorum ve issue'yla başlayan işlere yazma izni vermiyor; bunu geri açmak güvenlik riskidir. Ücretsiz kota dakikada 100, günde 1000 parça olduğu için orta boy repoda anlamla arama hiç hazırlanamıyordu. |

## Workflow özeti (K-116 2026-12-27'de onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-116 | Workflow kuralları | Özeti kod çıkarır ve Rehber'e her soruda verilir; "ne zaman başlar, aynı anda olursa" sorularında ayarlara da bakması istenir. | Rehber `concurrency` kuralını atlıyor ya da ikinci çalışmanın ilkini iptal ettiğini sanıyordu. |

## `/fix` ayrıntıları (K-117 ile K-119 arası 2026-12-27'de Esma'nın seçimiyle kararlaştırıldı, henüz kodlanmadı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-117 | Test değişmesi gerekirse | `/fix` hiçbir mevcut testi değiştirmez, PR'da eklenenleri de. Gerekirse commit atmadan durur ve sorar. Kullanıcı kabul ederse `/fix-tests` yazar. (K-78) | Test değişikliğine her zaman insan izin versin. |
| K-118 | Soruya cevap | Cevap `/fix` ile başlar, ör. `/fix 1`. Diğer yorumlar cevap sayılmaz. | Ekip içi konuşma yanlışlıkla iş başlatmasın. |
| K-119 | Soruların sınırı | FixCrew'un `/fix` sırasında sorduğu sorular günlük düzeltme hakkından düşmez. Ayrı bir günlük sınırları vardır: repo başına 50, ayarlanabilir. `/ask` sınırlarından bağımsızdır. | Kod değişmeden hak harcanmasın, kota yine de korunsun. |

## `/fix` kodlanırken eklenenler (2026-12-27; K-122 onaylandı, diğerleri Esma'nın onayını bekliyor)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-120 | Kanıt testinin kontrolü | Dedektif testinin gerçek sonucunu görür ve kilitlenmeden önce düzeltebilir. Şimdilik yalnızca `/fix`. | Ölçümde iki istekte kod doğru, test yanlıştı. |
| K-121 | Belirsizlik kontrolü | Önce yalnızca istek ve yorumlar okunur, kod gösterilmez. | Kodu gören model "bu olmamış" gibi isteklerde tahmin edip kodu değiştirdi. |
| K-122 | İkinci PR | Açık FixCrew PR'ı olan issue'da `ai-fix` yeni çalışma başlatmaz. | Aynı hataya iki düzeltme kafa karıştırır. |
| K-123 | Plan onayı | `require_plan_approval` `/fix` için geçerli değildir. | İstek zaten yazma yetkili bir insanın talimatıdır; sonuç PR'da görünür. |
| K-124 | Sıra | Aynı PR'a yazılan istekler `queue: max` ile sırada bekler. | Varsayılan ayarda üçüncü istek ikinciyi sessizce siliyor. |

## Dedektif'in hızlanması (K-125 ile K-128 arası 2026-12-29'da Esma'nın onayıyla kodlandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-125 | Yoğun Gemini modeli | 4 kez değil 1 kez daha denenir, sonra sıradaki modele geçilir. Sıradaki son model yine sabırla denenir. | GitHub'da her çalışma temiz makinede başladığı için her seferinde yaklaşık 20 saniye boşa gidiyordu. |
| K-126 | Kanıt testinin kontrolü | Dedektif'in okuduğu dosyalar kontrol sorusuna baştan eklenir. | Ölçümde aynı dosyaları yeniden okumak yaklaşık 47 saniye sürdü. |
| K-127 | Aynı anda çalışan işler | İndeks ile Docker hazırlığı ve belirsizlik kontrolü ile arama birlikte yürür. Planlayıcı, test kontrol edilirken başlar; test değişirse o plan atılır, token'ı yine sayılır. | Testlerin çoğu doğru olduğu için plan genellikle beklemeden hazır olur. |
| K-128 | Canlı yorum | Ajanın ara adımı ve geçen süre görünür, 30 saniyede bir yenilenir. Bitmiş cevabın üzerine yazılamaz. | Uzun süren adım takılmış gibi görünüyordu. |

## Mevcut test engel olduğunda (K-129 2026-12-29'da Esma'nın onayıyla kodlandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-129 | Yeni test geçti, eski test bozuldu | Dedektif nedenine bakar. Eski test isteğin değiştirdiği davranışı bekliyorsa tekrar denenmez, hemen sorulur. Kodcu'nun hatasıysa yeniden denenir. Yalnızca `/fix`. | Engel olan test için 3 deneme boşa gidiyordu. Hata Kodcu'daysa kullanıcıya doğru bir testi değiştirmesi söylenmesin. |

## `/fix-tests` (K-130 ile K-135 arası 2026-12-30'da Esma'nın seçimiyle kararlaştırıldı; K-136 ve K-137 kodlanırken eklendi ve aynı gün onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-130 | İzin | Yalnızca `/fix-tests` ile başlayan çalışmada ve yalnızca isteğe engel olan testler için geçerlidir. | İzni insan verir ve kapsamı dardır. |
| K-131 | İstek yazılmazsa | Bu PR'da bir testin durdurduğu son istek yapılır. İstek FixCrew'un kendi yorumunda gizli saklanır; başkasının yazdığı sayılmaz. | Aynı isteği yeniden yazmak gerekmesin, ama hangi isteğin yapıldığı da görülsün. |
| K-132 | Sınırı kim korur | Model değil kod: engel olan testlerin satırları ve import'lar dışında dosyada hiçbir şey değişemez. Dosyadaki bütün testler engelse yardımcı fonksiyonlar da değişebilir. | Modelin sözüne güvenilmez. |
| K-133 | Commit | Kod ve testler iki commit, tek seferde gönderilir. | Ayrı incelenebilsin; testlerin bozuk olduğu ara durum PR'da görünmesin. |
| K-134 | Yorum | Değişen testlerin eski ve yeni hali, silinenler ayrı listede nedeniyle. | Testin gevşetilip gevşetilmediğini insan da görebilsin. |
| K-135 | Zaten geçmeyen testler | Nedenine bakılır; kod yanlışsa kod, test eskiyse test düzeltilir, belli değilse sorulur. İlgisizlere dokunulmaz. | Doğru bir test koda uydurulmasın. |
| K-136 | Yeri bulunamayan testler | Döngüyle veya değişkenle adlandırılan testler değiştirilmez, kullanıcıya söylenir. | Neyin değiştiği kontrol edilemez. |
| K-137 | Yalnızca test eskiyse | Planlayıcı ve kanıt testi atlanır, tek commit olur. | Değişecek kod yoktur. |

## Numaralı sorular ve `/fix 1` (K-138 ile K-144 arası 2026-12-30'da Esma'nın seçimi ve plan onayıyla kararlaştırıldı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-138 | Sorunun biçimi | Tek kısa soru ve 2-4 numaralı seçenek. Her seçenek olduğu gibi uygulanabilir. Kod satırları sorunun içinde değil, altındaki bağlantılarda durur. | Gerçek denemede soru zor anlaşılıyordu. |
| K-139 | Cevaba ek | `/fix 2 ama sınır 200 olsun` yazılabilir, seçenek ve ek birlikte okunur. | İsteği baştan yazmak gerekmesin. |
| K-140 | Kim cevaplar | Yazma yetkisi olan herkes. | Ekipte soruyu başka biri de cevaplayabilir. |
| K-141 | Sorudan sonra yeni commit | Eski numara geçersizdir, ilk isteğe yeni kodla yeniden bakılır. | Seçenekler yeni koda uymayabilir. |
| K-142 | Birden çok açık soru | FixCrew hangisi olduğunu sorar, `/fix A1` ile cevaplanır. Harfler sabittir. | Yanlış soruya cevap sayılmasın. |
| K-143 | Cevaptan sonra hâlâ belirsizse | Yeni soru sorar, eskisi kapanır. Sayı sınırı yalnızca günlük 50 sorudur (K-119). | Tahmin edilmesin. |
| K-144 | Sorunun saklanması | Soru FixCrew'un kendi yorumunda gizli saklanır; başkasının yazdığı sayılmaz. Çalışma sonuçsuz kalırsa soru açık kalır. | Aynı cevap yeniden gönderilebilsin. |

## Sonuç yorumunun metinleri (K-145 ve K-146, `/fix-tests`'in GitHub'daki ilk denemesinden sonra 2027-01-01'de Esma'nın onayıyla)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-145 | Commit başlığı | Model başlık yazmazsa ya da PR'ın başlığını kopyalarsa isteğin kendisi yazılır; `/fix 1` için seçilen cevap yazılır; ardından `/fix-tests` gelirse de bu korunur. | İlk denemede kargo değişikliğinin commit'i PR'ın eski konusunu taşıdı. |
| K-146 | Kodlayıcı'nın testler hakkındaki sözleri | Mevcut testler uyarlandıysa Kodlayıcı'nın açıklamasından testlerle ilgili cümleleri kod çıkarır. Değişen testleri ve test sonucunu program kendisi yazar. | Kodlayıcı açıklamasını testler uyarlanmadan önce yazar; yorum kendisiyle çelişiyordu. Prompt'a yazılan uyarı 2 denemenin 2'sinde işe yaramadı, o yüzden kod yapar. |
| K-147 | Uyarlanan testin adı eskirse | (2027-01-02, Esma'nın seçimi) Model yalnızca yeni adı söyler, adı program yazar ve eski adla eşleştirip öyle kontrol eder. Yeni adlı test geçmeli, eski adlı kalmamalı. Başka bir dosya bu adı kullanıyorsa ad değişmez. Yorumda eski ve yeni ad görünür. | `test_default_shipping_is_6_00` artık 5,00 bekliyordu. Ad serbestçe değişseydi hangi testin değiştiği izlenemezdi. |

## Tutarların birimi (K-148 ile K-152, 2027-01-01'de Esma'nın seçimi, plan 2027-01-02'de onaylandı)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-148 | Yöntem | Model yalnızca istekteki tutarı ve koddaki bir örneği kopyalar (100.00 → `10_000`). Hesabı ve karşılaştırmayı kod yapar. Tutar istekte, örnek kodda yoksa sayılmaz. | 150,00 bir kez `150_000` kuruş yazıldı; yeni test ve Eleştirmen aynı hatayı kaçırdı. Prompt kuralı işe yaramadı. |
| K-149 | Ne yanlış sayılır | Yalnızca birim kayması (10'un katları, saat/dakika, 1024). Başka farklar yanlış sayılmaz. | "2 lira daha pahalı olsun" gibi doğru değişikliklere yanlış alarm verilmesin. |
| K-150 | Ne zaman bakılır | Hesap, yeni testi kontrol eden adımdan önce verilir; her değişiklikte koddaki sayılar modele sorulmadan okunur. Kayma varsa Kodlayıcı düzeltir, düzelmezse PR'a hiçbir şey eklenmez. | Hata test kilitlenmeden düzelsin. |
| K-151 | Yorum | Her tutarın koddaki karşılığı yazılır. Bulunamayan tutarda "sen kontrol et" denir, değişiklik yine eklenir. | Son kontrol insanda kalsın. |
| K-152 | Süre | İstekte rakam yoksa bu adım çalışmaz. Tablo en fazla 90 saniye beklenir; gelmezse kontrol edilemediği yorumda yazar. | Yavaş model işi durdurmasın. |

## Geri alma: `/undo` (K-153 ile K-158, 2027-01-02'de Esma'nın seçimi ve plan onayıyla)

| No | Konu | Karar | Neden |
|---|---|---|---|
| K-153 | Başlatma ve seçim | PR'a `/undo` yazılır. Tek başına yalnızca numaralı liste gelir, istenen herhangi bir değişiklik numarayla seçilir. Numaralar değişmez. | Yalnızca son değişiklikle sınırlı kalmasın, yanlışlıkla geri alma olmasın. |
| K-154 | Kod ve test | Değişikliğin tek numarası vardır: `/undo 1` ikisi, `/undo 1 kod` ya da `/undo 1 test` biri. Ayrım dosyaya göredir; kodla aynı commit'te gelen yeni test de testtir. | Hangisinin geri alınacağını kullanıcı seçsin. |
| K-155 | Testler bozulursa | Önce bozulacak testler gösterilir, `/undo onayla` yazılırsa eklenir. Testler çalışamazsa da onay istenir. | Karar kullanıcıda kalsın. |
| K-156 | Aynı satırlar sonradan değiştiyse | Kullanıcıya engel olan commit'ler yazılır, onay beklenmeden ajanlar birleştirmeyi dener (en çok 3 kez), sonunda ne çıkarıldığı ve ne korunduğu yazılır. Yalnızca kod ya da yalnızca test geri alınırken değişikliğin kendi testi bozulursa onay istenir. İkisi birlikte geri alınırken o testler de geçmelidir; bunlar ya da başka testler bozulursa eklenmez. | Kullanıcı elle uğraşmasın ama durumu bilsin. |
| K-157 | Kapsam | Yalnızca `/fix` ve `/fix-tests` ile eklenenler. `ai-fix` PR'ının ilk düzeltmesi listede yoktur. Geri almanın geri alınması yoktur. | İlki için PR'ı kapatmak, ikincisi için yeniden `/fix` yazmak yeter. |
| K-158 | Sınırlar | `/undo` günlük düzeltme hakkından düşmez. PR `main` ile çakışsa da çalışır. | Çoğu geri almada model çalışmaz; geri alma çakışmayı da bitirebilir. |
