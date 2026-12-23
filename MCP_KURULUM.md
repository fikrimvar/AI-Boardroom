# AI-Boardroom v2.2.0 — MCP Kurulum ve Bağlantı Kılavuzu

AI-Boardroom MCP sunucusu resmî Python `mcp` SDK'sı (`>=2.4.0,<3`) ile yerel **`stdio`** taşıması üzerinden çalışır. `stdout` yalnızca JSON-RPC 2.0 protokol çerçevelerine ayrılır; tüm günlükler `stderr`'e yazılır.

## 1. Sunucuyu Doğrudan Çalıştırma

```powershell
.\.venv\Scripts\python.exe -m ai_boardroom.mcp_server --workspace-dir <proje-dizini>
```

> İsteğe bağlı `--sessions-dir <dizin>` parametresiyle oturum kayıt kökü değiştirilebilir.

## 2. Codex İçerisinden Bağlantı (Kullanım 1)

```powershell
codex mcp add ai-boardroom -- <repo-yolu>\.venv\Scripts\python.exe -m ai_boardroom.mcp_server
```

Eşdeğer `config.toml` kaydı:

```toml
[mcp_servers.ai-boardroom]
command = "<repo-yolu>/.venv/Scripts/python.exe"
args = ["-m", "ai_boardroom.mcp_server"]
```

## 3. Antigravity İçerisinden Bağlantı (Kullanım 2)

```powershell
agy mcp add ai-boardroom <repo-yolu>\.venv\Scripts\python.exe -m ai_boardroom.mcp_server
```

Eşdeğer `mcp_config.json` kaydı:

```json
{
  "mcpServers": {
    "ai-boardroom": {
      "command": "<repo-yolu>/.venv/Scripts/python.exe",
      "args": ["-m", "ai_boardroom.mcp_server"]
    }
  }
}
```

## 4. Temel Güvenlik ve Onay İlkeleri

- Otomatik model/sağlayıcı değişimi (`allow_fallback`) ve ücretli API çağrısı (`allow_paid`) varsayılan olarak **kapalıdır**.
- `boardroom_request_plan` yalnızca başkanın plan üretmesine izin verir; planın kabulü, revizyonu veya kodlama devri `boardroom_plan_decision` ile ayrı yapılır.
- `boardroom_plan_decision(action="handoff")` doğrudan kodlama başlatmaz; yalnızca doğrulanmış `plan_digest` ve kapsam paketi döndürür. Kodlama başlatmak için aktif ajanın kullanıcıdan açık onay alması zorunludur.
- Yerel CLI alt süreçlerinden (`AI_BOARDROOM_NO_NESTED_MCP=1`) iç içe AI-Boardroom oturumu başlatılması engellenir.
