"""Discover separately installed Target FlowKind modules by package namespace."""
from importlib import import_module
from pkgutil import iter_modules


def flow_plugins(package):
    return tuple(import_module(item.name) for item in iter_modules(package.__path__, package.__name__ + ".")
                 if not item.name.rsplit(".", 1)[-1].startswith("_"))
