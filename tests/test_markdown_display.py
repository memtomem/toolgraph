"""Markdown display helpers: outputs recorded on main before they left policy_impact."""

from __future__ import annotations

import pytest

from toolgraph import policy_impact
from toolgraph.markdown_display import display, fenced_block, visible_controls

BS = chr(92)  # spelled out wherever a literal would otherwise hold a backslash-u


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("policy-gateway::publish_note", r"policy\-gateway::publish\_note"),
        ("a|b<c>\n", r"a\|b&lt;c&gt;" + BS + BS + "n"),
        ("x`y", r"x\`y"),
        ("tab\there", "tab" + BS + BS + "there"),
        ("z" + chr(0x200B) + "w", "z" + BS + BS + "u200bw"),
        ("e" + chr(0x1F600), "e" + chr(0x1F600)),
        ("file:///demo/notes", "file:///demo/notes"),
        (7, "7"),
    ],
)
def test_display(value, shown):
    assert display(value) == shown


def test_visible_controls():
    text = "a" + chr(0x2028) + "b" + chr(0x1B) + "c"
    assert visible_controls(text) == "a" + BS + "u2028b" + BS + "u001bc"


@pytest.mark.parametrize(
    ("payload", "fence"),
    [("plain", 3), ("one ` tick", 3), ("two `` ticks", 3), ("a```b", 4), ("x`````y ``` z", 6)],
)
def test_a_fence_is_longer_than_any_backtick_run_and_never_shorter_than_three(payload, fence):
    assert fenced_block(payload, "yaml") == f"{'`' * fence}yaml\n{payload}\n{'`' * fence}"


def test_policy_impact_keeps_its_names_and_its_json_block():
    assert policy_impact._display is display
    assert policy_impact._visible_controls is visible_controls
    assert policy_impact._json_block({"k": "a```b"}) == '````json\n{\n  "k": "a```b"\n}\n````'
    assert policy_impact._json_block(["x"]) == '```json\n[\n  "x"\n]\n```'
    # Controls are made visible in the JSON block, as before the fence moved.
    assert policy_impact._json_block(chr(0x202E)) == '```json\n"' + BS + 'u202e"\n```'
