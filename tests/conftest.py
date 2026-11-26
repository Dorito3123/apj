"""Тестовые PDF не хранятся в репозитории: перед тестами генерируем недостающие."""

import importlib.util
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, FIXTURES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pytest_configure(config) -> None:
    if not (FIXTURES / "test_document.pdf").exists():
        _load("make_test_pdf").build()
    hard = None
    if not (FIXTURES / "test_scan.pdf").exists():
        hard = hard or _load("make_hard_pdfs")
        hard.make_scan()
    if not (FIXTURES / "test_long_table.pdf").exists():
        hard = hard or _load("make_hard_pdfs")
        hard.make_long_table()
