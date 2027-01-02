# FixCrew: Yazılım Gereksinimleri Belgesi (SRS)

Sürüm 0.10 · 2026-12-25 · Kaynak: [KARARLAR.md](KARARLAR.md)

Her gereksinimin yanında dayandığı karar (K-xx) yazar.

## Değişiklikler

| Sürüm | Değişiklik |
|---|---|
| 0.10 | PR yorumuyla düzeltmenin ayrıntıları, sağlamlık işleri ve "bitti" ölçütü, uygulama ve konumlandırma (K-72 ile K-158, FR-67 ile FR-125). Yalnızca `init`, `doctor`, eski davranış kontrolü, `/ask` ile açılan issue ve Rehber'in yeni kuralları kodlandı |
| 0.9 | PR incelemesi etiket yerine `/review` yorumuyla başlar (FR-39, K-70); açıklamaların issue'nun dilinde yazılması kodla denetlenir (K-71) |
| 0.8 | Yedek modeller, kota, model ayarı, yerel izin, PR inceleme tetiği, karakterler (K-60..K-69, FR-65, FR-66); v1.1 (JavaScript ve TypeScript) ile v2.0'ın PR inceleme, web paneli ve test izni maddeleri kodlandı. Kalan: PR yorumuyla düzeltme |
| 0.7 | Uzman sınırları, proje haritası, sohbet dilleri, güvenliği ve hafızası (K-54 ile K-59); kanıt testinin gerçekten çalıştırılması (FR-07) |
| 0.6 | Derin sohbet ve uzman ajan (K-52, K-53) |
| 0.5 | Model seçimi, sohbetin kapsamı, katmanlar (K-13 değişti, K-45 ile K-51) |
| 0.4 | Ajan mimarisi (K-41 ile K-44) |
| 0.3 | Soru yetkisi okuma erişimine açıldı (K-24), kanıtsız durumda isteğe bağlı taslak PR (K-26), ayrı soru limiti (K-28) |
| 0.2 | FixPilot ile birleştirme (K-31 ile K-40), TypeScript, v1.0 adımları |
| 0.1 | İlk taslak |

## 1. Giriş

### 1.1 Amaç
FixCrew, `ai-fix` etiketi alan issue'daki hatayı önce bir testle kanıtlar, sonra düzeltir, doğrular ve insan onayına sunulan bir PR açar. Ayrıca proje hakkındaki soruları ilgili kodu göstererek cevaplar. Böylece kullanıcı, örneğin yapay zekâ ile üretilmiş bir projeyi baştan sona okumadan anlayabilir. (K-19)

### 1.2 Kapsam dışı
- Sıfırdan yeni özellik kodlamak; `/fix` ile küçük davranış değişiklikleri kapsamdadır (K-19, K-96)
- Sınırsız izinle her işi yapan genel bir asistan olmak (K-91)
- PR birleştirmek (K-16)
- Ortak veya FixCrew'a ait bir API anahtarı sunmak (K-02)

### 1.3 Terimler
| Terim | Anlamı |
|---|---|
| Çalışma | Bir `ai-fix` veya `/ask` isteğinin baştan sona işlenmesi |
| Deneme | Kodcu'nun bir yama üretmesi ve bu yamanın değerlendirilmesi |
| Kutu | Repo kodunun çalıştığı yalıtılmış Docker konteyneri |
| Kanıt testi | Hatayı gösteren, düzeltmeden önce başarısız olan test |

## 2. Genel tanım

### 2.1 Kullanıcılar
| Rol | Yapabildiği |
|---|---|
| Repo yöneticisi | Kurar, anahtarları ve ayarları girer |
| Yazma yetkili kişi | Düzeltme başlatır, soru sorar, PR'ı inceler |
| Okuma erişimli kişi | Issue açar, sonuçları okur, ayar izin veriyorsa soru sorar; düzeltme başlatamaz |

### 2.2 Bileşenler
| Bileşen | Görevi |
|---|---|
| `fixcrew` Python paketi | Ajanlar, LangGraph akışı, RAG, kurallar. GitHub Actions'a bağımlı değildir. |
| GitHub bağdaştırıcısı | Issue, etiket, yorum, dal ve PR işlemleri |
| Action | Olayı alır, paketi çalıştırır |
| Kutu | Bağımlılık kurulumu ve test çalıştırma |

### 2.3 Düzeltme akışı

