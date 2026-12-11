# Contributing

Thanks for taking a look. The project is small and tries to stay dependency-light.

## Setup
```bash
python -m venv .venv
.venv\Scripts\activate          # Windows;  source .venv/bin/activate on Linux/macOS
pip install -e ".[dev,art]"
```
ffmpeg must be on PATH to try downloads. Tkinter ships with the official Python installers
(on Debian/Ubuntu: `sudo apt install python3-tk`).

## Before opening a pull request
```bash
ruff check .
python -m pytest
```
Tests must not need network access, a sound card or real music files: use the in-memory database
(`Library(":memory:")`), generated files in `tmp_path`, mocks for yt-dlp/requests, and SDL's dummy audio
driver (`SDL_AUDIODRIVER=dummy`, set automatically in `tests/test_features.py`).

## Guidelines
- Destructive operations (merge, tag writing, deleting links) preview by default and need `--apply`.
- Never commit a `library.db`, music files, cookies or webhook URLs; `.gitignore` covers the usual names.
- Add a line to `CHANGELOG.md` for user-visible changes.
