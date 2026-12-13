"""MCP note creation and editing tools."""

import json
from time import perf_counter

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_context

from ..config import get_vault_path
from ..messages import ERRORS
from ..middleware import enrich_response, invalidate_rules_cache
from ..models.tool_inputs import EditOperation
from ..utils import find_note_by_name
from .creation_logic import (
    _extract_frontmatter_from_content,
    append_to_section,
    create_note_with_content,
    edit_note,
    get_frontmatter_logic,
    inbox_capture_frontmatter,
    manage_tags_logic,
    normalize_agent_name,
    normalize_edit_operations,
    search_and_replace_global,
    suggest_folder_location,
    update_frontmatter_logic,
)
from .creation_logic import (
    append_to_note as append_to_note_logic,
)
from .creation_logic import (
    delete_note as delete_note_logic,
)
from .creation_logic import (
    list_templates as list_templates_logic,
)
from .creation_logic import (
    quick_capture as quick_capture_logic,
)
from .registry import register_tool


def _client_name() -> str:
    """Name the connected MCP client gives in its handshake, or ""."""
    try:
        params = get_context().session.client_params
        name = (params.client_info.name or "") if params else ""
    except Exception:  # pylint: disable=broad-exception-caught
        return ""  # outside a request (tests, scripts) or no client_info
    # Defaults when a client doesn't name itself: "mcp" (Python SDK) and
    # "fastmcp" (fastmcp's Client).
    return "" if name in ("mcp", "fastmcp") else name


def _with_duration(result: str, started_at: float) -> str:
    """Append elapsed time context for synchronous write operations."""
    return f"{result}\n- Duración: {perf_counter() - started_at:.2f}s"


def _vault_rel_path(note_path: str) -> str:
    """Vault-relative path of an existing note, for path-filtered vault rules."""
    vault_path = get_vault_path()
    found = find_note_by_name(note_path)
    if not vault_path or found is None:
        return ""
    try:
        return found.resolve().relative_to(vault_path.resolve()).as_posix()
    except ValueError:
        return ""


def _validate_written_note(tool_name: str, result: str, note_path: str) -> str:
    """Run the vault rules on the whole note as it is on disk after an edit.

    Validating only the replacement text misses what the note already had
    wrong (AFP 42873ca2) and, with no frontmatter, reports present fields as
    missing.
    """
    found = find_note_by_name(note_path)
    # The rules file holds config, not a note: vault.lint skips it too.
    if found is None or found.name == "REGLAS_GLOBALES.md":
        return result
    try:
        text = found.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return result
    frontmatter, body = _extract_frontmatter_from_content(text)
    return enrich_response(
        tool_name=tool_name,
        result=result,
        title=found.stem,
        content=body if frontmatter else text,
        frontmatter=frontmatter or {},
        path=_vault_rel_path(note_path),
    )


def _parse_tags(tags: str) -> list[str]:
    return [tag.strip() for tag in tags.split(",") if tag.strip()]