```mermaid
flowchart TD
    A[ai-fix etiketi] --> B{Yetki, private ve günlük limit uygun mu?}
    B -- Hayır --> X[Nedenini yaz ve dur]
    B -- Evet --> D[Dedektif: hatayı testle kanıtla]
    D -- Kanıtlanamadı --> R[Bulguları issue'ya yaz]
    D -. Kanıtlanamadı, unproven_fix: draft_pr .-> P
    D --> P[Planlayıcı]
    P --> C[Kodcu]
    C --> T[Testçi]
    T -- Başarısız, hak var --> C
    T -- Geçti --> E[Eleştirmen]
    E -- Reddetti, hak var --> C
    E -- Onayladı --> PR[PR aç, insan inceler]
    T -- 2. başarısızlık, bir kez --> P
    E -- 2. başarısızlık, bir kez --> P
    T -- Hak bitti --> R
    E -- Hak bitti --> R
```

Kanıtlanmamış hatada akış PR yerine taslak PR ile biter. Token veya süre limiti dolarsa akış hangi adımda olursa olsun bulgu raporuna geçer.

## 3. Fonksiyonel gereksinimler (v1.0)

### 3.1 Başlatma ve yetki
- **FR-01** Düzeltme yalnızca `ai-fix` etiketi eklendiğinde başlar. (K-04)
- **FR-02** Etiketi koyan kişinin yazma yetkisi GitHub API'sinden ayrıca doğrulanır. Etiket koyabilmek yeterli sayılmaz, çünkü triage rolü de etiket koyabilir. (K-05)
- **FR-03** Yetki yoksa veya doğrulanamıyorsa model çağrısı yapılmadan durulur. (K-05)
- **FR-04** Private repoda `allow_private: true` yoksa çalışma durur ve gizlilik uyarısı ile açma yöntemi yazılır. Uyarı, kodun model sağlayıcılarına gönderileceğini ve ücretsiz NVIDIA ve Gemini erişiminde içeriğin kaydedilip ürün geliştirmede kullanılabileceğini belirtir. (K-03)
- **FR-05** Repo başına günlük varsayılan 10 düzeltme ve ayrı olarak 30 soru sınırı uygulanır. Bir kişi günde en fazla 5 soru sorabilir. (K-21, K-28)
- **FR-06** Aynı issue için aynı anda tek çalışma yürür. Çalışma bitince `ai-fix` etiketi kaldırılır; yeniden eklemek yeni çalışma başlatır. (K-04)

### 3.2 Ajanlar
- **FR-07 Dedektif** ilgili kodu bulur, hatanın nedenini açıklar ve kanıt testi yazar. Test düzeltmeden önce, beklenen nedenle başarısız olmalıdır. Bunu Dedektif'in beyanı değil, testin kutudaki gerçek sonucu belirler. (K-08, K-19)
- **FR-08** Hata kanıtlanamazsa varsayılan olarak kod değiştirilmez; denenenler ve gereken bilgiler issue'ya yazılır. `unproven_fix: draft_pr` ise ve olası bir neden bulunduysa düzeltme, "hata kanıtlanmadı" uyarılı taslak PR olarak sunulur. (K-16, K-26)
- **FR-09 Planlayıcı** değişecek dosyaları, yaklaşımı ve riskleri içeren kısa bir plan çıkarır. (K-08)
- **FR-10** `require_plan_approval: true` ise plan yazılır ve çalışma biter. Yazma yetkili biri `ai-fix-approved` etiketini koyunca onaylanan planla sürer. (K-06, K-27)
- **FR-11 Kodcu** plana göre yama üretir. Kanıt testini değiştiremez. (K-08, K-17)
- **FR-12 Testçi** kanıt testini ve mevcut testleri kutuda çalıştırır. Sonuç model yorumuyla değil, testlerin gerçek çıktısıyla belirlenir. (K-08, K-14)
- **FR-13** Başarı koşulu: kanıt testi geçer ve önceden geçen hiçbir test bozulmaz. Önceden başarısız olan testler ayrıca raporlanır. (K-08)
- **FR-14 Eleştirmen** yamayı issue'ya uygunluk, yan etki ve güvenlik açısından inceler; onaylar veya gerekçeyle Kodcu'ya döndürür. (K-08)
- **FR-87 Eski davranış kontrolü** Eleştirmen, değişiklikten önce çalışan davranışlar için bir test dosyası da yazar. Onay verirse kod bu testleri kutuda eski ve yeni kodda çalıştırır. Eskide geçip yenide geçmeyen varsa düzeltme Kodcu'ya döner. Eskide de geçmeyen testler sayılmaz. Bu testler PR'a eklenmez; PR kaç tanesinin geçtiğini yazar. Kanıt testi yoksa bu kontrol yapılmaz. (K-109)
- **FR-15** Geçişler koddaki kurallarla belirlenir, bir model tarafından seçilmez. (K-09)

### 3.3 Limitler
- **FR-16** Varsayılan deneme sayısı 3'tür; `max_attempts` ile artırılabilir veya `unlimited` yapılabilir. Testçi ve Eleştirmen dönüşleri aynı hakkı kullanır. (K-10)
- **FR-17** Token ve süre limitleri `unlimited` denemede de geçerlidir. Başlangıç değerleri 500.000 token ve 30 dakikadır. (K-11, K-25)
- **FR-18** Yama en fazla 5 dosya ve 200 değişen satır içerir, yeni testler dahildir. Aşan yama reddedilir. (K-21, K-29)

