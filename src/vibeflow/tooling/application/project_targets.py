"""Dispatch to Application components for the selected project Target."""
from importlib import import_module

def target_application(target, component):
    return import_module(f"{__package__}.{target}.{component}")


def preparation_adapter(target):
    component = "project.preparation" if target == "python" else "preparation"
    return target_application(target, component)
