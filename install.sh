#!/usr/bin/env bash
set -euo pipefail

# AI-Boardroom — Sifirdan Kurulum Betigi (macOS / Linux)
# Not: Bu betik macOS/Linux uyumlu olarak hazirlanmistir; canli dogrulama ilgili sistemde yapilmalidir.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"
REQ_FILE="$SCRIPT_DIR/requirements.txt"
SKIP_PIP=0

for arg in "$@"; do
  case "$arg" in
    --skip-pip) SKIP_PIP=1 ;;
    -h|--help)
      echo "Kullanim: ./install.sh [--skip-pip]"
      exit 0
      ;;
  esac
done

echo "=================================================="
echo "  AI-Boardroom — Sifirdan Kurulum (macOS / Linux)"
echo "=================================================="
echo "Calisma dizini: $SCRIPT_DIR"
echo ""

# 1. Python 3.12+ check
PYTHON_BIN=""
for cand in python3.12 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
      PYTHON_BIN="$cand"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "[HATA] Python 3.12 veya uzeri bulunamadi." >&2
  echo "       Lutfen Python 3.12+ kurup tekrar deneyin." >&2
  exit 1
fi

PY_VER="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
echo "[1/5] Python $PY_VER dogrulandi ($PYTHON_BIN)."

# 2. Create or repair .venv idempotently (verifies working Python 3.12+)
VENV_HEALTHY=0
if [ -x "$VENV_DIR/bin/python" ]; then
  if "$VENV_DIR/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
    VENV_HEALTHY=1
  fi
fi

if [ "$VENV_HEALTHY" -eq 0 ]; then
  if [ -d "$VENV_DIR" ]; then
    echo "[2/5] Mevcut .venv bozuk veya Python < 3.12; yeniden olusturuluyor..."
    "$PYTHON_BIN" -m venv --clear "$VENV_DIR"
  else
    echo "[2/5] Proje sanal ortami (.venv) olusturuluyor..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
  fi
  echo "      .venv hazir."
else
  echo "[2/5] Mevcut .venv dogrulandi (Python 3.12+) — korunuyor."
fi

# 3. Install platform-neutral requirements.txt
if [ "$SKIP_PIP" -eq 1 ]; then
  echo "[3/5] Paket kurulumu (--skip-pip) atlandi."
else
  echo "[3/5] Bagimliliklar yukleniyor (requirements.txt)..."
  "$VENV_DIR/bin/python" -m pip install -r "$REQ_FILE"
  echo "      Bagimliliklar hazir."
fi

# 4. Health check
echo "[4/5] Uygulama saglik kontrolu yapiliyor..."
"$VENV_DIR/bin/python" -c "import ai_boardroom, ai_boardroom.web.app; print('OK')"
echo "      Cekirdek ve modern web arayuzu dogrulandi."

# 5. Optional CLI & local LLM read-only check
echo "[5/5] Istege bagli CLI ajanlari ve yerel LLM durumu:"
if command -v codex >/dev/null 2>&1; then
  echo "  [HAZIR] Codex CLI bulundu (oturum kontrolu: codex login status)"
else
  echo "  [YOK]   Codex CLI kurulu degil (istege bagli: npm install -g @openai/codex && codex login)"
fi
if command -v agy >/dev/null 2>&1; then
  echo "  [HAZIR] Antigravity CLI (agy) bulundu"
else
  echo "  [YOK]   Antigravity CLI kurulu degil (istege bagli: https://antigravity.google)"
fi
if command -v ollama >/dev/null 2>&1; then
  echo "  [HAZIR] Ollama bulundu (Ayarlar -> Yerel/Ozel Saglayici ile baglayabilirsiniz)"
else
  echo "  [BILGI] Ollama bulunamadi (yerel LLM icin istege bagli: https://ollama.com)"
fi

echo ""
echo "Kurulum tamamlandi! Baslatmak icin:"
echo "  \"$VENV_DIR/bin/python\" -m ai_boardroom"
