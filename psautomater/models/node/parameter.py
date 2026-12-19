from dataclasses import dataclass
from enum import StrEnum

type NodeParamValue = str | int | float | bool | dict[str, str]


class NodeParamKind(StrEnum):
    """Supported declarative parameter widget kinds."""

    STRING = "string"
    MULTILINE = "multiline"
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    CHOICE = "choice"
    FILE_OPEN = "file_open"
    DIR_PATH = "dir_path"
    JSON_DICT = "json_dict"


@dataclass(frozen=True)
class NodeParameterSpec:
    """Specification for a configurable node parameter."""

    name: str
    label: str
    kind: NodeParamKind
    default: NodeParamValue
    description: str = ""
    min_value: float | int | None = None
    max_value: float | int | None = None
    choices: tuple[str, ...] = ()
    file_filter: str = ""
    is_path: bool = False