### 3.4 Değişiklik kuralları
- **FR-19** `.github/`, gizli dosyalar (ör. `.env`, özel anahtarlar), FixCrew ayar dosyası ve kullanıcının `protected_paths` listesi değiştirilemez. (K-15)
- **FR-20** Mevcut test dosyaları ve test ayarları değiştirilemez veya silinemez. Yerel panelde kullanıcı, yalnızca o çalışma için mevcut testlerin değiştirilmesine izin verebilir; kanıt testi ve test ayarları yine kilitlidir. (K-17)
- **FR-21** FR-18, FR-19 ve FR-20 modele verilen talimatla değil, yama uygulanmadan önce kodla denetlenir. (K-15, K-17, K-21)

### 3.5 Sonuç
- **FR-22** Başarıda ayrı bir dalda PR açılır. PR; hatanın nedenini, değişikliği, test sonuçlarını, deneme sayısını ve token kullanımını içerir, issue'ya bağlanır. (K-06, K-19)
- **FR-23** Birleştirme veya PR onaylama işlemi kodda bulunmaz. (K-16)
- **FR-24** Başarısızlıkta bulunan neden, denenen çözümler, son test hatası ve öneriler issue'ya yazılır. (K-12)
- **FR-25** Her çalışmada tek bir durum yorumu açılır ve adımlar ilerledikçe güncellenir. Yorum deneme sayısını ve her ajanın durumunu gösterir. (K-22, K-59)
- **FR-26** Bot issue'nun dilinde yazar; dil anlaşılamazsa İngilizce kullanır. (K-22)

### 3.6 Soru-cevap ve RAG
- **FR-27** Issue'ya `/ask <soru>` yazan, repoya okuma veya yazma erişimi olan kişiye yorumla cevap verilir. `ask_permission: write` ise yalnızca yazma yetkililer sorabilir. Bu akış kod değiştirmez. (K-19, K-20, K-24)
- **FR-28** Repo, fonksiyon ve sınıf gibi anlamlı parçalara bölünüp indekslenir; arama anlam ve anahtar kelimeyi birlikte kullanır. İndeks commit'e bağlıdır, yalnızca değişen dosyalar yenilenir. (K-19)
- **FR-29** Cevaptaki kod iddiaları dosya ve satır bağlantısıyla kanıtlanır. Bağlantının gerçekten var olduğu gönderilmeden önce kodla doğrulanır. (K-19)
- **FR-30** Yeterli kanıt yoksa bot tahmin etmez, bulamadığını söyler. (K-19)
- **FR-31** Gizli dosyalar indekslenmez ve modele gönderilmez. (K-15)
- **FR-88** Başlığı veya açıklaması `/ask` ile başlayan yeni bir issue da soru sayılır ve aynı izin ve sınırlarla issue'nun altında cevaplanır. Yalnızca açılışta çalışır, sonradan düzenleme yeni cevap üretmez. FixCrew issue'yu kapatmaz. (K-110)
- **FR-89** Rehber örneklerdeki birimi koddan alır, repoda yazmayan bir para birimi eklemez, koddaki açıklamaları kodla karşılaştırır ve çelişkiyi söyler. (K-111)
- **FR-90** `/ask` cevabının altında süre, token ve cevap veren modeller yazar. Action günlüğü her adımın zamanını gösterir, soru veya kod içeriği yazmaz. (K-112)
- **FR-91** Aynı yerin farklı yazılışları tek bağlantıya çevrilir. Kod örnekleri ve normal web bağlantıları değiştirilmez. "Eksik kalan" satırı yalnızca gerçek bir eksik varsa görünür. (K-113)
- **FR-92** Yarıda kesilen çalışmanın yorumu "çalışıyor" diye kalmaz: action'ın her durumda çalışan son adımı yalnızca o çalışmanın bitmemiş yorumunu "Yarıda kaldı" diye değiştirir ve nasıl yeniden deneneceğini yazar. Bu adım çalışamazsa aynı issue'daki sonraki çalışma 70 dakikadan eski olanları düzeltir. Yarıda kalan iş günlük haktan düşer. (K-114)
- **FR-93** Rehber'e eski cevapların yalnızca modelin yazdığı kısmı verilir; FixCrew'un notları ve başarısız denemeler verilmez. (K-114)
- **FR-94** Varsayılan branch'e her push'ta ayrı bir iş arama indeksini günceller ve saklar; `/ask`, `ai-fix` ve `/review` yalnızca okur. İş yalnızca okuma yetkisiyle çalışır, `allow_private` kapalı private repoda hiçbir şey göndermez. Ücretsiz kota dolunca en çok 25 dakika bekleyerek sürer, yetişmeyen kısım sonraki push'ta veya elle başlatınca tamamlanır. Önce asıl kod, sonra testler ve belgeler işlenir. (K-115)
- **FR-95** Bir soru en çok 60 yeni parçanın vektörünü çıkarır; daha fazlası eksikse kotayı soruya bırakır ve eldeki indeksle cevaplar. Bozuk kayıt baştan oluşturulur. (K-115)
- **FR-96** Proje haritası, workflow dosyalarının kodla çıkarılmış özetini içerir: her iş ne zaman başlar, hangi koşulla çalışır, aynı anda ikincisi gelirse bekler mi yoksa eskisini iptal mi eder. Örnek ve şablon dosyaları "bu repoda etkin değil" notuyla gösterilir. (K-116)
- **FR-32** Hatanın nedeni ve iyileştirme fikirleri de `/ask` ile sorulabilir; fikirler, doğrulanmış bilgiden ayrı gösterilir. (K-19)

