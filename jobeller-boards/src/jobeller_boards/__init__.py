from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
import json
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Board:
    source: str
    token: str
    company: str
    enabled: bool = True


class BoardManifestError(ValueError):
    pass


@lru_cache(maxsize=1)
def read_board_manifest(path: Optional[Path] = None) -> tuple[Board, ...]:
    resource = path if path is not None else files(__package__).joinpath("boards.json")
    label = f"JOB_BOARD_MANIFEST ({resource})" if path is not None else "bundled boards.json"
    try:
        entries = json.loads(resource.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BoardManifestError(f"Board manifest {label} is missing") from exc
    except OSError as exc:
        raise BoardManifestError(f"Cannot read board manifest {label}: {exc.strerror}") from exc
    except UnicodeError as exc:
        raise BoardManifestError(f"Board manifest {label} must be UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise BoardManifestError(f"Invalid JSON in board manifest {label}: {exc}") from exc

    if not isinstance(entries, list):
        raise BoardManifestError(f"Invalid board manifest {label}: expected a JSON array")
    boards = []
    seen = set()
    for index, entry in enumerate(entries, start=1):
        error = f"Invalid board manifest {label}, entry {index}"
        if not isinstance(entry, dict):
            raise BoardManifestError(f"{error}: expected an object")
        if entry.keys() - {"source", "token", "company", "enabled"}:
            raise BoardManifestError(f"{error}: unexpected fields")
        for field in ("source", "token", "company"):
            value = entry.get(field)
            if not isinstance(value, str) or not value.strip():
                raise BoardManifestError(f"{error}: {field} must be a nonblank string")
        if entry["source"] not in ("greenhouse", "lever"):
            raise BoardManifestError(f"{error}: source must be greenhouse or lever")
        if not isinstance(entry.get("enabled", True), bool):
            raise BoardManifestError(f"{error}: enabled must be a boolean")
        key = (entry["source"], entry["token"])
        if key in seen:
            raise BoardManifestError(f"{error}: duplicate source and token")
        seen.add(key)
        boards.append(Board(**entry))
    return tuple(boards)
