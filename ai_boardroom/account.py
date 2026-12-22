"""Read-only OpenRouter quota and balance queries, independent of Qt."""
from datetime import datetime
from decimal import Decimal
import math


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def fetch_account(api_key, management_key=""):
    import requests
    result = {}
    for name, endpoint, key in (("quota", "key", api_key), ("credits", "credits", management_key or api_key)):
        if not key:
            result[name + "_error"] = "Anahtar girilmedi"
            continue
        try:
            response = requests.get("https://openrouter.ai/api/v1/" + endpoint,
                                    headers={"Authorization": "Bearer " + key}, timeout=10)
            if response.status_code != 200:
                result[name + "_error"] = ("Bakiye için yönetim anahtarı gerekli (HTTP 403)" if name == "credits" and response.status_code == 403
                                           else f"Sorgu başarısız (HTTP {response.status_code})")
                continue
            data = response.json().get("data", {})
            if name == "quota":
                quota = data.get("free_model_daily_requests") or {}
                if all(number(quota.get(k)) for k in ("used", "limit", "remaining")):
                    result["quota"] = {k: quota[k] for k in ("used", "limit", "remaining")}
                else:
                    result["quota_error"] = "Günlük sayaç API tarafından bildirilmedi"
                if number(data.get("limit_remaining")):
                    result["key_remaining"] = data["limit_remaining"]
            else:
                values = [data.get("total_credits"), data.get("total_usage")]
                if all(number(v) for v in values):
                    result["credit_remaining"] = str(Decimal(str(values[0])) - Decimal(str(values[1])))
                else:
                    result["credits_error"] = "Kredi bakiyesi API tarafından bildirilmedi"
        except Exception:
            # No raw response, exception, request headers or credentials in UI/logs.
            result[name + "_error"] = "Bağlantı kurulamadı; değer bilinmiyor"
    result["checked_at"] = datetime.now().astimezone().strftime("%d.%m.%Y %H:%M:%S %z")
    result["credit_source"] = "Yönetim anahtarının hesabı" if management_key else "Seçilen anahtarın hesabı"
    return result