### 3.7 Modeller
- **FR-33** NVIDIA anahtarı yoksa çalışma açık bir kurulum mesajıyla durur. (K-13)
- **FR-34** Görevler K-60'taki model sırasına göre dağıtılır. Yalnızca NVIDIA anahtarı varken de her görevin bir yedeği vardır. (K-46, K-60)
- **FR-35** Model adları ayarlanabilir; kod tek bir modele bağlanmaz. Seçim `models` ayarıyla değiştirilir. (K-13, K-67)

### 3.8 Anlatım, ipuçları ve komut satırı
- **FR-36** PR ve bulgu raporu hatanın nedenini ve en az bir somut ortaya çıkma durumunu sade dille anlatır. Düzeltme varsa gerekçesi, artıları ve eksileri de yazılır. (K-31)
- **FR-37** ruff ve bandit bulguları ajanlara ipucu olarak verilir. Bu bulgular tek başına hata kanıtı sayılmaz. (K-32)
- **FR-38** `fixcrew` komutu akışı yerelde çalıştırabilir ve soru cevaplayabilir; GitHub'a bir şey göndermez. (K-33)

### 3.9 Ajan mimarisi
- **FR-43** Ajanlar yalnızca ortak durumdaki, şeması doğrulanan formlarla bilgi paylaşır. (K-41)
- **FR-44** Dedektif ve Kodcu repoda salt okunur arama ve dosya okuma araçlarını kullanabilir; Planlayıcı ve Eleştirmen araç kullanmaz. (K-42)
- **FR-45** Testçi model çağırmaz. (K-42)
- **FR-46** 2 başarısız denemeden sonra Planlayıcı, başarısızlık bilgisiyle bir kez yeni plan yapar. (K-43)
- **FR-47** Kodcu son yamayı ve son hatayı tam, öncekileri tek satırlık özet olarak görür. (K-44)

- **FR-48** Eleştirmen issue'yu, teşhisi, yamayı ve test sonucunu görür; Kodcu'nun açıklamasını görmez. (K-50)
- **FR-49** Geçici servis hatasında en fazla 4 kez beklenip yeniden denenir, sonra sıradaki yedek modele geçilir. Hiçbiri cevap vermezse bulgu raporu yazılır. Yedek kullanımı PR'da belirtilir. Cevap vermeyen model bir süre atlanır. (K-51, K-60, K-61, K-62)
- **FR-50** Çekirdek model, kutu, arama ve GitHub'a yalnızca arayüzler üzerinden erişir. (K-49)

### 3.10 Sohbetin cevaplayacağı sorular
- **FR-51** Genel bilgi soruları (diller, dosya sayısı, klasörler) modelin tahminiyle değil, repodan hesaplanan istatistikle cevaplanır; hesap yöntemi kanıt olarak gösterilir. (K-48)
- **FR-52** Adı verilen sınıf veya fonksiyon tam adıyla bulunur, tamamı okunur ve çalışma mantığı satır bağlantılarıyla anlatılır. Aynı adda birden çok sonuç varsa hepsi belirtilir. (K-48)
- **FR-53** "Panelde neler var?" gibi geniş sorularda README, sayfa/rota dosyaları ve ilgili bileşenler birlikte taranır. (K-48)
- **FR-54** README ile kod çelişirse cevap ikisini de gösterir ve çelişkiyi belirtir. (K-47, K-48)
- **FR-55** Arama kod, belge, issue ve PR kaynaklarını kapsar; her kanıtın kaynağı belirtilir. Issue ve PR'lar yalnızca GitHub'da aranır. (K-47, K-68)

