class FetchedJobs(list):
    def __init__(self, jobs, http_status: int, response_hash: str):
        super().__init__(jobs)
        self.http_status = http_status
        self.response_hash = response_hash
        self.raw_count = len(jobs)


class InvalidSnapshot(ValueError):
    def __init__(self, message, http_status, response_hash, raw_count):
        super().__init__(message)
        self.http_status = http_status
        self.response_hash = response_hash
        self.raw_count = raw_count
