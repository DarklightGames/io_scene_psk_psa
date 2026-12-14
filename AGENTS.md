# AGENTS.md

Blender extension for importing and exporting Unreal PSK/PSA files. The add-on source is in `io_scene_psk_psa/`; development tooling is in `tools/`. The project uses [uv](https://docs.astral.sh/uv/) and the `bpy` module from PyPI, so no Blender installation is needed.

## Commands

```bash
uv run test               # Test against the newest supported Blender version
uv run test 5.0 5.2       # Test against specific versions
uv run test all           # Test against all supported versions
uv run test -- -k psa     # Pass extra arguments to pytest
uv run ruff format        # Format the code (CI fails if it isn't formatted)
uv run pre-commit install # Install the pre-commit hook that runs `ruff format`

mkdir -p dist
uv run tools/blender_extension.py build --source-dir io_scene_psk_psa --output-dir dist
```

## Supported Blender versions

The supported versions are the `blender-<major>-<minor>` dependency groups in `pyproject.toml`. CI tests every version listed there. `tests/project_config_test.py` fails if the other places listed below disagree with the groups.

Each `bpy` release requires one specific Python version. To find it, check `requires_python` for the release on PyPI (`https://pypi.org/pypi/bpy/<version>/json`).

### Adding a new (newest) version

For example, adding Blender 5.4:

1. **`pyproject.toml`, `[dependency-groups]`:** add `blender-5-4 = ["bpy==5.4.*; python_version == 'X.Y'"]`, where `X.Y` is the Python version that `bpy` 5.4 requires.
2. **`pyproject.toml`, `[tool.uv]`:**
   - In `default-groups`, replace the previous newest group with `"blender-5-4"`.
   - In `conflicts`, add `{ group = "blender-5-4" }`.
3. **`pyproject.toml`, `requires-python`:** widen the upper bound if the new Python version falls outside it (e.g. `<3.14` becomes `<3.15` for Python 3.14).
4. **`.python-version`:** set it to the new version's Python version.
5. **`io_scene_psk_psa/blender_manifest.toml`:** if `blender_version_max` is set, make sure it is above the new version.
6. Run `uv lock`, then `uv run test all`.

### Removing the oldest version

1. **`pyproject.toml`:** remove its group from `[dependency-groups]` and from `conflicts` in `[tool.uv]`.
2. **`io_scene_psk_psa/blender_manifest.toml`:** set `blender_version_min` to the new oldest version (e.g. `"5.1.0"`).
3. **`pyproject.toml`, `dev` group:** change `fake-bpy-module-<version>` to the new oldest version. These type stubs deliberately match the oldest supported version, so type checking flags APIs that are too new.
4. **`pyproject.toml`, `requires-python`:** raise the lower bound if the remaining versions no longer need the oldest Python.
5. Run `uv lock`, then `uv run test all`.

### Updating to a new patch release

Groups pin `X.Y.*`, so run `uv lock --upgrade-package bpy` to pick up new patch releases.


# Testing

When doing minor changes, a full `uv run test all` is not required.