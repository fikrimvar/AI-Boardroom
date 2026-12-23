"""Default entry point for AI-Boardroom: launches modern Web/pywebview UI (--qt for legacy PyQt6)."""
import sys


def main():
    args = list(sys.argv[1:])
    if "--qt" in args:
        from .main import main as qt_main
        qt_main()
        return
    from .web.__main__ import main as web_main
    raise SystemExit(web_main(args))


if __name__ == "__main__":
    main()
