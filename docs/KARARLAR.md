# FixCrew: Proje Kararları

Tarih: 2026-12-24 · Durum: Kararların hepsi (K-01 ile K-40 arası) Esma tarafından onaylandı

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
| K-07 | PR yorumuyla düzeltme | v2'de. |
| K-08 | Ekip | Dedektif, Planlayıcı, Kodcu, Testçi, Eleştirmen. |
| K-09 | Yönetim | LangGraph ile sabit akış ve kurallı geri dönüşler. |
| K-10 | Deneme sayısı | Varsayılan 3; kullanıcı sınırsıza kadar artırabilir. |
| K-11 | Harcama | Token ve süre limiti dolunca her durumda durur. Limitler ayarlanabilir. |
| K-12 | Çözülemezse | Bulgular issue'ya yazılır. |
| K-13 | Modeller | Gemini zorunlu, NVIDIA NIM önerilen ek. NIM varsa Eleştirmen onu kullanır. |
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
