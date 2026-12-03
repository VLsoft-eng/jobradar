"""Filesystem tools (ticket C2): read / write / edit / hierarchical listing.

All paths are jailed to a workspace root: absolute paths inside the root
are allowed, anything escaping it (``..``, symlinks resolved) is an error
returned as tool text so the model can correct itself.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".ruff_cache", ".idea"}


class FileSystemTools:
    def __init__(self, root: str | Path, *, max_read_lines: int = 400, max_entries: int = 400) -> None:
        self.root = Path(root).resolve()
        self.max_read_lines = max_read_lines
        self.max_entries = max_entries

    # -- path jail -----------------------------------------------------------

    def _resolve(self, path: str) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ValueError(f"path '{path}' escapes workspace root {self.root}")
        return resolved

    # -- handlers (return tool text, never raise) ----------------------------

    def read(self, path: str, offset: int = 1, limit: Optional[int] = None) -> str:
        """Read a text file; ``offset``/``limit`` are 1-based line numbers."""
        try:
            resolved = self._resolve(path)
            if not resolved.is_file():
                return f"Error: '{path}' is not a file"
            lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
            total = len(lines)
            start = max(1, int(offset)) - 1
            end = total if limit is None else min(total, start + max(1, int(limit)))
            selected = lines[start:end]
            header = f"[{path}] lines {start + 1}-{min(end, total)} of {total}\n"
            if not selected:
                return header + "(no lines in range)"
            body = "\n".join(selected)
            if end < total:
                body += f"\n... ({total - end} more lines)"
            return header + body
        except Exception as exc:  # noqa: BLE001 - tool errors go back to the model
            return f"Error: read '{path}' failed: {exc}"

    def write(self, path: str, content: str) -> str:
        """Create or overwrite a file (parents are created)."""
        try:
            resolved = self._resolve(path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            resolved.write_text(content, encoding="utf-8")
            return f"OK: wrote {path} ({len(content.encode('utf-8'))} bytes)"
        except Exception as exc:  # noqa: BLE001
            return f"Error: write '{path}' failed: {exc}"

    def edit(self, path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        """Replace exact ``old_string`` occurrences; ambiguous match is an error."""
        try:
            resolved = self._resolve(path)
            if not resolved.is_file():
                return f"Error: '{path}' is not a file"
            text = resolved.read_text(encoding="utf-8", errors="replace")
            if not old_string:
                return "Error: old_string must be non-empty"
            count = text.count(old_string)
            if count == 0:
                return f"Error: old_string not found in '{path}'"
            if count > 1 and not replace_all:
                return (
                    f"Error: old_string matches {count} places in '{path}'; "
                    "provide a longer unique string or set replace_all=true"
                )
            updated = (
                text.replace(old_string, new_string) if replace_all
                else text.replace(old_string, new_string, 1)
            )
            resolved.write_text(updated, encoding="utf-8")
            return f"OK: edited {path} ({count} replacement(s))"
        except Exception as exc:  # noqa: BLE001
            return f"Error: edit '{path}' failed: {exc}"

    def list_dir(self, path: str = ".", depth: int = 2) -> str:
        """Hierarchical directory listing (dirs first, capped output)."""
        try:
            base = self._resolve(path)
            if not base.is_dir():
                return f"Error: '{path}' is not a directory"
            lines: List[str] = []
            self._walk(base, base, min(max(1, int(depth)), 6), lines)
            if not lines:
                return f"[{path}] (empty)"
            header = f"[{path}]\n"
            body = "\n".join(lines)
            if len(lines) >= self.max_entries:
                body += "\n... (truncated)"
            return header + body
        except Exception as exc:  # noqa: BLE001
            return f"Error: list_dir '{path}' failed: {exc}"

    # -- internals -----------------------------------------------------------

    def _walk(self, base: Path, current: Path, depth: int, lines: List[str]) -> None:
        if depth <= 0 or len(lines) >= self.max_entries:
            return
        try:
            children = sorted(
                current.iterdir(),
                key=lambda p: (p.is_file(), p.name.lower()),
            )
        except OSError:
            return
        for child in children:
            if len(lines) >= self.max_entries:
                return
            if child.name in SKIP_DIRS:
                continue
            rel = child.relative_to(base).as_posix()
            if child.is_dir():
                lines.append(f"{rel}/")
                self._walk(base, child, depth - 1, lines)
            else:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                lines.append(f"{rel} ({size} b)")
