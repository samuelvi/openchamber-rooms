class RoomsError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def error_payload(error: RoomsError) -> dict:
    return {"ok": False, "error": {"code": error.code, "message": error.message}}
