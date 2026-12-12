"""Content-keyed syntax reuse, independent of ownership and review policy."""

import ast
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache


_development = ContextVar("vibeflow_python_development", default=None)


def cached_analysis(function, *args, limit):
    """Only cache source-derived data, never Rule or plugin results."""
    active_caches = _development.get()
    caches = active_caches() if active_caches is not None else None
    if caches is None:
        return function(*args)
    if function not in caches:
        caches[function] = lru_cache(maxsize=limit)(function)
    return caches[function](*args)


def _parse(path, text):
    return ast.parse(text, filename=path)


@contextmanager
def development_session():
    """Reuse syntax and symbol facts across sequential checks in this context."""
    caches = {}
    # Copied contexts must see the session end, even if they run much later.
    token = _development.set(lambda: caches)
    try:
        yield
    finally:
        _development.reset(token)
        caches = None


def parse_python_source(path, text, cache=None):
    key = str(path), text
    if cache is not None and key in cache:
        value = cache[key]
        if isinstance(value, tuple):
            raise SyntaxError(*value)
        return value
    try:
        tree = cached_analysis(_parse, *key, limit=256)
    except SyntaxError as error:
        if cache is not None:
            cache[key] = error.args
        raise
    if cache is not None:
        cache[key] = tree
    return tree
