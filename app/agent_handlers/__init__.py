"""Domain-specific response handlers used by AgentService."""

from importlib import import_module


class Handler:
    """Bind a handler as a method after the shared agent rules finish importing.

    The module and the method name come only from the class declaration.
    Both class-level access and instance overrides keep normal method semantics.
    """

    def __init__(self, module: str):
        self.module = module

    def __set_name__(self, owner, name: str):
        self.name = name

    def __get__(self, instance, owner):
        function = getattr(import_module(f"{__name__}.{self.module}"), self.name)
        return function.__get__(instance, owner)
