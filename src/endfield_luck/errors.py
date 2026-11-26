class AnalyzerError(Exception):
    """A failure that can be explained to an application user."""


class InputError(AnalyzerError, ValueError):
    pass


class ImpossibleRecord(InputError):
    pass


class ExactLimitError(AnalyzerError):
    pass


class NumericalError(AnalyzerError):
    pass


class AnalysisCancelled(AnalyzerError):
    pass
