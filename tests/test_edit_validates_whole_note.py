"""Edit tools validate the whole note after writing, not only the new text.

AFP 42873ca2: notes.patch returned OK on a note without tags because only the
replacement fragments reached the rule engine.
"""

import asyncio

import pytest

from obsidian_mcp.config import reset_settings
from obsidian_mcp.middleware import invalidate_rules_cache
from obsidian_mcp.server import create_server
from obsidian_mcp.utils import invalidate_note_cache
from obsidian_mcp.vault_config import invalidate_vault_config_cache

RULES = (
    "---\n"
    "validations:\n"
    "  - id: required_frontmatter\n"
    "    applies_to: [create, edit]\n"
    "    scope: frontmatter\n"
    "    required_fields: [type, status, tags]\n"
    '    warning: "Frontmatter incompleto: faltan {missing_fields}"\n'
    "  - id: no_emoji_headings\n"
    "    applies_to: [create, edit]\n"
    "    scope: headings\n"
    '    pattern: "[✅🚀]"\n'
    '    warning: "Emojis en cabeceras"\n'
    "---\n\n# Reglas\n"
)


@pytest.fixture(autouse=True)
def _reset_global_state_after_test():
    yield
    reset_settings()
    invalidate_note_cache()
    invalidate_vault_config_cache()
    invalidate_rules_cache()


@pytest.fixture
def vault(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / ".agents").mkdir(parents=True)
    (vault / ".agents" / "REGLAS_GLOBALES.md").write_text(RULES, encoding="utf-8")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault))
    monkeypatch.setenv("OBSIDIAN_MCP_TOOL_SETS", "notes_write")
    reset_settings()
    invalidate_note_cache()
    invalidate_rules_cache()
    return vault


def _tool(name):
    return asyncio.run(create_server().get_tool(name)).fn


def test_patch_warns_about_frontmatter_it_did_not_touch(vault):
    (vault / "Nota.md").write_text(
        "---\ntype: guía\nstatus: completo\n---\n## Uno\n\nTexto viejo\n",
        encoding="utf-8",
    )

    result = _tool("notes.patch")(
        "Nota.md", [{"old": "Texto viejo", "new": "Texto nuevo"}]
    )

    assert result.startswith("OK")
    assert "[WARNINGS:" in result
    assert "faltan tags" in result


def test_patch_warns_about_existing_emoji_heading_elsewhere(vault):
    (vault / "Nota.md").write_text(
        "---\ntype: guía\nstatus: completo\ntags: [nas]\n---\n"
        "## Hecho ✅\n\nTexto viejo\n",
        encoding="utf-8",
    )

    result = _tool("notes.patch")("Nota.md", [{"old": "Texto viejo", "new": "Otro"}])

    assert "Emojis en cabeceras" in result


def test_update_frontmatter_that_completes_the_note_is_clean(vault):
    (vault / "Nota.md").write_text(
        "---\ntype: guía\nstatus: completo\n---\n## Uno\n", encoding="utf-8"
    )

    result = _tool("notes.update_frontmatter")("Nota.md", '{"tags": ["nas"]}')

    assert result.startswith("OK")
    assert "[WARNINGS:" not in result


def test_replace_validates_the_written_note(vault):
    (vault / "Nota.md").write_text("vieja\n", encoding="utf-8")

    result = _tool("notes.replace")(
        "Nota.md", "---\ntype: guía\nstatus: completo\n---\n## Uno\n", confirm=True
    )

    assert "faltan tags" in result


def test_editing_the_rules_file_is_not_validated_as_a_note(vault):
    result = _tool("notes.patch")(
        ".agents/REGLAS_GLOBALES.md", [{"old": "# Reglas", "new": "# Reglas del vault"}]
    )

    assert result.startswith("OK")
    assert "[WARNINGS:" not in result


def test_failed_patch_adds_no_warnings(vault):
    (vault / "Nota.md").write_text("---\ntype: guía\n---\nTexto\n", encoding="utf-8")

    result = _tool("notes.patch")("Nota.md", [{"old": "no existe", "new": "x"}])

    assert "[WARNINGS:" not in result
