"""Minimal git wrapper with content-hash state snapshots.

State snapshots make change-attribution per worker deterministic: we hash
every tracked and untracked (non-ignored) file under the repo root into a
``{relpath: sha1}`` dict. Two snapshots then yield an exact delta (added,
modified, deleted) regardless of which worker modified which files.

This avoids the two major pitfalls of pure ``git status``-based attribution:

- Pre-existing dirt attributed to the orchestrator (B3).
- Worker A's edits attributed to worker B when both run in the same repo
  against a single HEAD baseline (B1).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..utils.logging_utils import get_logger
from ..utils.shell import ShellError, run


log = get_logger(__name__)


# {relative_path: sha1-hex-of-content}. Missing key = file absent.
StateSnapshot = dict[str, str]


class GitError(RuntimeError):
    pass


@dataclass
class GitAdapter:
    repo_root: Path

    # ---- Basic reads -----------------------------------------------------

    def current_branch(self) -> str:
        result = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_root)
        if not result.ok:
            raise GitError(f"failed to read branch: {result.stderr.strip()}")
        return result.stdout.strip()

    def head_sha(self) -> str:
        result = run(["git", "rev-parse", "HEAD"], cwd=self.repo_root)
        if not result.ok:
            raise GitError(f"failed to read HEAD: {result.stderr.strip()}")
        return result.stdout.strip()

    def is_dirty(self) -> bool:
        """True if the working tree has any tracked-but-modified, staged, or
        untracked (non-ignored) files."""
        result = run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=self.repo_root,
        )
        if not result.ok:
            raise GitError(f"git status failed: {result.stderr.strip()}")
        return bool(result.stdout.strip())

    def dirty_files(self) -> list[str]:
        """Return the list of repo-relative paths currently dirty."""
        result = run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=self.repo_root,
        )
        if not result.ok:
            raise GitError(f"git status failed: {result.stderr.strip()}")
        files: list[str] = []
        for line in result.stdout.splitlines():
            if len(line) < 4:
                continue
            path = line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            files.append(path.strip())
        return files

    # ---- State snapshots (per-worker change attribution) -----------------

    def snapshot_state(self) -> StateSnapshot:
        """Hash every tracked and untracked (non-ignored) file, with git-mode.

        Uses ``git ls-files -c -o --exclude-standard`` to enumerate, which
        respects .gitignore. Cost is O(files) reads; fine for MVP-sized repos.
        Binary files are hashed as bytes; no text decoding happens here.

        The snapshot value encodes the git-visible file mode alongside the
        content hash (B2). Git only tracks two regular-file modes (``100644``
        and ``100755``) plus symlinks (``120000``), so flipping the executable
        bit on a tracked file is a real change that the reviewer must see.
        Without the mode in the snapshot value, a pure ``chmod +x`` on an
        out-of-scope file would be invisible to ``delta()`` and bypass scope
        enforcement.
        """
        result = run(
            ["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"],
            cwd=self.repo_root,
        )
        if not result.ok:
            raise GitError(f"git ls-files failed: {result.stderr.strip()}")

        snapshot: StateSnapshot = {}
        # NUL-separated output to handle filenames with spaces / special chars.
        entries = [e for e in result.stdout.split("\x00") if e]
        for rel in entries:
            fp = self.repo_root / rel
            try:
                if fp.is_symlink():
                    target = fp.readlink() if hasattr(fp, "readlink") else Path.readlink(fp)  # type: ignore[attr-defined]
                    sha = hashlib.sha1(
                        str(target).encode("utf-8", errors="replace")
                    ).hexdigest()
                    snapshot[rel] = f"mode=120000:symlink:{sha}"
                elif fp.is_file():
                    mode = _git_file_mode(fp)
                    snapshot[rel] = f"mode={mode}:{hashlib.sha1(fp.read_bytes()).hexdigest()}"
                # Directories and other oddities: skip.
            except OSError as exc:
                log.warning("snapshot: could not hash %s: %s", rel, exc)
        return snapshot

    @staticmethod
    def delta(pre: StateSnapshot, post: StateSnapshot) -> list[str]:
        """Return sorted list of paths where ``pre`` and ``post`` differ.

        Includes additions, modifications, and deletions.
        """
        keys = set(pre) | set(post)
        changed = [k for k in keys if pre.get(k) != post.get(k)]
        return sorted(changed)

    # ---- Diff (for the reviewer) ----------------------------------------

    def diff(
        self,
        since_ref: Optional[str] = None,
        *,
        include_untracked: bool = True,
        limit_to: Optional[list[str]] = None,
    ) -> str:
        """Build a unified diff suitable for a code reviewer.

        - If ``since_ref`` is given, diff against that ref for tracked files.
        - Otherwise, diff the working tree vs HEAD (staged + unstaged).
        - If ``include_untracked`` is True, append synthetic ``new file``
          diffs for every untracked (non-ignored) file so the reviewer can
          actually see the new code (B5).
        - If ``limit_to`` is given, only files in that list are included;
          other changes are silently dropped. Useful to exclude pre-existing
          dirtiness when the caller already knows which files belong to this
          run. An **empty** list means "this run touched nothing" and yields
          an empty diff — callers must not collapse ``[]`` into ``None``
          (which would ask for the full repo diff instead).
        """
        # N1: preserve empty-list semantics. Without this short-circuit,
        # ``git diff HEAD --`` with an empty pathspec still prints every change.
        if limit_to is not None and not limit_to:
            return ""

        parts: list[str] = []

        argv = ["git", "--no-pager", "diff", "--no-color"]
        if since_ref:
            argv.append(since_ref)
        else:
            argv.append("HEAD")
        if limit_to is not None:
            argv += ["--"] + list(limit_to)
        tracked = run(argv, cwd=self.repo_root)
        if not tracked.ok:
            raise GitError(f"git diff failed: {tracked.stderr.strip()}")
        if tracked.stdout.strip():
            parts.append(tracked.stdout)

        if include_untracked:
            untracked = self._list_untracked()
            if limit_to is not None:
                untracked = [u for u in untracked if u in limit_to]
            for path in untracked:
                synthetic = self._synthesize_new_file_diff(path)
                if synthetic:
                    parts.append(synthetic)

        return "\n".join(parts)

    def _list_untracked(self) -> list[str]:
        result = run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=self.repo_root,
        )
        if not result.ok:
            raise GitError(f"git ls-files (untracked) failed: {result.stderr.strip()}")
        return [e for e in result.stdout.split("\x00") if e]

    def _synthesize_new_file_diff(self, rel_path: str) -> str:
        """Produce a unified-diff representation of a newly added file."""
        fp = self.repo_root / rel_path
        if not fp.is_file():
            return ""
        try:
            content = fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return (
                f"diff --git a/{rel_path} b/{rel_path}\n"
                f"new file mode 100644\n"
                f"Binary files /dev/null and b/{rel_path} differ\n"
            )
        lines = content.splitlines()
        body = "".join(f"+{line}\n" for line in lines)
        if content and not content.endswith("\n"):
            body += "\\ No newline at end of file\n"
        n_lines = len(lines)
        header = (
            f"diff --git a/{rel_path} b/{rel_path}\n"
            f"new file mode 100644\n"
            f"--- /dev/null\n"
            f"+++ b/{rel_path}\n"
            f"@@ -0,0 +1,{n_lines} @@\n"
        )
        return header + body

    # ---- Worktree helpers (not wired in MVP pipeline; kept as an escape hatch)

    def create_worktree(self, worktree_path: Path, branch_name: str, base_ref: str) -> Path:
        worktree_path = worktree_path.expanduser().resolve()
        worktree_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            run(
                ["git", "worktree", "add", "-b", branch_name, str(worktree_path), base_ref],
                cwd=self.repo_root,
                check=True,
            )
        except ShellError as exc:
            raise GitError(str(exc)) from exc
        return worktree_path

    def remove_worktree(self, worktree_path: Path) -> None:
        result = run(
            ["git", "worktree", "remove", "--force", str(worktree_path)],
            cwd=self.repo_root,
        )
        if not result.ok:
            log.warning("failed to remove worktree %s: %s", worktree_path, result.stderr.strip())


def _git_file_mode(path: Path) -> str:
    """Return the git-visible mode for a regular file.

    Git only distinguishes two regular-file modes: ``100644`` (non-exec)
    and ``100755`` (exec). POSIX exec-bit on owner/group/other all map to
    ``100755``. On filesystems without POSIX permissions (e.g., Windows),
    the owner-exec check degenerates to ``False`` and we report ``100644``,
    which matches git's own behaviour on those platforms.
    """
    try:
        st_mode = path.stat().st_mode
    except OSError:
        return "100644"
    return "100755" if st_mode & 0o111 else "100644"