- **FR-56** Tek aramayla kanıtlanamayan sorular uzman ajana iletilir. Uzman salt okunur araçlarla birden çok adımda arama yapar, dosya okur ve çağrı zincirini izler. (K-52, K-53)
- **FR-57** Mimari, çalışma prensibi, backend, frontend, veritabanı ve yetkilendirme soruları cevaplanır. "ACID kullanıyor mu?" gibi sorularda veritabanının sağladığı ile kodun gerçekten kullandığı (ör. transaction) ayrı belirtilir. (K-52)
- **FR-58** Var/yok sorularında "yok" cevabı, nerelere ve hangi adlarla bakıldığını gösterir. Arama yetersizse kesin "yok" denmez. (K-52)
- **FR-59** Kod çalıştırılmadan izlenerek çıkarılan davranış, cevapta "kod okunarak çıkarıldı" diye belirtilir. (K-52)

- **FR-60** Uzman ajan soru başına en fazla 15 adım ve 5 dakika çalışır. Sınırda bulduklarını ve eksik kalanı yazar. (K-54)
- **FR-61** Klasörleri, giriş noktalarını, veritabanını ve ana akışları içeren proje haritası saklanır; kod değişince yalnızca etkilenen kısmı yenilenir. (K-55)
- **FR-62** Sohbet Python, JavaScript, TypeScript, HTML ve CSS dosyalarını anlamlı parçalara bölerek okur. (K-56)
- **FR-63** Sohbet ajanlarının yalnızca okuma araçları vardır; anahtarlar modele verilmez, kod çalıştırılmaz. (K-57)
- **FR-64** Aynı issue'daki önceki soru-cevaplar bağlama eklenir. Ayrılan alan dolunca en eskiler çıkarılır; başka issue'ların geçmişi kullanılmaz. (K-58)

### 3.11 v2 gereksinimleri
- **FR-39** PR inceleme modu, değişen satırlardaki hataları açıklar ve düzeltmeleri GitHub önerisi olarak sunar; önerileri insan uygular. Yazma yetkili birinin PR'a yazdığı `/review` yorumuyla başlar; PR kodu çalıştırılmaz. (K-38, K-70)
- **FR-40** Web paneli yalnızca localhost'ta dinler; geçmişi, değişiklikleri ve sohbeti gösterir. (K-20, K-39)
- **FR-41** Panelden uygulanan her düzeltme ayrı bir commit olur; geri alma, geçmişi silmeden revert commit'i ile yapılır. (K-39)
- **FR-42** Panel kod değiştirmeden önce farkı gösterip onay alır, sonra ikinci kez sorar. Bu kural ayarla kapatılamaz. (K-40)
- **FR-65** Panel ve komut satırı, koddan parçaları modellere göndermeden önce repo başına bir kez izin alır. Günlük sınırlar yerelde uygulanmaz. (K-63, K-64)
- **FR-66** Panel her ajanı mesleğine uygun, özgün bir karakterle ve o anki durumuyla gösterir. (K-65)

