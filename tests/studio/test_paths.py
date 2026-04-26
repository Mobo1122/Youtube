from __future__ import annotations

from src.studio import _paths


def test_project_root_points_to_repo_root():
    assert (_paths.PROJECT_ROOT / "pyproject.toml").is_file()


def test_ensure_studio_dirs_is_idempotent(tmp_path, monkeypatch):
    studio = tmp_path / "studio"
    monkeypatch.setattr(_paths, "STUDIO_DIR", studio)
    monkeypatch.setattr(_paths, "ACTIONS_DIR", studio / "actions")
    monkeypatch.setattr(_paths, "ACTIONS_CONSUMED_DIR", studio / "actions" / "consumed")
    monkeypatch.setattr(_paths, "LOGS_DIR", studio / "logs")

    _paths.ensure_studio_dirs()
    _paths.ensure_studio_dirs()  # second call must not raise

    assert (studio / "actions" / "consumed").is_dir()
    assert (studio / "logs").is_dir()
