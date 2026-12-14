"""Sandbox для имён файлов без абсолютных путей, .. и переходов через symlink."""
from __future__ import annotations

import fnmatch
import hashlib
import time
import os
from pathlib import Path
import secrets
import stat


class SafeFiles:
    MAX_TEXT = 65536

    def __init__(self, root: Path, private: bool = True):
        root = root.absolute()
        if private:
            root.mkdir(parents=True, mode=0o700, exist_ok=True)
        st = root.lstat()
        if (root.is_symlink() or not stat.S_ISDIR(st.st_mode) or
                st.st_uid != os.getuid() or st.st_mode & 0o002 or
                (private and st.st_mode & 0o077)):
            raise ValueError("Корень файлов должен принадлежать пользователю, быть каталогом и не допускать чужой записи")
        self.root = root
        self.fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def close(self) -> None:
        os.close(self.fd)

    @staticmethod
    def parts(path: str) -> tuple[str, ...]:
        if not isinstance(path, str) or len(path) > 1024 or not path or path.startswith("/"):
            raise ValueError("Нужен относительный путь внутри sandbox")
        parts = tuple(segment for segment in path.split("/") if segment != ".")
        if not parts or any(not p or p == ".." or "\x00" in p or "\\" in p for p in parts):
            raise ValueError("Недопустимые компоненты пути")
        return parts

    def parent_fd(self, parts: tuple[str, ...]) -> int:
        fd = os.dup(self.fd)
        try:
            for part in parts[:-1]:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _directory_fd(self, path: str) -> int:
        if path == ".":
            return os.dup(self.fd)
        parts = self.parts(path)
        fd = self.parent_fd(parts)
        try:
            directory = os.open(parts[-1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            return directory
        finally:
            os.close(fd)

    def list_files(self, path: str = ".") -> dict:
        fd = self._directory_fd(path)
        try:
            with os.scandir(fd) as entries:
                names = []
                for entry in entries:
                    # Не следуем ссылкам при определении типа.
                    names.append({"name": entry.name, "type": (
                        "symlink" if entry.is_symlink() else
                        "dir" if entry.is_dir(follow_symlinks=False) else
                        "file" if entry.is_file(follow_symlinks=False) else "other"
                    )})
                    if len(names) > 100:
                        break
            return {"entries": sorted(names[:100], key=lambda x: x["name"]), "truncated": len(names) > 100}
        finally:
            os.close(fd)

    def search_files(self, query: str, path: str = ".", glob: str = "*",
                     mode: str = "content", limit: int = 50,
                     case_sensitive: bool = False) -> dict:
        """Bounded literal search; never follow directory or file symlinks."""
        if (not query or len(query) > 512 or not glob or len(glob) > 128
                or mode not in {"name", "content"} or not 1 <= limit <= 100):
            raise ValueError("Invalid search options")
        query = query if case_sensitive else query.casefold()
        hits, scanned, bytes_read = [], 0, 0
        truncated = False
        deadline = time.monotonic() + 5
        excluded = {".git", ".venv", "node_modules", "__pycache__", ".cache"}
        def walk(fd, prefix, depth):
            nonlocal scanned, bytes_read, truncated
            if depth > 32:
                truncated = True
                return
            with os.scandir(fd) as entries:
                for entry in entries:
                    if (scanned >= 10000 or bytes_read >= 16*1024*1024
                            or time.monotonic() >= deadline or len(hits) >= limit):
                        truncated = True
                        return
                    scanned += 1
                    rel = prefix + entry.name
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in excluded:
                                continue
                            child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                            try:
                                walk(child, rel + "/", depth + 1)
                            finally:
                                os.close(child)
                        elif entry.is_file(follow_symlinks=False) and fnmatch.fnmatchcase(entry.name, glob):
                            name = rel if case_sensitive else rel.casefold()
                            if mode == "name":
                                if query in name:
                                    hits.append({"path": rel})
                                continue
                            item = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                            try:
                                st = os.fstat(item)
                                if not stat.S_ISREG(st.st_mode) or st.st_size > self.MAX_TEXT:
                                    continue
                                payload = os.read(item, self.MAX_TEXT + 1)
                                bytes_read += len(payload)
                            finally:
                                os.close(item)
                            if b"\x00" in payload or len(payload) > self.MAX_TEXT:
                                continue
                            try:
                                content = payload.decode("utf-8")
                            except UnicodeError:
                                continue
                            for lineno, line in enumerate(content.splitlines(), 1):
                                hay = line if case_sensitive else line.casefold()
                                if query in hay:
                                    hits.append({"path": rel, "line": lineno, "text": line[:400]})
                                    if len(hits) >= limit:
                                        truncated = True
                                        return
                    except OSError:
                        continue
        fd = self._directory_fd(path)
        try:
            walk(fd, "" if path == "." else "/".join(self.parts(path)) + "/", 0)
        finally:
            os.close(fd)
        return {"matches": hits, "scanned": scanned, "bytes_read": bytes_read, "truncated": truncated}

    def make_directory(self, path: str) -> dict:
        parts = self.parts(path)
        fd = self.parent_fd(parts)
        try:
            os.mkdir(parts[-1], mode=0o700, dir_fd=fd)
            os.fsync(fd)
        finally:
            os.close(fd)
        return {"created": True}

    def batch_read(self, paths: list[str]) -> dict:
        if not 1 <= len(paths) <= 16:
            raise ValueError("Batch accepts 1–16 paths")
        items, total = [], 0
        for path in paths:
            self.parts(path)
            try:
                result = self.read_text(path)
                if total + result["size"] > 256 * 1024:
                    items.append({"path": path, "status": "output_limit"})
                    continue
                total += result["size"]
                items.append({"path": path, "status": "ok", **result})
            except (OSError, ValueError, UnicodeError):
                items.append({"path": path, "status": "unavailable"})
        return {"items": items, "bytes_read": total}

    def batch_edit(self, edits: list[dict], coordinator, dry_run: bool = True) -> dict:
        """Preflight every CAS edit, then apply under the same advisory locks.
        Each file is replaced atomically; the entire batch is not a transaction.
        """
        from contextlib import ExitStack
        if not 1 <= len(edits) <= 16:
            raise ValueError("Batch accepts 1–16 edits")
        entries, names, size = [], set(), 0
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"path", "content", "expected_sha256"}:
                raise ValueError("Each edit requires path, content and expected_sha256")
            path = "/".join(self.parts(edit["path"]))
            content, expected = edit["content"], edit["expected_sha256"]
            if path in names or not isinstance(content, str):
                raise ValueError("Duplicate path or invalid content")
            if expected is not None and (not isinstance(expected, str) or len(expected) != 64
                    or any(c not in "0123456789abcdef" for c in expected)):
                raise ValueError("Invalid expected SHA-256")
            n = len(content.encode("utf-8"))
            if n > self.MAX_TEXT or size+n > 256*1024:
                raise ValueError("Batch input exceeds limits")
            size += n
            names.add(path)
            entries.append((path,content,expected))
        results = []
        with ExitStack() as stack:
            for path in sorted(names):
                stack.enter_context(coordinator.file(str(self.root), path))
            for path, content, expected in entries:
                status = "ready"
                try:
                    if expected is None:
                        parts = self.parts(path)
                        fd = self.parent_fd(parts)
                        try:
                            try:
                                os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
                                status = "exists"
                            except FileNotFoundError:
                                pass
                        finally:
                            os.close(fd)
                    else:
                        old = self.read_text(path)
                        if old["sha256"] != expected:
                            status = "hash_mismatch"
                except (OSError, ValueError, UnicodeError):
                    status = "unavailable"
                results.append({"path":path, "status":status})
            if any(r["status"] != "ready" for r in results):
                return {"phase":"preflight_failed","items":results,"applied":0}
            if dry_run:
                return {"phase":"dry_run","items":results,"applied":0}
            applied = 0
            for i,(path,content,expected) in enumerate(entries):
                try:
                    if expected is None:
                        self.write_text(path,content)
                    else:
                        self.replace_text(path,content,expected)
                    results[i]["status"] = "applied"
                    results[i]["sha256"] = hashlib.sha256(content.encode()).hexdigest()
                    applied += 1
                except (OSError, ValueError, UnicodeError):
                    results[i]["status"] = "failed"
                    for later in results[i+1:]:
                        later["status"] = "not_attempted"
                    return {"phase":"partial_failure","items":results,"applied":applied}
        return {"phase":"applied","items":results,"applied":applied}

    def read_text(self, path: str) -> dict:
        parts = self.parts(path)
        parent_fd = self.parent_fd(parts)
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise ValueError("Допускаются только обычные файлы")
                if st.st_size > self.MAX_TEXT:
                    raise ValueError("Файл превышает предел 64 КиБ")
                content = os.read(fd, self.MAX_TEXT + 1)
                if len(content) > self.MAX_TEXT:
                    raise ValueError("Файл превышает предел 64 КиБ")
                return {"content": content.decode("utf-8"), "size": len(content),
                        "sha256": hashlib.sha256(content).hexdigest()}
            finally:
                os.close(fd)
        finally:
            os.close(parent_fd)

    def write_text(self, path: str, content: str) -> dict:
        if not isinstance(content, str):
            raise ValueError("Требуется UTF-8 текст")
        payload = content.encode("utf-8")
        if len(payload) > self.MAX_TEXT:
            raise ValueError("Превышен предел 64 КиБ")
        parts = self.parts(path)
        parent_fd = self.parent_fd(parts)
        created = False
        try:
            fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
            created = True
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(payload)
                    output.flush()
                    os.fsync(output.fileno())
            except BaseException:
                if created:
                    os.unlink(parts[-1], dir_fd=parent_fd)
                raise
            return {"created": True, "size": len(payload)}
        finally:
            os.close(parent_fd)


    def replace_text(self, path: str, content: str, expected_sha256: str) -> dict:
        """Сменить содержимое одним rename после проверки хэша и типа файла.

        Проверка хэша оптимистическая: посторонние процессы, не использующие
        advisory locks, могут менять файл между последней проверкой и rename.
        """
        if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64 or
                any(c not in "0123456789abcdef" for c in expected_sha256)):
            raise ValueError("Требуется корректный SHA-256 текущего содержимого")
        if not isinstance(content, str):
            raise ValueError("Требуется UTF-8 текст")
        payload = content.encode("utf-8")
        if len(payload) > self.MAX_TEXT:
            raise ValueError("Размер текста превышает допустимый предел")
        parts = self.parts(path)
        parent_fd = self.parent_fd(parts)
        temp_name = None
        try:
            src_fd = os.open(
                parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent_fd,
            )
            try:
                current = os.fstat(src_fd)
                if not stat.S_ISREG(current.st_mode) or current.st_uid != os.getuid():
                    raise ValueError("Допускается заменять только собственные обычные файлы")
                if current.st_size > self.MAX_TEXT:
                    raise ValueError("Файл слишком велик")
                data = os.read(src_fd, self.MAX_TEXT + 1)
                if hashlib.sha256(data).hexdigest() != expected_sha256:
                    raise ValueError("Конфликт: файл изменился, требуется перечитать")
                if len(data) > self.MAX_TEXT:
                    raise ValueError("Файл слишком велик")
                # Запрещаем замену, если файл или метаданные поменялись с момента чтения.
                latest = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
                if ((latest.st_ino, latest.st_mtime_ns, latest.st_size, latest.st_dev) !=
                        (current.st_ino, current.st_mtime_ns, current.st_size, current.st_dev)):
                    raise ValueError("Конфликт изменения файла")
                temp_name = ".openremote-" + secrets.token_hex(16)
                tmp_fd = os.open(
                    temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600, dir_fd=parent_fd,
                )
                try:
                    os.fchmod(tmp_fd, stat.S_IMODE(current.st_mode) & 0o777)
                    with os.fdopen(tmp_fd, "wb") as out:
                        out.write(payload)
                        out.flush()
                        os.fsync(out.fileno())
                except BaseException:
                    # fdopen() владеет файловым дескриптором после создания.
                    raise
                latest = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
                if ((latest.st_ino, latest.st_mtime_ns, latest.st_size, latest.st_dev) !=
                        (current.st_ino, current.st_mtime_ns, current.st_size, current.st_dev)):
                    raise ValueError("Конфликт изменения файла")
                os.replace(temp_name, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                temp_name = None
                os.fsync(parent_fd)
                return {"replaced": True, "size": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest()}
            finally:
                os.close(src_fd)
        finally:
            if temp_name:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            os.close(parent_fd)
