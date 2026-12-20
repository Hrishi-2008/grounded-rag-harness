class RetrievalError(Exception):
    """Raised inside the pipeline; converted to an error RetrievalResultSet at the edge."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
