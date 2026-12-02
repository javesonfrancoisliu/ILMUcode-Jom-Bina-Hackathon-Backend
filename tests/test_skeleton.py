import importlib
import sys


def test_python_version_and_app_package() -> None:
    assert sys.version_info >= (3, 12)
    module = importlib.import_module("app")
    assert module.__name__ == "app"
