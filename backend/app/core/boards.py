from jobeller_boards import Board as Board, read_board_manifest

from app.core.config import settings


def get_configured_boards() -> list[Board]:
    return list(read_board_manifest(settings.job_board_manifest))
