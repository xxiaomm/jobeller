from jobeller_boards import Board as Board, read_board_manifest

from app.core.config import settings


def get_configured_boards() -> list[Board]:
    return list(read_board_manifest(settings.job_board_manifest))


def is_source_disabled(source: str, source_scope: str) -> bool:
    return any(
        not board.enabled and (board.source, board.token) == (source, source_scope)
        for board in get_configured_boards()
    )
