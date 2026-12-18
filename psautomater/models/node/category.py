from enum import StrEnum


class NodeCategory(StrEnum):
    INPUT = "input"
    PREPROCESSOR = "preprocessor"
    PROCESSOR = "processor"
    OUTPUT = "output"


NODE_CATEGORY_LABELS: dict[NodeCategory, str] = {
    NodeCategory.INPUT: "Inputs",
    NodeCategory.PREPROCESSOR: "Pre-processors",
    NodeCategory.PROCESSOR: "Processors",
    NodeCategory.OUTPUT: "Output",
}
