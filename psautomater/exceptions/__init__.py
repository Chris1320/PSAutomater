class PipelineValidationError(ValueError):
    """Raised when a pipeline graph structure or connection is invalid."""


class NodeVersionMismatchError(PipelineValidationError):
    """Raised when a serialized node has an incompatible major version."""


class UnsupportedEngineError(PipelineValidationError):
    """Raised when loading a pipeline whose engine cannot run on this OS."""
