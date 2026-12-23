# AI-Boardroom v2.3.0 — MCP Kurulum ve Bağlantı Kılavuzu

AI-Boardroom MCP sunucusu resmî Python `mcp` SDK’sı (`>=2.4.0,<3`) ile yerel **`stdio`** taşıması üzerinden çalışır. `stdout` yalnızca JSON-RPC 2.0 protokol çerçevelerine ayrılır; tüm tanı ve günlük çıktıları `stderr`’e yazılır.

Sunucu **17 araç**, **3 gizlilik filtreli kaynak** ve **2 istem** sunar; masaüstü arayüzüyle aynı `CliSession` ve `DiscussionEngine` çekirdeğini paylaşır.

---

## 1. Ön Koşul

Önce [README.md](README.md) içindeki Python `.venv` kurulumunu tamamlayın. Sunucuyu doğrudan test etmek için proje kök dizininde:

```powershell
.\.venv\Scripts\python.exe -m ai_boardroom.mcp_server --workspace-dir .
```

> **Başka bir çalışma dizininden başlatma notu:** MCP istemciniz sunucuyu proje kökünden farklı bir dizinde başlatıyorsa `PYTHONPATH` ortam değişkenine AI-Boardroom repo kökünü ekleyin veya `cwd` olarak repo kökünü verin; hedef çalışma alanı `--workspace-dir <hedef-proje>` parametresiyle bağımsız seçilebilir. İsteğe bağlı `--sessions-dir <dizin>` parametresiyle oturum kayıt kökü değiştirilebilir.

---

## 2. Codex İçerisinden Bağlantı

```powershell
codex mcp add ai-boardroom -- <repo-yolu>\.venv\Scripts\python.exe -m ai_boardroom.mcp_server --workspace-dir .
```

Eşdeğer `config.toml` kaydı:

```toml
[mcp_servers.ai-boardroom]
command = "<repo-yolu>/.venv/Scripts/python.exe"
args = ["-m", "ai_boardroom.mcp_server", "--workspace-dir", "."]
env = { PYTHONPATH = "<repo-yolu>" }
```

Bağlantı doğrulaması: `codex mcp list` çıktısında `ai-boardroom` kaydının göründüğünü doğrulayın.

---

## 3. Antigravity İçerisinden Bağlantı

```powershell
agy mcp add ai-boardroom <repo-yolu>\.venv\Scripts\python.exe -m ai_boardroom.mcp_server --workspace-dir .
```

Eşdeğer `mcp_config.json` kaydı:

```json
{
  "mcpServers": {
    "ai-boardroom": {
      "command": "<repo-yolu>/.venv/Scripts/python.exe",
      "args": ["-m", "ai_boardroom.mcp_server", "--workspace-dir", "."],
      "env": {
        "PYTHONPATH": "<repo-yolu>"
      }
    }
  }
}
```

---

## 4. Temel Güvenlik ve Onay İlkeleri

- Otomatik model/sağlayıcı değişimi (`allow_fallback`) ve ücretli API çağrısı (`allow_paid`) varsayılan olarak **kapalıdır**.
- Tüm katılımcılar ve Başkan yerel CLI ajanlarından (`codex` / `antigravity`) veya harici istemciden seçildiğinde **OpenRouter API anahtarı gerekmez**.
- `boardroom_request_plan` yalnızca Başkan’ın plan üretmesine izin verir; planın kabulü, revizyonu veya kodlama devri `boardroom_plan_decision` ile ayrı yapılır.
- `boardroom_plan_decision(action="handoff")` kendiliğinden kodlama başlatmaz; yalnızca SHA-256 doğrulamalı `plan_digest` ve kapsam paketi döndürür. Kodlama başlatmak için aktif ajanın kullanıcıdan açık onay alması zorunludur.
- Yerel CLI alt süreçlerinden (`AI_BOARDROOM_NO_NESTED_MCP=1`) iç içe AI-Boardroom MCP oturumu başlatılması engellenir.

---

## 5. Sık Karşılaşılan Sorunlar

- **`ModuleNotFoundError: No module named 'ai_boardroom'`:** İstemci `python.exe`’yi başka bir klasörden başlatıyor olabilir. Yukarıdaki `env = { PYTHONPATH = "<repo-yolu>" }` ayarını ekleyin.
- **CLI ajanı bulunamadı / salt okunur doğrulanamadı:** İlgili CLI’nin `PATH` üzerinde olduğunu ve oturumunun açık olduğunu doğrulayın (`codex login status` / `agy models`). Salt okunur çalışma doğrulanamayan CLI ajanı fail-closed ilkesiyle çalıştırılmaz.
- **Yüksek düşünme seviyesinde uzun süren çağrılar:** `v2.3.0` ile varsayılan CLI zaman aşımı düşünme seviyesine göre ölçeklenir (`high: 420 sn`, `xhigh/max: 600 sn`) ve canlı akış sürerken `+120 sn` ek süre tanınır.
