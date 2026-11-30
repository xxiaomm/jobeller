import os
from pathlib import Path
from jobeller_boards import Board as Board, read_board_manifest


def get_configured_boards() -> tuple[Board, ...]:
    manifest = os.environ.get("JOB_BOARD_MANIFEST")
    return read_board_manifest(Path(manifest) if manifest is not None else None)
