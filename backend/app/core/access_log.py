import logging


VERIFICATION_API_PATH = "/api/auth/verify-email"


class VerificationAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Both Uvicorn HTTP implementations pass the request target as arg 3.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path.rstrip("/").endswith(VERIFICATION_API_PATH):
                record.args = (*args[:2], path, *args[3:])
        return True
