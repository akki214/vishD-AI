"""Import every module (needs the full requirements installed)."""
import importlib

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("plotly")
pytest.importorskip("sqlalchemy")

MODULES = ["frontend.pages.batch_analyze", "frontend.theme", "frontend.components", "frontend.state",
           "frontend.result_view", "frontend.pages.home", "frontend.pages.analyze",
           "frontend.pages.results", "frontend.pages.history", "frontend.pages.insights",
           "frontend.pages.model_center", "frontend.pages.about", "frontend.pages.settings",
           "frontend.pages.system_status", "frontend.auth", "frontend.pages.user_management",
           "api.main"]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    if name == "api.main":
        pytest.importorskip("fastapi")
    importlib.import_module(name)
