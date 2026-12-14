"""Valuation models as plugins.

Every model takes the same point-in-time input bundle (``Inputs``: what was filed and traded by one day) and returns
a ``Result``: a value per share or an implied figure, the assumptions behind it, the lease view and its checks.
Models register themselves like company plugins::

    @register_model
    class MyModel:
        name = "my_model"
        label = "My model"

        def run(self, inputs: Inputs, view: str = "rent", **params) -> Result: ...

The lease views (``VIEWS``) are the same as in ``analysis.quality``: ``rent`` keeps rent as an operating cost and
counts financial debt only; ``lease`` counts lease liabilities as debt and adds the after-tax interest part of rent
back to the cash flow.
"""

from __future__ import annotations

from typing import Protocol

from .inputs import Inputs, Result

VIEWS = ("rent", "lease")
VIEW_LABELS = {"rent": "rent in cash flow", "lease": "lease-adjusted"}


class ValuationModel(Protocol):
    name: str
    label: str

    def run(self, inputs: Inputs, view: str = "rent", **params) -> Result: ...


_MODELS: dict[str, type] = {}


def register_model(cls: type) -> type:
    """Class decorator: make a model available to ``get_model`` and the API by its ``name``."""
    if not getattr(cls, "name", ""):
        raise ValueError(f"{cls.__name__} has no name")
    _MODELS[cls.name] = cls
    return cls


def get_model(name: str) -> ValuationModel:
    _load()
    if name not in _MODELS:
        raise KeyError(f"no valuation model {name!r} (known: {', '.join(sorted(_MODELS))})")
    return _MODELS[name]()


def list_models() -> list[dict[str, str]]:
    _load()
    return [{"name": name, "label": cls.label} for name, cls in sorted(_MODELS.items())]


def _load() -> None:
    from . import reverse_dcf  # noqa: F401  (registers itself)


__all__ = ["VIEWS", "VIEW_LABELS", "Inputs", "Result", "ValuationModel", "get_model", "list_models", "register_model"]
