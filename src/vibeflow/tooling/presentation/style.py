"""Renderer-neutral system colour palette."""
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class StyleColors:
    fill: str
    stroke: str
    text: str
    extra: str = ""


SYSTEM_STYLE_COLORS: Mapping[str, StyleColors] = {
    "defaultNode": StyleColors(fill="#ECECFF", stroke="#9370DB", text="#333333"),
    "healthError": StyleColors(fill="#fee2e2", stroke="#dc2626", text="#7f1d1d"),
    "healthWarning": StyleColors(fill="#fef3c7", stroke="#d97706", text="#78350f"),
    "externalDependency": StyleColors(fill="#e0f2fe", stroke="#0284c7", text="#0c4a6e"),
    "nodesetNode": StyleColors(fill="#ede9fe", stroke="#7c3aed", text="#3b0764"),
    "loopNode": StyleColors(fill="#f0fdfa", stroke="#0f766e", text="#134e4a"),
    "baseLibResource": StyleColors(fill="#ecfdf5", stroke="#059669", text="#064e3b"),
    "pluginResource": StyleColors(fill="#eff6ff", stroke="#2563eb", text="#1e3a8a"),
    "plannedResource": StyleColors(fill="#fef08a", stroke="#ca8a04", text="#713f12"),
}

WORKFLOW_OPERATION_STYLES = {
    "invoke_sync": {"fill":"#ecfccb", "stroke":"#4d7c0f", "text":"#1a2e05"},
    "call": {"shape": "notch-rect", "fill": "#fef3c7", "stroke": "#b7791f", "text": "#713f12"},
    "kill": {"shape": "notch-rect", "fill": "#ffe4e6", "stroke": "#be123c", "text": "#881337"},
    "receive": {"shape": "notch-rect", "fill": "#1e3a8a", "stroke": "#172554", "text": "#ffffff"},
    "send": {"shape": "notch-rect", "fill": "#e0f2fe", "stroke": "#0284c7", "text": "#0c4a6e"},
    "wait": {"shape": "notch-rect", "fill": "#e2e8f0", "stroke": "#475569", "text": "#1e293b"},
    "multiple": {"shape": "notch-rect", "fill": "#ccfbf1", "stroke": "#0f766e", "text": "#134e4a"},
}
