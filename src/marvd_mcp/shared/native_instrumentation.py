"""Code-owned SDK import ports for one authenticated v3/v4 dispatch.

Imports elsewhere in the host process are untouched. The shared counter caps
actual Python-to-SDK entry, not an estimate of C++ work inside a single SDK call.
"""

from __future__ import annotations

import importlib
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from .native_call_budget import NativeCallBudget

MODULES = frozenset(
    {"export_api", "import_api", "pattern_api", "fabric_api", "utility_api", "rest_api", "ApiTypes"}
)
_ACTIVE = ContextVar("marvd_authenticated_native_counter", default=None)


class DispatchCounter(NativeCallBudget):
    def __init__(self, limit):
        super().__init__(limit)
        self.blocked = False
        self.before_entry = None

    def debit(self):
        try:
            self.ensure(1)
        except ValueError:
            # Legacy snapshot helpers may catch getter errors and keep reading.
            # Exhaustion must never become a successful incomplete observation.
            self.blocked = True
            raise
        if self.before_entry is not None:
            self.before_entry()
        self.used += 1


@contextmanager
def scope(counter):
    if _ACTIVE.get() is not None:
        raise ValueError("NATIVE_CALL_ACCOUNTING_NESTED_DISPATCH_UNSUPPORTED")
    token = _ACTIVE.set(counter)
    try:
        yield counter
    finally:
        _ACTIVE.reset(token)


def invoke(function, *args, **kwargs):
    counter = _ACTIVE.get()
    if counter is not None:
        counter.debit()
    return function(*args, **kwargs)


class _ModulePort:
    def __init__(self, module, name):
        self._module = module
        self._name = name

    @property
    def __dict__(self):
        # Documentation inventory must see the real callable kinds/descriptors.
        # It does not call these entries; actual calls use __getattr__ below.
        return vars(self._module)

    def __getattr__(self, name):
        value = getattr(self._module, name)
        if not callable(value) or (self._name == "ApiTypes" and isinstance(value, type)):
            return value

        @wraps(value)
        def call(*args, **kwargs):
            return invoke(value, *args, **kwargs)

        return call


def import_module(name, package=None):
    module = importlib.import_module(name, package)
    return _ModulePort(module, name) if _ACTIVE.get() is not None and name in MODULES else module


class ImportPort:
    """Private legacy helper namespace replacement, never a global patch."""

    import_module = staticmethod(import_module)

    def __getattr__(self, name):
        return getattr(importlib, name)


def _descriptor(value, field):
    # Static dictionary inspection never evaluates native properties.
    for cls in type.__getattribute__(type(value), "__mro__"):
        members = type.__getattribute__(cls, "__dict__")
        if field in members:
            return members[field]
    return None


def field_get(value, field):
    descriptor = _descriptor(value, field)
    if descriptor is not None and hasattr(type(descriptor), "__get__"):
        counter = _ACTIVE.get()
        if counter is not None:
            counter.debit()
    return getattr(value, field)


def field_set(value, field, item):
    descriptor = _descriptor(value, field)
    if descriptor is not None and hasattr(type(descriptor), "__set__"):
        counter = _ACTIVE.get()
        if counter is not None:
            counter.debit()
    setattr(value, field, item)
