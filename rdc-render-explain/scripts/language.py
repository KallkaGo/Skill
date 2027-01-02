"""Language of generated report text, scoped to the current analysis."""
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar

current = ContextVar("report_language", default="en")


@contextmanager
def report_language(lang):
    token = current.set(lang)
    try:
        yield
    finally:
        current.reset(token)


def tr(en: str, zh: str) -> str:
    return zh if current.get() == "zh" else en


class Labels(Mapping):
    """Keep evidence keys stable and select labels at lookup, not import time."""

    def __init__(self, pairs):
        self.pairs = pairs

    def __getitem__(self, key):
        return tr(*self.pairs[key])

    def __iter__(self):
        return iter(self.pairs)

    def __len__(self):
        return len(self.pairs)
