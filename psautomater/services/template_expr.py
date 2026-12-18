import ast
import keyword
from collections.abc import Mapping
from string import Formatter

from psautomater.exceptions import TemplateRenderError
from psautomater.models.payload import RowValue

_ALLOWED_AST_NODES = (
    ast.Expression,
    ast.Load,
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Call,
    ast.keyword,
    ast.UnaryOp,
    ast.UAdd,
    ast.USub,
)


def _make_safe_identifier(raw_name: str) -> str:
    """Convert a raw column name into a safe Python identifier for template evaluation.

    Arguments:
        raw_name: The original column name.

    Returns:
        A safe Python identifier.
    """

    chars = [ch if ch.isalnum() else "_" for ch in raw_name]
    cleaned = "".join(chars).strip("_") or "value"
    alias = f"col_{cleaned}"
    if keyword.iskeyword(alias):
        alias = f"{alias}_value"

    return alias


def _build_template_context(
    row: Mapping[str, RowValue | None],
) -> tuple[dict[str, RowValue | None], dict[str, str]]:
    """Build a context dictionary for template evaluation, mapping safe identifiers to row values.

    Arguments:
        row: A mapping of column names to cell values.

    Returns:
        A tuple of (context, aliases), where context is a dictionary of safe identifiers and their
        values, and aliases is a dictionary mapping original column names to their safe identifiers.
    """

    context: dict[str, RowValue | None] = dict(row)
    aliases: dict[str, str] = {}
    used_names = set(context.keys())

    for key, value in row.items():
        alias = _make_safe_identifier(key)
        base_alias = alias
        suffix = 1
        while alias in used_names:
            alias = f"{base_alias}_{suffix}"
            suffix += 1

        used_names.add(alias)
        aliases[key] = alias
        context[alias] = value

    return context, aliases


def _rewrite_field_expression(field_name: str, aliases: Mapping[str, str]) -> str:
    """Rewrite a field expression to use safe identifiers based on the provided aliases.

    Arguments:
        field_name: The original field expression.
        aliases: A mapping of original column names to their safe identifiers.

    Returns:
        The field expression with safe identifiers.
    """

    for key in sorted(aliases, key=len, reverse=True):
        if field_name == key:
            return aliases[key]

        if field_name.startswith(key):
            remainder = field_name[len(key) :]
            if remainder and remainder[0] in ".[(":
                return f"{aliases[key]}{remainder}"

    return field_name


def _validate_template_ast(tree: ast.AST) -> None:
    """Validate that the AST of a template expression only contains allowed nodes.

    Arguments:
        tree: The AST of the template expression.
    """

    for child in ast.walk(tree):
        if not isinstance(child, _ALLOWED_AST_NODES):
            raise TemplateRenderError(
                f"Unsupported template expression element: {type(child).__name__}"
            )

        if isinstance(child, ast.Name) and child.id.startswith("_"):
            raise TemplateRenderError(
                f"Private identifier '{child.id}' is not allowed in templates"
            )

        if isinstance(child, ast.Attribute) and child.attr.startswith("_"):
            raise TemplateRenderError(
                f"Private attribute '{child.attr}' is not allowed in templates"
            )

        if isinstance(child, ast.Call) and not isinstance(
            child.func, (ast.Attribute, ast.Name)
        ):
            raise TemplateRenderError(
                "Only direct attribute and name calls are allowed in templates"
            )


def _clean_row_data(row: Mapping[str, RowValue | None]) -> dict[str, RowValue | None]:
    """Normalize None cell values to empty strings while preserving other types.

    Arguments:
        row: A mapping of column names to cell values.

    Returns:
        A dictionary with the same keys as `row`, but with None values replaced by empty strings.
    """

    return {str(key): ("" if val is None else val) for key, val in row.items()}


def render_template(template: str, row: Mapping[str, RowValue | None]) -> str:
    """Render `{column}` placeholders against `row` using safe AST evaluation."""

    if "{" not in template and "}" not in template:
        return template

    clean_row = _clean_row_data(row)
    context, aliases = _build_template_context(clean_row)
    formatter = Formatter()
    rendered_parts: list[str] = []

    try:
        parsed_segments = list(formatter.parse(template))

    except ValueError as exc:
        raise TemplateRenderError(str(exc)) from exc

    for literal_text, field_name, format_spec, conversion in parsed_segments:
        rendered_parts.append(literal_text)
        if field_name is None:
            continue

        field_expr = field_name.strip()
        if not field_expr:
            raise TemplateRenderError(
                "Empty '{}' placeholder is not allowed; specify a column name."
            )
        if not clean_row:
            raise TemplateRenderError(
                f"Cannot resolve '{{{field_expr}}}': no spreadsheet row data is connected to this node."
            )

        try:
            expr_text = _rewrite_field_expression(field_expr, aliases)
            expr = ast.parse(expr_text, mode="eval")
            _validate_template_ast(expr)
            evaluated = eval(  # pylint: disable=eval-used
                compile(expr, "<template>", "eval"),
                {"__builtins__": {}},
                context,
            )

        except TemplateRenderError:
            raise

        except SyntaxError as exc:
            available = ", ".join(clean_row.keys())
            raise TemplateRenderError(
                f"Column or expression '{{{field_expr}}}' could not be resolved "
                f"(available columns: {available})."
            ) from exc

        except NameError as exc:
            available = ", ".join(clean_row.keys())
            raise TemplateRenderError(
                f"Column or identifier '{field_expr}' was not found in row data "
                f"(available columns: {available})."
            ) from exc

        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise TemplateRenderError(str(exc)) from exc

        if conversion:
            if conversion == "s":
                evaluated = str(evaluated)

            elif conversion == "r":
                evaluated = repr(evaluated)

            elif conversion == "a":
                evaluated = ascii(evaluated)

            else:
                raise TemplateRenderError(f"Unsupported conversion '!{conversion}'")

        if format_spec:
            try:
                evaluated = format(evaluated, format_spec)

            except Exception as exc:  # pylint: disable=broad-exception-caught
                raise TemplateRenderError(str(exc)) from exc

        rendered_parts.append(str(evaluated))

    return "".join(rendered_parts)
