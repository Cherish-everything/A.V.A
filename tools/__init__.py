# tools/__init__.py
from .briefing import generate_image
from .gcal import get_agenda_for_date
from .ava_telegram import push_briefing_to_telegram, start_telegram
import importlib
import pkgutil

def load_all_tools():
    """Imports every file in tools/ (skipping names that start with _). Importing runs the @tool decorators."""
    for m in pkgutil.iter_modules(__path__):
        print(f"Loaded tool module: {m.name}")
        if not m.name.startswith("_"):
            importlib.import_module(f"{__name__}.{m.name}")
    