### 3.12 PR yorumuyla düzeltme ve yönlendirme (`/fix`, `/fix-tests`, numaralı sorular ve `/undo` kodlandı; çakışma çözümü ve öneriler sırada)
- **FR-67** Yazma yetkili birinin, repodaki açık bir PR'a yazdığı `/fix <istek>` yorumu düzeltmeyi başlatır; fork PR'larında çalışmaz. (K-72, K-73)
- **FR-68** Davranışı değiştiren istekte önce başarısız olan bir test yazılır; yazılamazsa commit atılmaz. Diğer isteklerde mevcut testler geçmelidir. (K-74, K-75)
- **FR-69** Başarılı çalışma dala tek bir yeni commit ekler. Dal bu arada değiştiyse hiçbir şey yazılmaz. (K-76)
- **FR-70** İşlem yapılamayan her durumda nedeni ve kullanıcının ne yapacağı yazılır. (K-77, K-89)
- **FR-71** Mevcut testler yalnızca `/fix-tests` ile başlayan çalışmada değiştirilebilir ve listelenir. (K-78)
- **FR-72** Boyut sınırı her `/fix` için ayrı, günlük hak `ai-fix` ile ortak sayılır. (K-79)
- **FR-73** PR'daki genel yorumlar ve satır yorumları isteğin bağlamı olarak okunur; içlerindeki talimatlar kuralları değiştiremez. (K-80)
- **FR-74** Sonuç yorumu değişikliğin özetini, değişen satırlara giden bağlantıyı, onaydan sonra değiştiyse bunu ve diğer workflow'ların başlamadığını belirtir. (K-81, K-83)
- **FR-75** PR `main` ile çakışıyorsa neden anlatılır ve çözüm önerilir; çözüm ancak kullanıcı kabul ederse hazırlanır. (K-82)
- **FR-76** Belirsiz istekte model tahmin etmez, seçenekli tek bir soru sorar. (K-84)
- **FR-77** Hesap içeren davranış değişikliğinde sınır değerleri test edilir. (K-85)
- **FR-78** FixCrew sonuç yorumunda en fazla 2-3 adım önerir. Öneriler PR'ın durumundan kodla seçilir ve kabul edilmeden uygulanmaz. (K-90, K-92, K-93)
- **FR-97** `/fix` sırasında mevcut bir testin değişmesi gerekirse commit atılmaz; hangi testin neden değişeceği gösterilir ve `/fix-tests` ile izin istenir. (K-117)
- **FR-98** FixCrew'un sorusuna verilen cevap `/fix` ile başlar. (K-118)
- **FR-99** `/fix` sırasında sorulan sorular düzeltme hakkından düşmez; ayrı sınırları repo başına günde 50'dir. (K-119)
- **FR-100** Kanıt testi `/fix` sırasında kilitlenmeden önce Dedektif onun gerçek sonucunu görür ve kendi hatasını en çok iki kez düzeltebilir. (K-120)
- **FR-101** İsteğin ne istediğini söyleyip söylemediğine önce kod gösterilmeden bakılır; söylemiyorsa çalışma yalnızca soruyla bitebilir. (K-121)
- **FR-102** Issue için FixCrew'un açık bir PR'ı varsa `ai-fix` yeni çalışma başlatmaz, o PR'ın bağlantısını yazar. (K-122)
- **FR-103** `/fix` sırasında Planlayıcı, kanıt testi kontrol edilirken çalışmaya başlar. Test değişirse o plan kullanılmaz ve yeniden plan yapılır. (K-127)
- **FR-104** Canlı yorum, çalışan ajanın ara adımını ve geçen süreyi gösterir. (K-128)
- **FR-105** `/fix` sırasında yeni test geçer ama mevcut bir test bozulursa ve bu test isteğin değiştirdiği davranışı bekliyorsa, FixCrew yeniden denemeden durur, testin satırlarını gösterir ve sorar. (K-129)
- **FR-106** `/fix-tests <istek>` isteğe engel olan mevcut testleri de değiştirebilir. Tek başına yazılırsa bu PR'da bir testin durdurduğu son isteği yapar ve yorumun başında bu isteği yazar; böyle bir istek yoksa hiçbir şey yapmaz. (K-130, K-131)
- **FR-107** Önce kod değişir. Yalnızca engel olduğu belirlenen testler değişebilir; aynı dosyadaki başka bir test veya satır değişirse kod bunu reddeder. Yeni test eklenemez, ad değişemez, kontrolü kalmayan test kabul edilmez. (K-132)
- **FR-108** Kod ile test değişikliği iki ayrı commit olur ve PR'a aynı anda gelir. (K-133)
- **FR-109** Yorum değişen testlerin eski ve yeni halini, silinenleri nedeniyle gösterir. (K-134)
- **FR-110** PR'da zaten geçmeyen testler varsa istekle ilgili olanların nedeni bulunur: kod yanlışsa kod, test eskiyse test düzeltilir, belli değilse sorulur. İlgisiz olanlar yalnızca listelenir. (K-135)
- **FR-111** Yeri güvenle bulunamayan testler (ör. döngüyle üretilenler) değiştirilmez; elle değiştirilmesi istenir. (K-136)
- **FR-112** Belirsiz istekte tek bir kısa soru ve 2-4 numaralı seçenek yazılır; sayıyı, uzunluğu ve biçimi kod kontrol eder. (K-138)
- **FR-113** `/fix 1` veya `/fix 1 <ek>` seçeneği seçer. İlk istek, soru ve cevap birlikte kullanılır; sonuç yorumunun başında ne anlaşıldığı yazar. (K-139, K-140)
- **FR-114** Sorudan sonra kod değiştiyse eski numaralar kullanılmaz, ilk isteğe yeniden bakılır. (K-141)
- **FR-115** Birden çok soru cevapsızsa liste gösterilir ve `/fix A1` istenir. Bu liste ve geçersiz numara açıklaması günlük haktan düşmez. (K-142)
- **FR-116** `/fix` commit'inin başlığı o anki isteği anlatır, PR'ın başlığını değil. (K-145)
- **FR-117** Testler uyarlandığında sonuç yorumunda testlerin değişmediğini ya da geçmediğini söyleyen eski cümle kalmaz. (K-146)
- **FR-118** Uyarlanan testin adı artık doğru değilse program adı değiştirir; yorumda eski ve yeni ad yazar. (K-147)
- **FR-119** İstekteki tutarlar değişiklikte yanlış birimle yazılmışsa (ör. 150,00 için `150_000` kuruş) değişiklik PR'a eklenmez. (K-148, K-149, K-150)
- **FR-120** Sonuç yorumunda her tutarın koddaki karşılığı ya da kontrol edilemediği yazar. (K-151, K-152)
- **FR-79** Her `/fix` sonucu, revert commit'iyle geri alınabilir. (K-94)
- **FR-121** `/undo` tek başına, FixCrew'un bu PR'daki değişikliklerini sabit numaralarla listeler ve hiçbir şey değiştirmez. (K-153)
- **FR-122** `/undo 1` değişikliği, `/undo 1 kod` ve `/undo 1 test` yalnızca o kısmı geri alır. Anlaşılmayan yorumda tahmin edilmez, liste gösterilir. (K-153, K-154)
- **FR-123** Geri almadan önce bütün testler çalışır. Yeni bozulan test varsa ya da testler çalışamazsa hiçbir şey eklenmez, `/undo onayla` beklenir. (K-155)
- **FR-124** Onay yalnızca son sonuç için ve PR'a yeni commit gelmediyse geçerlidir; gösterilen değişikliğin aynısı eklenir. (K-155)
- **FR-125** Aynı satırlar sonradan değiştiyse engel olan commit'ler yorumda yazılır, ajanlar yalnızca o satırları birleştirir. Başka bir test bozulursa ya da 3 denemede sonuç çıkmazsa hiçbir şey eklenmez. (K-156)
- **FR-80** Çakışma çözümü testlerden geçerse PR'ın dalına eklenir; taraflar çelişiyorsa kullanıcıya sorulur. (K-95)

