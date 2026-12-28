"""Tiny stand-in for the few maibot_sdk.types names plugin.py imports."""

from enum import Enum


class ToolParamType(Enum):
    STRING = "string"


class ToolParameterInfo:
    def __init__(self, name="", param_type=None, description="", required=True, **kwargs):
        self.name = name
        self.param_type = param_type
        self.description = description
        self.required = required
