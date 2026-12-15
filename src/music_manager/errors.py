"""Public errors contain only application-defined messages and safe metadata."""


class LibraryError(ValueError):
    def __init__(self, code, message, **details):
        self.code = code
        self.details = details
        super().__init__(message)

    def report(self):
        return {"ok": False, "code": self.code, "message": str(self), **self.details}


def conflict(reason):
    return LibraryError("conflict", "State changed. Preview again.", reason=reason)
