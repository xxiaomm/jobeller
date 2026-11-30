import logging


VERIFICATION_API_PATH = "/api/auth/verify-email"
UNSUBSCRIBE_API_PREFIX = "/api/job-alerts/unsubscribe/"


class SensitiveAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Both Uvicorn HTTP implementations pass the request target as arg 3.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            prefix, unsubscribe_path, _ = path.partition(UNSUBSCRIBE_API_PREFIX)
            if unsubscribe_path:
                record.args = (*args[:2], f"{prefix}{unsubscribe_path}[redacted]", *args[3:])
            elif separator and path.rstrip("/").endswith(VERIFICATION_API_PATH):
                record.args = (*args[:2], path, *args[3:])
        return True
