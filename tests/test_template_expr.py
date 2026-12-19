from __future__ import annotations

import pytest

from psautomater.exceptions import TemplateRenderError
from psautomater.services.template_expr import render_template


def test_render_template_fast_path_and_escaped_braces() -> None:
    """Verify templates without placeholders or with escaped braces work even with empty rows."""
    assert render_template("", {}) == ""
    assert render_template("plain text", {}) == "plain text"
    assert render_template("{{literal}}", {}) == "{literal}"


def test_render_template_interpolates_columns_methods_and_none_values() -> None:
    """Verify column lookup, safe string methods, numeric formatting, and None handling."""
    row = {"first": "  ada ", "last": "lovelace", "badge": 42, "middle": None}
    rendered = render_template(
        "{{ID-{badge:04d}}}: {first.strip().title()} [{middle}] {last.upper()}",
        row,
    )
    assert rendered == "{ID-0042}: Ada [] LOVELACE"


def test_render_template_handles_special_column_names_and_aliasing() -> None:
    """Verify spaces, punctuation, longest-prefix matching, and alias deduplication."""
    row = {
        "Name": "Short",
        "Name Full": "Ada Lovelace",
        "a-b": "dash",
        "a b": "space",
        "---": "symbols",
        "col_a_b": "collision",
    }
    assert (
        render_template("{Name} / {Name Full.upper()}", row) == "Short / ADA LOVELACE"
    )
    assert (
        render_template("{a-b}|{a b}|{---}|{col_a_b}", row)
        == "dash|space|symbols|collision"
    )


def test_render_template_supports_subscripts_unary_and_conversions() -> None:
    """Verify slicing, unary operators, and `!s`, `!r`, `!a` conversions."""
    row = {"word": "café", "num": 5}
    assert render_template("{word[0:3]} {-num} {+num}", row) == "caf -5 5"
    assert (
        render_template("{word!s} {word!r} {word!a}", row) == "café 'café' 'caf\\xe9'"
    )


def test_render_template_rejects_unsafe_expressions_and_bad_syntax() -> None:
    """Verify unsafe AST nodes, private attributes, builtins, and malformed specs raise."""
    row = {"name": "Grace", "items": ["a"]}
    bad_templates = [
        "Hello {unknown_col}",
        "Unclosed {name",
        "Empty {}",
        "Blank {   }",
        "{name.__class__}",
        "{_secret}",
        "{open('secret.txt')}",
        "{len(name)}",
        "{name + 'x'}",
        "{items[0]()}",
        "{name!x}",
        "{name:invalid_spec_here_d}",
        "{items[99]}",
    ]
    for tpl in bad_templates:
        with pytest.raises(TemplateRenderError):
            render_template(tpl, row)


def test_render_template_space_column_without_row_or_missing_column_gives_clear_error() -> (
    None
):
    """Verify space-containing `{Column Name}` errors never leak AST `invalid syntax`."""
    with pytest.raises(TemplateRenderError) as no_row_exc:
        render_template("{Student Name}", {})
    msg_no_row = str(no_row_exc.value)
    assert "invalid syntax" not in msg_no_row.lower()
    assert "<unknown>" not in msg_no_row
    assert "Student Name" in msg_no_row

    with pytest.raises(TemplateRenderError) as missing_col_exc:
        render_template("{Student Name}", {"ID Number": "1001"})
    msg_missing = str(missing_col_exc.value)
    assert "invalid syntax" not in msg_missing.lower()
    assert "<unknown>" not in msg_missing
    assert "Student Name" in msg_missing
    assert "ID Number" in msg_missing
