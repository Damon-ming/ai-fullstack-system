# app-server/src/com/damon/ming/router/corpus/service/corpus_cleanup_service.py
"""周期清理知识库中遗留的临时文件和文档提取图片。"""

import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from src.com.damon.ming.log import pin
from src.com.damon.ming.utils.time import now

logger = pin("app.background.corpus_cleanup")

_DAY = 24 * 60 * 60
_CLEANUP_TIMEZONE = timezone(timedelta(hours=8))
_USER_DIR = re.compile(r"\d+-.+")
_IMAGE_DIR = re.compile(r"(.+)_([0-9a-f]{8})")
_GENERATED_IMAGE = re.compile(r"(?:page|paragraph|slide)\d+_img\d+\.[a-z0-9]+")
_MODERN_DOCUMENTS = frozenset({".pdf", ".docx", ".pptx"})
_LEGACY_DOCUMENTS = frozenset({".doc", ".ppt"})
_REVIEW_LOCK = Lock()


class CorpusOrphanCleaner:
    """清理规则：北京时间每日 04:00 到期后扫描，删除超过 24 小时的 .tmp 和可确认的孤儿提取图片目录。

    实际在到点后的下一轮后台调度执行；启动时已到或超过 04:00 则安排次日。
    图片目录必须符合生成命名规则，来源文档不存在，目录中也只能包含生成图片。
    普通文件、近期文件以及来源关系不明确的目录都会保留。
    """

    def __init__(self, corpus_dir: str | Path, review_path: str | Path) -> None:
        self._root = Path(corpus_dir).resolve()
        self._review_path = Path(review_path).resolve()
        self._next_run_at = _next_cleanup_at(now())

    def run(self) -> None:
        # 调度器每五分钟轮询；到北京时间 04:00 后才执行完整扫描与文件哈希。
        current = now()
        if current < self._next_run_at:
            return

        cutoff = current.timestamp() - _DAY
        temporary_count = self._clean_temporary_files(cutoff)
        modern, legacy = self._collect_sources()
        image_count = self._clean_image_directories(cutoff, modern, legacy)
        # 成功后安排下一个 04:00；异常时保留到期时间，由调度器下一轮重试。
        self._next_run_at = _next_cleanup_at(now())
        logger.info(
            "知识库孤儿文件清理完成 | temporary=%d | image_directories=%d",
            temporary_count,
            image_count,
        )

    def _clean_temporary_files(self, cutoff: float) -> int:
        deleted = 0
        for directory, directory_names, file_names in os.walk(
            self._root, onerror=_raise_walk_error
        ):
            directory_names[:] = [
                name
                for name in directory_names
                if not (Path(directory) / name).is_symlink()
            ]
            for name in file_names:
                if not name.endswith(".tmp"):
                    continue
                path = Path(directory) / name
                if path.is_symlink() or path.stat().st_mtime >= cutoff:
                    continue
                try:
                    path.unlink()
                    deleted += 1
                    logger.info("已清理过期临时文件 | path=%s", path)
                    self._record_deletion(path, "expired_temporary_file", 1)
                except FileNotFoundError:
                    continue
                except OSError:
                    logger.exception("清理过期临时文件失败 | path=%s", path)
        return deleted

    def _collect_sources(
        self,
    ) -> tuple[dict[Path, set[tuple[str, str]]], dict[Path, set[str]]]:
        modern: dict[Path, set[tuple[str, str]]] = {}
        legacy: dict[Path, set[str]] = {}
        for directory, directory_names, file_names in os.walk(
            self._root, onerror=_raise_walk_error
        ):
            directory_names[:] = [
                name
                for name in directory_names
                if name.lower() != "images"
                and not (Path(directory) / name).is_symlink()
            ]
            for name in file_names:
                path = Path(directory) / name
                if path.is_symlink():
                    continue
                suffix = path.suffix.lower()
                if suffix not in _MODERN_DOCUMENTS | _LEGACY_DOCUMENTS:
                    continue
                owner = self._owner_for_path(path)
                source_name = _source_name(path)
                if suffix in _LEGACY_DOCUMENTS:
                    legacy.setdefault(owner, set()).add(source_name)
                else:
                    modern.setdefault(owner, set()).add((source_name, _sha8(path)))
        return modern, legacy

    def _clean_image_directories(
        self,
        cutoff: float,
        modern: dict[Path, set[tuple[str, str]]],
        legacy: dict[Path, set[str]],
    ) -> int:
        deleted = 0
        owners = [self._root]
        owners.extend(
            path
            for path in self._root.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and _USER_DIR.fullmatch(path.name)
        )
        all_modern = set().union(*modern.values()) if modern else set()
        all_legacy = set().union(*legacy.values()) if legacy else set()
        for owner in owners:
            images_dir = owner / "images"
            if not images_dir.is_dir() or images_dir.is_symlink():
                continue
            retained_modern = (
                all_modern if owner == self._root else modern.get(owner, set())
            )
            retained_legacy = (
                all_legacy if owner == self._root else legacy.get(owner, set())
            )
            for format_dir in images_dir.iterdir():
                if not format_dir.is_dir() or format_dir.is_symlink():
                    continue
                for source_dir in format_dir.iterdir():
                    match = _IMAGE_DIR.fullmatch(source_dir.name)
                    if not match or not source_dir.is_dir() or source_dir.is_symlink():
                        continue
                    source_name, sha8 = match.groups()
                    if (
                        source_name,
                        sha8,
                    ) in retained_modern or source_name in retained_legacy:
                        continue
                    entries = list(source_dir.iterdir())
                    if any(
                        not entry.is_file()
                        or entry.is_symlink()
                        or not _GENERATED_IMAGE.fullmatch(entry.name)
                        for entry in entries
                    ):
                        continue
                    newest = max(
                        [source_dir.stat().st_mtime]
                        + [entry.stat().st_mtime for entry in entries]
                    )
                    if newest >= cutoff:
                        continue
                    try:
                        shutil.rmtree(source_dir)
                        deleted += 1
                        logger.info("已清理孤儿图片目录 | path=%s", source_dir)
                        self._record_deletion(
                            source_dir,
                            "orphan_extracted_images",
                            len(entries),
                        )
                    except OSError:
                        logger.exception("清理孤儿图片目录失败 | path=%s", source_dir)
                try:
                    format_dir.rmdir()
                except OSError:
                    pass
            try:
                images_dir.rmdir()
            except OSError:
                pass
        return deleted

    def _record_deletion(self, path: Path, reason: str, item_count: int) -> None:
        """将成功删除的文件或目录追加为一条 JSONL review 记录。"""
        try:
            record = {
                "timestamp": now().isoformat(),
                "action": "deleted",
                "reason": reason,
                "path": path.relative_to(self._root).as_posix(),
                "item_count": item_count,
            }
            self._review_path.parent.mkdir(parents=True, exist_ok=True)
            with _REVIEW_LOCK, self._review_path.open("a", encoding="utf-8") as review:
                review.write(json.dumps(record, ensure_ascii=False) + "\n")
                review.flush()
        except OSError:
            logger.exception("写入后台清理 review 记录失败 | path=%s", path)

    def _owner_for_path(self, path: Path) -> Path:
        relative = path.relative_to(self._root)
        if len(relative.parts) >= 3 and _USER_DIR.fullmatch(relative.parts[0]):
            return self._root / relative.parts[0]
        return self._root


def _next_cleanup_at(current: datetime) -> datetime:
    """返回当前时刻之后的下一个北京时间 04:00。"""
    local = current.astimezone(_CLEANUP_TIMEZONE)
    scheduled = local.replace(hour=4, minute=0, second=0, microsecond=0)
    if scheduled <= local:
        scheduled += timedelta(days=1)
    return scheduled


def _source_name(path: Path) -> str:
    stem = re.sub(r"^[0-9a-fA-F]{32}_", "", path.stem)
    return re.sub(r"[^\w.-]+", "_", stem, flags=re.UNICODE).strip("._") or "document"


def _sha8(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()[:8]


def _raise_walk_error(error: OSError) -> None:
    raise error