def register_creation_tools(mcp: FastMCP) -> None:  # pylint: disable=too-many-statements
    """Register note creation and editing tools."""

    @register_tool(mcp, "templates.list")
    def list_templates() -> str:
        """List available note templates."""
        try:
            return list_templates_logic().to_display()
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error listing templates: {e}"

    @register_tool(mcp, "notes.suggest_location")
    def suggest_note_location(title: str, content: str, tags: str = "") -> str:
        """Suggest candidate vault folders for a new note."""
        try:
            return suggest_folder_location(title, content, tags)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error suggesting note location: {e}"

    @register_tool(mcp, "notes.create")
    def create_note(  # pylint: disable=too-many-arguments
        title: str,
        content: str,
        *,
        folder: str = "",
        tags: str = "",
        template: str = "",
        creator: str = "",
        description: str = "",
        note_type: str = "",
        link_from_index: bool = True,
    ) -> str:
        """Create a new Markdown note in the vault.

        Prefer `note_type` (e.g. "runbook", "apunte"): it applies the vault's
        template for that type and its default folder (see templates.list) and
        sets `type` in the frontmatter. If the type is filed by topic or
        project, pass `folder` with a subfolder of the type's base folder;
        without it the call fails and lists the options. `note_type` wins over
        the `type` of the template and of the frontmatter in `content`, except
        on notes with their own schema: a non-empty `tipo` (media cards) keeps
        the note without a generic `type`.

        With a template, `content` is merged into it, never appended: a
        `## Heading` in `content` fills the template section with that same
        heading, in place; its `# Title`, if any, replaces the template's;
        plain text goes under the title; a new section goes after the matched
        section written before it. Template sections you don't write stay as
        they are. Use the template's exact headings to fill them; content
        with `<!--`, `%%` or `<details` outside code is appended unmerged.

        The new note is linked from the nearest index going up from its
        folder (`Índice.md`, `index.md` or a note named "... MOC"), under a
        "## Por clasificar" section; the result says which index. Pass
        `link_from_index=False` to skip it.

        Paths are vault-relative. `folder` is a path relative to the vault root
        (e.g. "Projects/AFP"); missing parent folders are created automatically.
        Leave `folder` empty to auto-suggest a location (falls back to the vault
        root). The `.md` extension is added if omitted. Does not require
        confirmation, so this never overwrites an existing note: if one already
        exists at the target path, creation fails instead of replacing it (use
        notes.replace with confirm=True to overwrite).

        Args:
            title: Note title; also the filename (sanitized).
            content: Markdown body, optionally with YAML frontmatter.
            folder: Vault-relative target folder; parents auto-created.
            tags: Comma-separated tags.
            template: Template file name to apply.
            creator: Name of the creating agent. Defaults to the connected
                client's name; known names are normalised (claude-code ->
                "Claude Code", hermes-agent -> "Hermes").
            description: Short description for template placeholders.
            note_type: Note type from vault.yaml; picks template and folder.
            link_from_index: Link the note from its folder's index.
        """
        try:
            outcome, written = create_note_with_content(
                title,
                content,
                folder,
                tags,
                template,
                normalize_agent_name(creator),
                description,
                tipo=note_type,
                # Only a default: a signature in the template or content wins.
                agente_por_defecto=normalize_agent_name(_client_name()),
                enlazar_indice=link_from_index,
            )
            result = outcome.to_display(success_prefix="OK")
            if written is None:
                return result  # nothing was written: nothing to validate
            written, note_path, requested_path = written
            # Validate the note as written (template fields and the auto-added
            # "# title" heading included), not the caller's input. Body and
            # heading rules see the body only, not the frontmatter.
            frontmatter, body = _extract_frontmatter_from_content(written)
            return enrich_response(
                tool_name="notes.create",
                result=result,
                title=title,
                content=body,
                frontmatter=frontmatter,
                path=note_path,
                alias_path=requested_path,
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error creating note: {e}"

    @register_tool(mcp, "notes.append")
    def append_to_note(
        note_path: str,
        content: str,
        position: str = "end",
        section: str = "",
        create_section: bool = True,
    ) -> str:
        """Append, prepend, or insert content into a section of a note."""
        try:
            normalized_position = position.strip().lower()
            if normalized_position == "section":
                if not section:
                    return "Error: section is required when position='section'."
                result = append_to_section(
                    note_path, section, content, create_section
                ).to_display(success_prefix="OK")
            elif normalized_position in {"end", "start", "append"}:
                if normalized_position == "append":
                    normalized_position = "end"
                result = append_to_note_logic(
                    note_path,
                    content,
                    al_final=normalized_position == "end",
                ).to_display(success_prefix="OK")
            else:
                return "Error: position must be 'end', 'append', 'start', or 'section'."

            return enrich_response(
                tool_name="notes.append",
                result=result,
                content=content,
                path=_vault_rel_path(note_path),
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error appending to note: {e}"

    @register_tool(mcp, "notes.delete")
    def delete_note(note_path: str, confirm: bool = False) -> str:
        """Delete a note from the vault. Destructive: requires confirm=True.

        Pass confirm=True to proceed. The host shows its own permission prompt
        before the call runs, so that is the human approval surface; this gate
        just prevents accidental deletes.
        """
        if not confirm:
            return ERRORS.WRITE_REQUIRES_CONFIRM

        try:
            started_at = perf_counter()
            result = delete_note_logic(note_path, confirmar=True).to_display(
                success_prefix="OK"
            )
            return _with_duration(result, started_at)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error deleting note: {e}"

    @register_tool(mcp, "notes.patch")
    def patch_note(note_path: str, operations: list[EditOperation]) -> str:
        """Patch a note with atomic exact-match replacements.

        Each operation uses `old` for the unique text to replace and `new` for
        the replacement text. Common aliases (`oldText`/`newText` and
        `old_text`/`new_text`) are accepted for client compatibility.
        """
        try:
            normalized_result = normalize_edit_operations(operations)
            if not normalized_result.success:
                return f"Error: {normalized_result.error}"
            normalized_operations = normalized_result.data or []

            if any(operation["old"] == "" for operation in normalized_operations):
                return (
                    "Error: patch_note does not allow full-note replacement. "
                    "Use replace_note for that destructive operation."
                )

            edit_result = edit_note(note_path, normalized_operations)
            result = edit_result.to_display(success_prefix="OK")
            if not edit_result.success:
                return result
            if "REGLAS_GLOBALES" in note_path:
                invalidate_rules_cache()
            return _validate_written_note("notes.patch", result, note_path)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error patching note: {e}"

    @register_tool(mcp, "notes.replace")
    def replace_note(note_path: str, content: str, confirm: bool = False) -> str:
        """Overwrite the full content of a note. Destructive: requires confirm=True.

        Pass confirm=True to proceed. The host shows its own permission prompt
        before the call runs, so that is the human approval surface; this gate
        just prevents accidental overwrites.
        """
        if not confirm:
            return ERRORS.WRITE_REQUIRES_CONFIRM

        try:
            started_at = perf_counter()
            edit_result = edit_note(note_path, [{"old": "", "new": content}])
            result = edit_result.to_display(success_prefix="OK")
            if not edit_result.success:
                return result
            if "REGLAS_GLOBALES" in note_path:
                invalidate_rules_cache()
            result = _validate_written_note("notes.replace", result, note_path)
            return _with_duration(result, started_at)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error replacing note: {e}"

    @register_tool(mcp, "notes.preview_replace")
    def preview_replace_in_notes(
        search: str,
        replacement: str,
        folder: str = "",
        limit: int = 100,
    ) -> str:
        """Preview a literal search/replace across notes without writing files."""
        try:
            return search_and_replace_global(
                search,
                replacement,
                folder,
                solo_preview=True,
                limite=limit,
            ).to_display()
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error previewing replacement: {e}"

    @register_tool(mcp, "notes.apply_replace")
    def apply_replace_in_notes(
        search: str,
        replacement: str,
        folder: str = "",
        limit: int = 100,
        confirm: bool = False,
    ) -> str:
        """Apply a literal search/replace across notes. Destructive: requires confirm=True.

        Preview first with preview_replace_in_notes, then pass confirm=True to
        write. The host shows its own permission prompt before the call runs.
        """
        if not confirm:
            return ERRORS.WRITE_REQUIRES_CONFIRM

        try:
            started_at = perf_counter()
            result = search_and_replace_global(
                search,
                replacement,
                folder,
                solo_preview=False,
                limite=limit,
            ).to_display()
            return _with_duration(result, started_at)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error applying replacement: {e}"

    @register_tool(mcp, "inbox.capture")
    def quick_capture(text: str, tags: str = "") -> str:
        """Capture an inbox note in the personal vault profile."""
        try:
            result = quick_capture_logic(text, tags).to_display()
            return enrich_response(
                tool_name="inbox.capture",
                result=result,
                title=text[:80],
                content=text,
                frontmatter=inbox_capture_frontmatter(tags),
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error creating quick capture: {e}"

    @register_tool(mcp, "notes.get_frontmatter")
    def get_frontmatter(note_path: str) -> str:
        """Return only a note frontmatter block as JSON."""
        try:
            return get_frontmatter_logic(note_path).to_display()
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error reading frontmatter: {e}"

    @register_tool(mcp, "notes.update_frontmatter")
    def update_frontmatter(
        note_path: str,
        frontmatter_updates: str,
        merge: bool = True,
    ) -> str:
        """Update a note frontmatter without changing the note body."""
        try:
            logic_result = update_frontmatter_logic(
                note_path,
                frontmatter_updates,
                merge,
            )
            result = logic_result.to_display(success_prefix="OK")
            if not logic_result.success:
                return result
            return _validate_written_note("notes.update_frontmatter", result, note_path)
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error updating frontmatter: {e}"

    @register_tool(mcp, "notes.update_tags")
    def update_note_tags(note_path: str, operation: str, tags: str = "") -> str:
        """Add, remove, or set YAML tags on a note."""
        try:
            normalized_operation = operation.strip().lower()
            if normalized_operation in {"add", "remove"}:
                return manage_tags_logic(
                    note_path,
                    normalized_operation,
                    tags,
                ).to_display(success_prefix="OK")
            if normalized_operation == "set":
                tags_json = json.dumps(
                    {"tags": _parse_tags(tags)},
                    ensure_ascii=False,
                )
                result = update_frontmatter_logic(note_path, tags_json, merge=True)
                return result.to_display(success_prefix="OK")

            return "Error: operation must be 'add', 'remove', or 'set'."
        except Exception as e:  # pylint: disable=broad-exception-caught
            return f"Error updating note tags: {e}"
