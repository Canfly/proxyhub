"""Точка входа для собранного приложения (PyInstaller)."""
import sys

from app.cli import main

if __name__ == "__main__":
    sys.exit(main())
