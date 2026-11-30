import json

import pytest

from app.core.boards import get_configured_boards
from app.core.config import settings
from app.main import app


@pytest.mark.parametrize("custom", [False, True])
async def test_backend_starts_with_valid_board_manifest(monkeypatch, tmp_path, custom):
    path = tmp_path / "boards.json" if custom else None
    if path is not None:
        path.write_text(json.dumps([{"source": "lever", "token": "acme", "company": "Acme"}]), encoding="utf-8")
    monkeypatch.setattr(settings, "job_board_manifest", path)

    async with app.router.lifespan_context(app):
        boards = get_configured_boards()
        assert boards
        if custom:
            assert [board.token for board in boards] == ["acme"]
        else:
            assert {board.source for board in boards} == {"greenhouse", "lever"}


@pytest.mark.parametrize(("contents", "reason"), [
    (None, "is missing"),
    ("[", "Invalid JSON"),
    ('{"source": "lever"}', "expected a JSON array"),
    ('[{"source": "lever", "token": "acme", "company": "Acme", "enabled": "false"}]', "enabled must be a boolean"),
])
async def test_backend_rejects_missing_or_invalid_manifest(monkeypatch, tmp_path, contents, reason):
    path = tmp_path / "boards.json"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(settings, "job_board_manifest", path)

    with pytest.raises(RuntimeError, match="Cannot start backend") as error:
        async with app.router.lifespan_context(app):
            pytest.fail("The API started with a broken manifest")
    assert reason in str(error.value)
    assert f"JOB_BOARD_MANIFEST ({path})" in str(error.value)
