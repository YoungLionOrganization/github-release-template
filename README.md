# YoungLion GitHub Releases — GitHub şablonu

Bu şablon küçük bir CMake/C++ uygulamasıyla CI, paket üretimi ve GitHub Release akışını çalıştırır. Projene uyarlarken `src/` ve CMake örneğini kendi kaynaklarınla, `.github/workflows/platform-build.yml` içindeki komutları da projenin kurulum, build, test ve paketleme adımlarıyla değiştir.

| Workflow | Çalıştığı an | Sonuç |
| --- | --- | --- |
| CI | Push, PR veya elle | Metadata kontrolü ve hedef başına test |
| Build Release Artifacts | Elle, release branch üzerinde | Kaynak ZIP, platform ZIP'leri ve SHA-256 manifesti |
| Publish Release | Elle, `validate` veya `publish` | Doğrulama veya taslak üzerinden yayın |
| Platform build | CI ve paket derlemesinden çağrılır | Aynı platform matrisi ve test komutları |

Başlangıç matrisi Windows, Linux ve macOS için x64 ve ARM64 içerir. Uygulamana uygun ek hedefler ve paket biçimleri için hem matrisi hem `releases/assets.json` dosyasını güncelle. İmzalama ve mağaza dağıtımı için projenin kendi paketleme adımlarını ekle.

## Kurulum

1. Arşivdeki dosyaları, gizli `.github/` klasörü dahil, yeni reponun köküne koy. Örnek paketi kendi proje adın, lisansın ve kaynaklarınla uyumlu hale getir.
2. `releases/release.json` içindeki `branch`, `name`, sürüm, etiket, başlık ve `publishers` alanlarını ayarla. İlk yayın öncesinde yayın yapacak GitHub kullanıcılarını `publishers` listesine ekle. Notların yolu `releases/notes/<tag>.md` biçimindedir.
3. GitHub **Settings → Environments** altında `release` ortamını oluştur. Kendi repo ve planının desteklediği deployment branch ve reviewer kurallarını tanımla. Workflow ve release metadata değişiklikleri için release branch erişimini yönet.
4. Dosyaları push et. **CI** son commit'te geçtikten sonra **Build Release Artifacts** çalıştır. Başarılı çalıştırmanın URL'sindeki sayısal run ID'yi al.
5. Aynı branch'te **Publish Release** workflow'unda ID'yi girip önce `validate` çalıştır. Yayını başlatmak istediğinde aynı ID ile `publish` çalıştır ve varsa environment onayını ver.

Yeni commit geldiğinde yeni CI ile yeni Build Release Artifacts çalıştır. Başarısız yayın bir taslak bıraktıysa GitHub Releases ekranında taslağı ve etiketi incele. Yalnızca o girişime ait taslağı kaldırdıktan ve etiket çakışmasını giderdikten sonra yeniden dene. Yayınlanmış sürümleri yeni bir sürümle takip et.

## GitHub'da şablon olarak sunma

Bu dosyaları örneğin `YoungLionOrganization/github-release-template` adlı ayrı repoya push et. **Settings → General → Template repository** kutusunu seç. Yeni projelerde **Use this template** düğmesini kullan. Organizasyonun genel erişime açmasını istiyorsan repo görünürlüğünü Public seç.

Mevcut repolar için ilgili dosyaları repo içine alıp proje komutlarına uyarla. Bir organizasyonun Actions ekranında tekil workflow başlangıçları sunmak için organizasyonun `.github` reposunda `workflow-templates/` kullanılabilir. Bu yöntem release metadata ve betik dosyalarını ayrıca eklemeyi gerektirir.

- [GitHub repo şablonları](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-template-repository)
- [Organizasyon workflow şablonları](https://docs.github.com/en/actions/how-tos/reuse-automations/create-workflow-templates)
- [LeoMiniGames release operatör kılavuzu](https://github.com/YoungLionOrganization/LeoMiniGames/blob/main/docs/GITHUB_RELEASES.md)
