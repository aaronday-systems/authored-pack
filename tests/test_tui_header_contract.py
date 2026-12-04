from __future__ import annotations

import re
from pathlib import Path

from tests.support import load_tui_module

SEMVER_RE = re.compile(r"^v\d+\.\d+\.\d+$")
ROOT = Path(__file__).resolve().parents[1]


def _const(name: str, source: str) -> str:
    m = re.search(rf'^{name}\s*=\s*(.+)$', source, flags=re.MULTILINE)
    assert m is not None, f"missing constant: {name}"
    return m.group(1).strip()


def test_authored_pack_tui_header_contract() -> None:
    source = (ROOT / "bin" / "authored_pack.py").read_text(encoding="utf-8")
    assert _const("EPS_TUI_TITLE", source)
    # EPS_TUI_VERSION references APP_VERSION; verify APP_VERSION pattern directly.
    app_version_expr = _const("APP_VERSION", source)
    assert "v" in app_version_expr
    assert "__version__" in app_version_expr
    assert "build_header_identity_line(" in source


def test_eps_header_helper_right_justifies_version() -> None:
    module = load_tui_module("authored_pack_tui_header")

    line = module.build_header_identity_line(
        module.APP_NAME,
        module.EPS_TUI_TITLE,
        "v9.9.9",
        80,
        context_suffix="NEON",
    )
    assert line.endswith(" v9.9.9 ")
    assert "AUTHORED PACK :: Main TUI :: NEON" in line


def test_eps_package_version_is_semver() -> None:
    source = (ROOT / "authored_pack" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*"([^\"]+)"', source, flags=re.MULTILINE)
    assert m is not None
    assert SEMVER_RE.match(f"v{m.group(1)}")


def test_calm_header_remains_legible_without_terminal_attributes() -> None:
    from unittest.mock import patch

    module = load_tui_module("authored_pack_calm_header")
    state = module.AppState(theme=module.Theme(normal=0, reverse=0, header=0))
    for width in (60, 79, 80):
        with patch.object(module, "safe_addstr") as draw:
            module._draw_header(None, state, width)
        rows = [(call.args[1], call.args[2], call.args[3]) for call in draw.call_args_list]
        assert [(y, x) for y, x, _ in rows] == [(0, 0), (1, 0), (2, 0)]
        identity, status, divider = [line for _, _, line in rows]
        assert all(len(line) == width and line.isascii() for _, _, line in rows)
        assert module.APP_NAME in identity and identity.rstrip().endswith(module.EPS_TUI_VERSION)
        assert "SCREEN:" in status and "NEXT:" in status
        assert set(divider.strip()) == {"-", "+"}
