"""Read-only Git observations for a delegated turn."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import processes


def git(directory, *args):
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"):
        env.pop(key, None)
    proc = subprocess.run(["git", "--no-optional-locks", "-C", str(directory), *args],
                          env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
                          check=True, creationflags=processes.NO_WINDOW)
    return proc.stdout.decode("utf8", "replace").rstrip("\r\n")


def snapshot(directory):
    try:
        root = Path(git(directory, "rev-parse", "--show-toplevel")).resolve()
        branch = git(root, "branch", "--show-current") or None
        try:
            head = git(root, "rev-parse", "--verify", "--quiet", "HEAD")
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 1 or not branch:
                raise
            head = None  # unborn branch
        linked = git(root, "rev-parse", "--git-dir") != git(root, "rev-parse", "--git-common-dir")
        status = git(root, "status", "--porcelain=v1", "-z", "--no-renames", "-uall")
        files = {}
        for entry in status.split("\0"):
            if not entry:
                continue
            name = entry[3:]
            try:
                st = (root / name).lstat()
                stamp = (st.st_mtime_ns, st.st_size)
            except FileNotFoundError:
                stamp = None
            files[name] = (entry[:2], stamp)
        return dict(root=str(root), branch=branch, linked_worktree=linked, head=head, files=files)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def changes(before, directory):
    if not before:
        return None
    after = snapshot(directory)
    if not after or before["root"] != after["root"]:
        return {"unavailable": True}
    base, head = before["head"], after["head"]
    old, new = before["files"], after["files"]
    observed = {}
    count = 0
    try:
        if base is None and head:
            count = int(git(directory, "rev-list", "--count", head))
            names = git(before["root"], "ls-tree", "-rz", "--name-only", head)
            observed.update((name, "A") for name in names.split("\0") if name)
        elif base != head:
            count = int(git(directory, "rev-list", "--count", base + ".." + head))
            rows = git(before["root"], "diff", "--name-status", "--no-renames", "-z", base, head).split("\0")
            observed.update(zip(rows[1::2], rows[::2]))
    except (ValueError, OSError, subprocess.SubprocessError):
        return {"unavailable": True}
    for name in old.keys() | new.keys():
        if old.get(name) != new.get(name):
            code, stamp = new.get(name, ("", None))
            if name not in new:
                if name in observed:
                    continue
                flag = "M" if (Path(after["root"]) / name).exists() else "D"
            else:
                if stamp is None:
                    flag = "D"
                elif name not in old and (code == "??" or code.startswith("A")):
                    flag = "A"
                else:
                    flag = "M"
            observed[name] = flag
    result = dict(root=after["root"], branch=after["branch"], linked_worktree=after["linked_worktree"],
                  base_commit=base, head=head, new_commits=count, branch_changed=before["branch"] != after["branch"],
                  file_count=len(observed), truncated=len(observed) > 500, added=[], deleted=[], modified=[])
    for name in sorted(observed)[:500]:
        result[{"A": "added", "D": "deleted"}.get(observed[name], "modified")].append(name)
    return result


def summary(change):
    if not change:
        return None
    return {k: v for k, v in change.items() if k in
            ("branch", "linked_worktree", "file_count", "new_commits", "branch_changed", "unavailable")}