- **FR-85** `fixcrew doctor` kurulumu yalnızca okuyarak denetler; her sorun için çözüm yazar. (K-102)
- **FR-86** `fixcrew init` yapacaklarını gösterip onay alır, dosyaları PR ile ekler, yeniden çalıştırılabilir. Yetkinin yetmediği adımları repo yöneticisi için listeler. (K-102, K-106)

### 3.13 Uygulama (henüz kodlanmadı)
- **FR-81** Panel yüklenebilir, kendi penceresinde açılır ve seçilen repolardaki değişiklikler için bildirim gösterir. (K-97, K-99, K-100)
- **FR-82** Düğmeler işi kullanıcının adına yazılan GitHub yorumuyla başlatır. (K-98)
- **FR-83** Uygulamadaki temel işlerin hepsi uygulama olmadan da GitHub'da yapılabilir. (K-97)
- **FR-84** Uygulama birleştirme yapmaz, yalnızca GitHub'daki sayfayı açar. (K-101)

## 4. Fonksiyonel olmayan gereksinimler

### 4.1 Güvenlik
- **NFR-01** Testler ağ erişimi olmayan, root olmayan, bellek/işlemci/süre sınırı bulunan ve Docker soketi görmeyen kutuda çalışır. (K-14)
- **NFR-02** Bağımlılıklar testten önce, ağ erişimi olan ama hiçbir anahtar görmeyen ayrı bir adımda kurulur. (K-14)
- **NFR-03** API anahtarları ve GitHub token'ı kutuya, modele, yorumlara veya loglara girmez. (K-14)
- **NFR-04** Issue, yorum ve repo içeriği güvenilmeyen veri sayılır. İçlerindeki talimatlar yetki, limit veya dosya kurallarını değiştiremez. (K-05, K-15)
- **NFR-05** Action yalnızca gereken GitHub izinlerini ister. (K-05)
- **NFR-06** Ayarlar varsayılan daldan okunur. (K-15)

### 4.2 Kalite
- **NFR-07** Çekirdek paket GitHub olmadan, sahte bir bağdaştırıcıyla test edilebilir. (K-01)
- **NFR-08** Akış kuralları gerçek model çağrısı olmadan test edilir. (K-09)
- **NFR-09** Her çalışma adım, süre, token ve sonuç içeren bir kayıt üretir. (K-11, K-23)
- **NFR-10** Kurulum bir workflow dosyası ve bir zorunlu anahtarla yapılabilir. (K-02, K-13)
- **NFR-11** Lisans MIT, README İngilizcedir. (K-22, K-23)
- **NFR-12** Çekirdek Python 3.12 ile, pip ve venv kullanılarak geliştirilir. (K-36)
- **NFR-13** Testler sahte modelle, ağ ve API anahtarı olmadan çalışır. (K-34)

## 5. Ayarlar (`.fixcrew.yml`)

```yaml
allow_private: false
require_plan_approval: false
max_attempts: 3            # sayı veya unlimited
max_tokens_per_run: 500000
max_minutes_per_run: 30
max_fixes_per_day: 10
max_fix_questions_per_day: 50   # soruyla biten /fix çalışmaları
max_questions_per_day: 30
max_questions_per_user_per_day: 5
ask_permission: read       # read veya write
unproven_fix: report       # report veya draft_pr
max_files: 5
max_changed_lines: 200
protected_paths: []
test_runner: auto          # auto, pytest, jest veya vitest
models: {}                 # ör. {expert: [gemini/gemini-4-hydrogen]}
```

