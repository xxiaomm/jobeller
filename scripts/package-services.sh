#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
output=${1:-"$root/dist"}
mkdir -p "$output"

shared=(jobeller-boards/pyproject.toml jobeller-boards/src)
tar --exclude=__pycache__ --exclude=.DS_Store -czf "$output/jobeller-backend.tar.gz" -C "$root" \
    backend/app backend/migrations backend/alembic.ini backend/pyproject.toml backend/uv.lock backend/uv.toml "${shared[@]}"
tar --exclude=__pycache__ --exclude=.DS_Store -czf "$output/jobeller-scraper.tar.gz" -C "$root" \
    scraper/app scraper/pyproject.toml scraper/uv.lock "${shared[@]}"
