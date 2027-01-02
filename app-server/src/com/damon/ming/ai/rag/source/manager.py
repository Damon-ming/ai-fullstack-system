# app-server/src/com/damon/ming/ai/rag/source/manager.py
"""集中管理数据源配置、文件路由和文档加载。"""

import os
from pathlib import Path
from typing import ClassVar

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    IMAGE_PATHS,
    SOURCE_REF_ID,
)
from src.com.damon.ming.ai.rag.source import SourceConfig, resolve_source
from src.com.damon.ming.ai.rag.source.base import (
    IMAGES_DIR_NAME,
    BaseDataSource,
    SourceLoadError,
    SourceLoadResult,
)
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
    configure_ocr,
)
from src.com.damon.ming.ai.rag.source.office.common.legacy_office_converter import (
    LEGACY_OFFICE_EXTENSIONS,
    convert_legacy_office,
)
from src.com.damon.ming.ai.rag.source.office.common.options import (
    OfficeExtractOptions,
)
from src.com.damon.ming.ai.rag.source.params import OfficeSourceParams
from src.com.damon.ming.corpus.file_naming import (
    image_source_directory_name,
    is_user_directory,
)
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file

logger = pin("DataSourceManager")


class DataSourceManager:
    """按文件类型创建数据源，并统一提供目录和文件列表加载入口。"""

    _FIXED_EXTENSIONS: ClassVar[dict[str, frozenset[str]]] = {
        "csv": frozenset({".csv"}),
        "docx": frozenset({".doc", ".docx"}),
        "html": frozenset({".htm", ".html"}),
        "md": frozenset({".md"}),
        "pdf": frozenset({".pdf"}),
        "pptx": frozenset({".ppt", ".pptx"}),
        "xlsx": frozenset({".xls", ".xlsx"}),
    }

    def __init__(self) -> None:
        self._corpus_dir: Path | None = None
        self._config: SourceConfig | None = None
        self._vision = VisionImageExtractor()

    def initialize(
        self,
        corpus_dir: Path,
        config: dict[str, object],
        *,
        vision_extractor: VisionImageExtractor | None = None,
    ) -> None:
        """初始化知识库目录和数据源配置。

        vision_extractor 是 RagChoreographer 装配的图片文本提取门面
        （VisionService + VLM 并发池）；仅在 ocr.device=gpu 时启用 VLM，
        cpu 设备降级为 OCR-only 实例。
        """
        if self._config is not None:
            raise RuntimeError("数据源管理器已经初始化")
        config = SourceConfig.parse(config)
        self._check_extension_conflicts(config)
        configure_ocr(config.ocr.device)
        self._vision = (
            vision_extractor
            if config.ocr.device == "gpu" and vision_extractor is not None
            else VisionImageExtractor()
        )
        # 去重阈值由持有配置的 manager 统一注入（device 同理），
        # 装配方无需感知该参数、无需预解析配置。
        self._vision.set_merge_min_ratio(config.ocr.merge_min_ratio)
        self._corpus_dir = Path(corpus_dir)
        self._corpus_dir.mkdir(parents=True, exist_ok=True)
        self._config = config

    def load_directory(self) -> SourceLoadResult:
        """扫描目录一次，并将受支持的文件交给对应数据源解析。"""
        self._ensure_initialized()
        root_dir = self._corpus_dir
        if root_dir is None:
            raise RuntimeError("数据源管理器尚未初始化")

        file_paths: list[str] = []
        for root, directory_names, file_names in os.walk(root_dir):
            # 该目录保存 PDF、DOCX、PPTX 解析出的内嵌图片，不能再作为独立图片重复入库。
            directory_names[:] = [
                directory_name
                for directory_name in directory_names
                if directory_name.lower() != IMAGES_DIR_NAME
            ]
            file_paths.extend(str(Path(root) / file_name) for file_name in file_names)
        # os.walk 顺序依赖文件系统；排序保证扫描、分块和向量顺序可复现。
        file_paths.sort()
        return self.load_files(file_paths)

    def load_files(self, file_paths: list[str]) -> SourceLoadResult:
        """按扩展名分发指定文件，返回成功文档与逐文件错误。"""
        config = self._ensure_initialized()
        root = self._corpus_dir
        if root is None:
            raise RuntimeError("数据源管理器尚未初始化")
        files_by_engine = self._group_file_paths(file_paths)
        documents: list[Document] = []
        errors: list[SourceLoadError] = []

        for engine, paths in files_by_engine.items():
            paths_by_folder: dict[Path, list[str]] = {}
            for file_path in paths:
                folder = (
                    self._source_folder_for_file(file_path)
                    if engine in {"docx", "pdf", "pptx", "xlsx"}
                    else root.resolve()
                )
                paths_by_folder.setdefault(folder, []).append(file_path)

            for folder, folder_paths in paths_by_folder.items():
                source = resolve_source(engine)(
                    str(folder), **self._engine_config(engine, config)
                )
                paths_with_suffix = [
                    (file_path, Path(file_path).suffix.lower())
                    for file_path in folder_paths
                ]
                modern_paths = [
                    file_path
                    for file_path, suffix in paths_with_suffix
                    if suffix not in LEGACY_OFFICE_EXTENSIONS
                ]
                if modern_paths:
                    result = source.load_files(modern_paths)
                    documents.extend(result.documents)
                    errors.extend(result.errors)

                for file_path, suffix in paths_with_suffix:
                    if suffix not in LEGACY_OFFICE_EXTENSIONS:
                        continue
                    documents.extend(
                        self._load_legacy_office_file(
                            engine, file_path, source, config, errors
                        )
                    )
        return SourceLoadResult(documents=documents, errors=errors)

    def _source_folder_for_file(self, file_path: str) -> Path:
        """让用户上传文件的解析产物落在其用户目录下。"""
        root = self._corpus_dir
        if root is None:
            raise RuntimeError("数据源管理器尚未初始化")
        root = root.resolve()
        try:
            relative = Path(file_path).resolve().relative_to(root)
        except ValueError:
            return root
        if len(relative.parts) >= 3 and is_user_directory(relative.parts[0]):
            return root / relative.parts[0]
        return root

    @staticmethod
    def _load_legacy_office_file(
        engine: str,
        file_path: str,
        source: BaseDataSource,
        config: SourceConfig,
        errors: list[SourceLoadError],
    ) -> list[Document]:
        """转换并解析旧版 Office，同时把文档身份恢复为原始文件。"""
        original_path = Path(file_path).resolve()
        try:
            with convert_legacy_office(
                original_path,
                config.legacy_office.conversion_timeout,
            ) as converted_path:
                result = source.load_files([str(converted_path)])

            if result.errors:
                first = result.errors[0]
                errors.append(
                    SourceLoadError(
                        file_path=str(original_path),
                        reason=first.reason,
                        error=first.error,
                    )
                )
                return []

            documents = result.documents
            original_sha256 = sha256_file(str(original_path))
            for document in documents:
                document.metadata.update(
                    {
                        FILE_NAME: original_path.name,
                        FILE_PATH: str(original_path),
                        FILE_SHA256: original_sha256,
                        SOURCE_REF_ID: original_sha256,
                    }
                )
            DataSourceManager._normalize_legacy_image_paths(
                documents, original_path, original_sha256
            )
            return documents
        except Exception as exc:
            logger.exception(
                f"[DataSourceManager] 旧版 Office 文件转换或解析失败 | "
                f"engine={engine} | file={original_path}"
            )
            errors.append(
                SourceLoadError(
                    file_path=str(original_path),
                    reason="parse_failed",
                    error=str(exc),
                )
            )
            return []

    @staticmethod
    def _normalize_legacy_image_paths(
        documents: list[Document],
        original_path: Path,
        original_sha256: str,
    ) -> None:
        """将旧版 Office 转换产物的图片目录更名为原始文件身份并更新 metadata。"""
        target_dir_name = image_source_directory_name(original_path, original_sha256)
        relocated: dict[Path, Path] = {}

        def relocate_image_path(image_path: str) -> str:
            path = Path(image_path)
            old_source_dir = path.parent
            if old_source_dir.name == target_dir_name:
                return image_path
            new_source_dir = relocated.get(old_source_dir)
            if new_source_dir is None:
                new_source_dir = old_source_dir.with_name(target_dir_name)
                if old_source_dir.is_dir():
                    new_source_dir.mkdir(parents=True, exist_ok=True)
                    for entry in old_source_dir.iterdir():
                        if entry.is_file():
                            entry.replace(new_source_dir / entry.name)
                    try:
                        old_source_dir.rmdir()
                    except OSError:
                        pass
                relocated[old_source_dir] = new_source_dir
            return str(new_source_dir / path.name)

        for document in documents:
            images = document.metadata.get(IMAGE_PATHS)
            if not isinstance(images, list):
                continue
            document.metadata[IMAGE_PATHS] = [
                relocate_image_path(str(image_path))
                if isinstance(image_path, (str, Path))
                else image_path
                for image_path in images
            ]

    def _check_extension_conflicts(self, config: SourceConfig) -> None:
        """检测配置扩展名与固定扩展名冲突或配置间重复，输出告警而非静默忽略。"""
        fixed_owner = {
            extension: engine
            for engine, extensions in self._FIXED_EXTENSIONS.items()
            for extension in extensions
        }
        configured_owner: dict[str, str] = {}
        for engine, extensions in (
            ("image", config.image.extensions),
            ("text", config.text.extensions),
        ):
            for extension in sorted(extensions):
                if extension in fixed_owner:
                    logger.warning(
                        "[DataSourceManager] 扩展名与固定扩展名冲突，配置项被忽略 | "
                        "engine=%s | extension=%s | fixed_engine=%s",
                        engine,
                        extension,
                        fixed_owner[extension],
                    )
                    continue
                owner = configured_owner.get(extension)
                if owner is not None:
                    logger.warning(
                        "[DataSourceManager] 扩展名重复配置，后者被忽略 | "
                        "extension=%s | kept_engine=%s | ignored_engine=%s",
                        extension,
                        owner,
                        engine,
                    )
                    continue
                configured_owner[extension] = engine

    def get_extension_engine_map(self) -> dict[str, str]:
        """返回当前 source 配置使用的扩展名到数据源类型映射。"""
        config = self._ensure_initialized()
        extension_engine_map = {
            extension: engine
            for engine, extensions in self._FIXED_EXTENSIONS.items()
            for extension in extensions
        }
        for engine, extensions in (
            ("image", config.image.extensions),
            ("text", config.text.extensions),
        ):
            for extension in extensions:
                extension_engine_map.setdefault(extension.lower(), engine)
        return extension_engine_map

    def _group_file_paths(self, file_paths: list[str]) -> dict[str, list[str]]:
        engine_by_extension = self.get_extension_engine_map()
        grouped: dict[str, list[str]] = {}
        for file_path in file_paths:
            extension = Path(file_path).suffix.lower()
            engine = engine_by_extension.get(extension)
            if engine is not None:
                grouped.setdefault(engine, []).append(file_path)
        return grouped

    @staticmethod
    def _office_options(
        params: OfficeSourceParams,
        vision: VisionImageExtractor,
    ) -> OfficeExtractOptions:
        """把 office 公共配置（source.yaml office 节点）+ 视觉提取门面打包为注入参数。"""
        return OfficeExtractOptions(
            include_images=params.include_images,
            include_comments=params.include_comments,
            comment_context_prefix=params.comment_context_prefix,
            comment_reply_prefix=params.comment_reply_prefix,
            image_prefix=params.image_prefix,
            vision=vision,
        )

    def _engine_config(self, engine: str, config: SourceConfig) -> dict:
        """将已加载的不可变配置注入本次调用使用的数据源实例。"""
        vision = self._vision
        configs = {
            "csv": {"batch_rows": config.csv.batch_rows},
            "docx": {
                "include_tables": config.doc.include_tables,
                "nested_table_owner_label": config.doc.nested_table_owner_label,
                "office": self._office_options(config.doc, vision),
            },
            "html": {
                "include_links": config.html.include_links,
                "include_tables": config.html.include_tables,
                "image_prefix": config.html.image_prefix,
                "nested_table_owner_label": (config.html.nested_table_owner_label),
            },
            "image": {
                "supported_extensions": config.image.extensions,
                "vision": vision,
            },
            "pptx": {
                "include_tables": config.pptx.include_tables,
                "include_notes": config.pptx.include_notes,
                "notes_prefix": config.pptx.notes_prefix,
                "slide_source_prefix": config.pptx.slide_source_prefix,
                "office": self._office_options(config.pptx, vision),
            },
            "pdf": {
                "include_images": config.pdf.include_images,
                "min_avg_chars_per_page": config.pdf.min_avg_chars_per_page,
                "dpi": config.pdf.dpi,
                "image_prefix": config.pdf.image_prefix,
                "include_comments": config.pdf.include_comments,
                "comment_context_prefix": config.pdf.comment_context_prefix,
                "include_annots": config.pdf.include_annots,
                "text_annot_prefix": config.pdf.text_annot_prefix,
                "vision": vision,
            },
            "text": {
                "supported_extensions": config.text.extensions,
            },
            "xlsx": {
                "batch_rows": config.xlsx.batch_rows,
                "sheet_source_prefix": config.xlsx.sheet_source_prefix,
                "office": self._office_options(config.xlsx, vision),
            },
        }
        return configs.get(engine, {})

    def _ensure_initialized(self) -> SourceConfig:
        if self._config is None or self._corpus_dir is None:
            raise RuntimeError("数据源管理器尚未初始化")
        return self._config