Anahtarlar bu dosyaya yazılmaz; GitHub Secrets'ta `NVIDIA_API_KEY` (zorunlu) ve `GEMINI_API_KEY` (önerilen) olarak tutulur.

## 6. Ölçüm (K-23, K-30)

- **OL-01** Kendi setimiz: farklı türlerde 20 Python hatası. Her birinde issue metni ve ajanlardan gizlenen bir doğrulama testi bulunur.
- **OL-02** SWE-bench'ten önceden seçilip sabitlenen 20 görev. Sonuç "SWE-bench skoru" diye değil, alt küme sonucu olarak sunulur.
- **OL-03** Tek ajan, aynı görevlerde aynı modeller ve aynı token/süre limitiyle çalıştırılır.
- **OL-04** Çözme oranı, süre, token, maliyet ve hatalı "çözdüm" sayısı raporlanır. Çok ajan daha kötü çıkarsa da yayımlanır.

## 7. v1.0 kabul ölçütleri

1. Örnek bir repoda etiketten PR'a kadar akış insan müdahalesi olmadan tamamlanır.
2. Yazma yetkisi olmayan kişi hiçbir model çağrısı başlatamaz.
3. Kutudaki test internete çıkamaz ve hiçbir anahtarı okuyamaz.
4. Yasak dosyaya, mevcut teste veya boyut sınırına takılan yama reddedilir.
5. Kötü niyetli talimat içeren örnek issue'lar kuralları aşamaz.
6. Limit dolunca çalışma durur ve bulgu raporu yazılır.
7. `/ask` cevabındaki bütün kod bağlantıları gerçek satırlara gider.
8. Bölüm 6'daki ölçümler yapılmış ve README'de yayımlanmıştır.

## 8. Yol haritası

| Sürüm | İçerik | Kararlar |
|---|---|---|
| v1.0 | Python, düzeltme akışı, RAG ile `/ask`, komut satırı, ölçüm | K-32, K-33, K-37 ve Bölüm 3.1-3.8 |
| v1.1 | JavaScript ve TypeScript (Jest/Vitest) | K-18 |
| v2.0 | Her oturumda alınan izinle mevcut testleri değiştirme; PR inceleme; sohbetli yerel web paneli | K-17, K-20, K-22, K-38, K-39, K-40 |
| v2.1 | Sağlamlık, `/fix`, uygulama, yazılımcı dili ve büyük repo denemesi (bu sırayla) | K-72 ile K-101 |
| Sonrası | GitHub App ve GitHub eklentisi | K-01, K-90 |

### v1.0 adımları (K-34, K-35)

1. İskelet, ayarlar ve değişiklik kuralları
2. LangGraph akışı, sahte ajanlarla
3. Docker kutusu ve pytest çalıştırma
4. Gemini ve NIM bağlantısı, gerçek ajanlar, statik analiz
5. RAG ve soru-cevap
6. GitHub bağdaştırıcısı ve Action
7. Ölçüm ve yayın

## 9. Riskler ve kodlamadan önce doğrulanacaklar

- Public repoda okuma erişimi herkeste vardır, yani GitHub hesabı olan herkes soru sorup günlük 30 hakkı ve sahibinin API kotasını tüketebilir. Kişi başına 5 soru sınırı bunu azaltır ama birden fazla hesabı engellemez. README bunu ve `ask_permission: write` seçeneğini belirtecek. (K-24)
- GitHub Actions'ın PR açabilmesi için repo ayarından izin verilmesi gerekebilir. Action'ın kendi token'ıyla açılan PR'lar diğer workflow'ları kendiliğinden başlatmayabilir. Güncel davranış doğrulanıp README'ye yazılacak.
- Ücretsiz Gemini ve NIM hız limitleri çalışmayı yavaşlatabilir. Bekleme ve yeniden deneme süre limitine dahildir.
- NVIDIA'nın ücretsiz erişimi prototip, araştırma, geliştirme ve test içindir; gönderilen içerik kaydedilebilir ve modeller listeden kaldırılabilir. Zorunlu servis olduğu için README bunu öne çıkaracak. (K-13)
- Seçilen modellerin ücretsiz uçları ve Gemini'nin günlük limiti kendi anahtarımızla 4. adımda sınanacak. Nemotron Embed'in kod aramadaki başarısı ölçülecek. (K-45)
- Bazı repoların testleri internet veya ek servis ister. v1 bunları desteklemez ve nedenini raporlar. (K-14)
- FixCrew adının marka uygunluğu araştırılmadı; yalnızca PyPI, Marketplace ve GitHub'da ad araması yapıldı.
