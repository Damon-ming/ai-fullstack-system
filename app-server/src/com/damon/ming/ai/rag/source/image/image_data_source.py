# app-server/src/com/damon/ming/ai/rag/source/image/image_data_source.py
"""独立图片数据源：对图片执行 OCR 并生成可检索文档。"""

from pathlib import Path

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    CONTENT_TYPE,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
    ContentType,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import LocalDirectoryDataSource
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
)
from src.com.damon.ming.ai.rag.source.params import ImageSourceParams


@register_engine("image")
class LocalImageDataSource(LocalDirectoryDataSource):
    """使用项目现有 OCR 提取独立图片中的文字。"""

    _log_tag = "ImageDataSource"
    _logger_name = "LocalImageDataSource"
    _skip_warning = "跳过非图片/不存在文件"

    def __init__(
        self,
        folder_path: str,
        params: ImageSourceParams,
        vision: VisionImageExtractor | None = None,
    ) -> None:
        super().__init__(folder_path)
        self._extensions = tuple(params.extensions)
        self._vision = vision if vision is not None else VisionImageExtractor()

    def _process_single_file(self, file_path: str) -> list[Document]:
        """解析单张图片；没有识别出文字的图片不创建空文档。"""
        extracted_text = self._vision.extract_text(file_path).strip()
        if not extracted_text:
            # 无文字时返回空列表，由模板基类统一记录 reason="empty"
            return []

        file_sha256 = self._get_file_sha256(file_path)
        return [
            Document(
                text=extracted_text,
                metadata={
                    FILE_NAME: Path(file_path).name,
                    FILE_PATH: file_path,
                    FILE_SHA256: file_sha256,
                    SOURCE_REF_ID: file_sha256,
                    PAGE: 1,
                    TOTAL_PAGES: 1,
                    CONTENT_TYPE: ContentType.IMAGE_TEXT,
                },
            )
        ]
