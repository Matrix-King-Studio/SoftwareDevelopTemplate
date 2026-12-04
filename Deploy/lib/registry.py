"""Load the optional deployment modules that are present in this repository."""

import importlib
import pkgutil
from pathlib import Path

LIB = Path(__file__).resolve().parent
TARGET_ORDER = ("static", "docker", "cos", "oss")
SERVICE_ORDER = ("mysql", "redis")


def _discover(package, order):
    found = {}
    directory = LIB / package
    for info in sorted(pkgutil.iter_modules([str(directory)]), key=lambda item: item.name):
        if info.name.startswith("_"):
            continue
        plugin = importlib.import_module(f"{__package__}.{package}.{info.name}").PLUGIN
        found[plugin.name] = plugin
    ranked = sorted(found, key=lambda name: (order.index(name) if name in order else len(order)))
    return {name: found[name] for name in ranked}


TARGETS = _discover("targets", TARGET_ORDER)
SERVICES = _discover("services", SERVICE_ORDER)
MINIPROGRAM = (
    importlib.import_module(f"{__package__}.miniprogram").PLUGIN
    if (LIB / "miniprogram.py").is_file()
    else None
)


def plugins():
    found = [*TARGETS.values(), *SERVICES.values()]
    if MINIPROGRAM:
        found.append(MINIPROGRAM)
    return found
