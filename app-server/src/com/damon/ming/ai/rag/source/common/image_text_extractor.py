# app-server/src/com/damon/ming/ai/rag/source/common/image_text_extractor.py
"""
文档图片文本提取器 —— OCR + VLM 混合策略。

处理文档内嵌图片：
  1. 优先用 PaddleOCR 提取图片中的文字
  2. 若 OCR 结果过少（纯图表/流程图/照片），降级到 VLM 生成描述
  3. 两者结合返回可检索的纯文本

设计约束：
  - PaddleOCR 模型加载为类级别单例，避免重复加载
  - Ollama VLM 使用同步客户端（数据源运行在线程池中）
  - 所有方法均为同步接口，适配 ThreadPoolExecutor 环境
"""

import threading
from pathlib import Path

from src.com.damon.ming.corpus.file_naming import (
    embedded_image_name,
    image_source_directory_name,
    normalize_image_extension,
)
from src.com.damon.ming.log import pin

logger = pin("ImageTextExtractor")

# 类级别锁，保证 PaddleOCR 单例线程安全
_ocr_lock = threading.Lock()
_ocr_instance = None
_ocr_device: str | None = None

# PaddleOCR predictor 非线程安全：共享单例的推理必须串行执行
_ocr_infer_lock = threading.Lock()


def get_embedded_image_path(
    source_path: str,
    output_dir: str,
    source_sha256: str,
    position_name: str,
    position_number: int,
    image_number: int,
    extension: str,
) -> str:
    """构造按图片格式和来源文档分层的内嵌图片路径。"""
    normalized_extension = normalize_image_extension(extension)
    source_directory = (
        Path(output_dir)
        / normalized_extension
        / image_source_directory_name(source_path, source_sha256)
    )
    source_directory.mkdir(parents=True, exist_ok=True)
    return str(
        source_directory
        / embedded_image_name(
            position_name, position_number, image_number, normalized_extension
        )
    )


def configure_ocr(device: str) -> None:
    """在首次提取图片文字前注入 OCR 设备。"""
    global _ocr_device
    if device not in {"cpu", "gpu"}:
        raise ValueError("ocr.device 只支持 'cpu' 或 'gpu'")
    with _ocr_lock:
        if _ocr_device is not None and _ocr_device != device:
            raise RuntimeError("OCR 设备已配置，不能在运行中切换")
        _ocr_device = device


def _get_ocr():
    """获取 PaddleOCR 单例（懒加载，线程安全）。"""
    global _ocr_instance
    if _ocr_instance is None:
        with _ocr_lock:
            if _ocr_instance is None:
                device = _ocr_device
                if device is None:
                    raise RuntimeError("OCR 设备尚未配置")
                use_gpu = device == "gpu"
                if use_gpu:
                    import paddle

                    if not paddle.is_compiled_with_cuda():
                        raise RuntimeError(
                            "配置了 ocr.device=gpu，但当前 Paddle 未编译 CUDA 支持；"
                            "请安装兼容 CUDA 的 GPU 版 Paddle，或将配置改为 cpu"
                        )

                logger.info(f"[ImageTextExtractor] 初始化 PaddleOCR | device={device}")
                _ocr_instance = _create_ocr(use_gpu)
                logger.info("[ImageTextExtractor] PaddleOCR 初始化完成")
    return _ocr_instance


def _create_ocr(use_gpu: bool):
    """按 PaddleOCR 主版本构造 OCR 实例。

    当前依赖锁定 paddleocr 2.x，使用 2.x 初始化参数；
    检测到 3.x 时提前报出明确错误，避免升级后以参数错误形式静默失效。
    """
    import paddleocr
    from paddleocr import PaddleOCR

    version = str(getattr(paddleocr, "__version__", ""))
    major = version.split(".", 1)[0]
    if major.isdigit() and int(major) >= 3:
        raise RuntimeError(
            f"当前代码适配 PaddleOCR 2.x 接口，检测到 paddleocr {version}；"
            "请锁定 paddleocr<3，或适配 PaddleOCR 3.x 的 device/predict 接口后再升级"
        )
    return PaddleOCR(
        use_angle_cls=True,
        lang="ch",  # 中英文混合
        show_log=False,
        use_gpu=use_gpu,
    )


def _normalize_for_match(text: str) -> str:
    """去空白并统一全角/半角，用于判断 OCR 行是否已被 VLM 描述覆盖。"""
    import unicodedata

    normalized = unicodedata.normalize("NFKC", text)
    return "".join(normalized.split()).lower()


def _is_covered(line: str, vlm_norm: str, *, min_ratio: float = 0.8) -> bool:
    """OCR 行的大部分字符 n-gram 出现在 VLM 描述中即视为已覆盖。"""
    line_norm = _normalize_for_match(line)
    if not line_norm:
        return True
    if line_norm in vlm_norm:
        return True
    if len(line_norm) <= 3:
        return line_norm in vlm_norm
    grams = {line_norm[i : i + 2] for i in range(len(line_norm) - 1)}
    if not grams:
        return True
    hits = sum(1 for gram in grams if gram in vlm_norm)
    return hits / len(grams) >= min_ratio


def _merge_vlm_ocr(vlm_text: str, ocr_text: str) -> str:
    """VLM 描述在前；OCR 只保留未被描述覆盖的行，避免重复文本。"""
    if not ocr_text.strip():
        return vlm_text
    if not vlm_text.strip():
        return ocr_text
    vlm_norm = _normalize_for_match(vlm_text)
    kept_lines = [
        line
        for line in ocr_text.splitlines()
        if line.strip() and not _is_covered(line, vlm_norm)
    ]
    if not kept_lines:
        return vlm_text
    return f"{vlm_text}\n" + "\n".join(kept_lines)


def extract_image_text(image_path: str, vision_service=None) -> str:
    """从图片中提取可检索文本。

    策略：
      1. PaddleOCR 提取文字
      2. 提供 vision_service 时，OCR 文字作为上下文交给 VLM 生成描述；
         输出 = VLM 描述 + OCR 中未被描述覆盖的行；VLM 失败则回退 OCR 文字

    Args:
        image_path: 图片文件路径。
        vision_service: VisionService 能力对象（None 则仅 OCR）。

    Returns:
        提取的文本，无内容时返回空字符串。
    """
    ocr_text = _ocr_extract(image_path)
    if vision_service is None:
        return ocr_text

    try:
        vlm_text = vision_service.describe_image(image_path, ocr_text)
    except Exception as e:
        logger.exception(
            f"[ImageTextExtractor] VLM 描述失败: {image_path} | error={e!s}"
        )
        return ocr_text
    return _merge_vlm_ocr(vlm_text, ocr_text)


def extract_image_texts(
    image_paths: list[str],
    vision_service=None,
    vision_pool=None,
) -> list[str]:
    """批量提取：OCR 串行，VLM 并发，返回与 image_paths 等长的文本列表。

    Args:
        image_paths: 图片文件路径列表。
        vision_service: VisionService 能力对象（None 则仅 OCR）。
        vision_pool: VLM 并发线程池（None 则串行）。

    Returns:
        与 image_paths 顺序一致的文本列表；单张 VLM 失败回退该图的 OCR 结果。
    """
    ocr_texts = [_ocr_extract(path) for path in image_paths]
    if vision_service is None or not image_paths:
        return ocr_texts

    def _describe(index: int) -> str:
        path = image_paths[index]
        try:
            vlm_text = vision_service.describe_image(path, ocr_texts[index])
        except Exception as e:
            logger.exception(f"[ImageTextExtractor] VLM 描述失败: {path} | error={e!s}")
            return ocr_texts[index]
        return _merge_vlm_ocr(vlm_text, ocr_texts[index])

    if vision_pool is None:
        return [_describe(index) for index in range(len(image_paths))]
    return list(vision_pool.map(_describe, range(len(image_paths))))


class VisionImageExtractor:
    """图片文本提取门面：把 VisionService + VLM 并发池收敛为单一注入单元。

    由 RagChoreographer 装配（vision_service + vision 线程池）后交给
    DataSourceManager 分发给各数据源；service / pool 对数据源不可见：
      - service=None → 仅 OCR（cpu 设备或 VLM 未启用）
      - pool=None    → VLM 串行

    无参构造即 OCR-only 实例，供"未启用 VLM"的降级路径使用。
    """

    def __init__(self, vision_service=None, vision_pool=None):
        self._vision_service = vision_service
        self._vision_pool = vision_pool

    def extract_text(self, image_path: str) -> str:
        """单图文本提取（独立图片数据源用）。"""
        return extract_image_text(image_path, self._vision_service)

    def extract_texts(self, image_paths: list[str]) -> list[str]:
        """批量提取：OCR 串行，VLM 经 pool 并发，返回与入参等长的文本列表。"""
        return extract_image_texts(image_paths, self._vision_service, self._vision_pool)


def _ocr_extract(image_path: str) -> str:
    """PaddleOCR 提取图片文字。"""
    ocr = _get_ocr()
    try:
        with _ocr_infer_lock:
            result = ocr.ocr(image_path, cls=True)

        if not result or not result[0]:
            return ""

        lines: list[str] = []
        for line in result[0]:
            if line and len(line) >= 2:
                text = line[1][0] if line[1] else ""
                if text:
                    lines.append(text)

        return "\n".join(lines)

    except Exception as e:
        logger.exception(f"[ImageTextExtractor] OCR 失败: {image_path} | error={e!s}")
        return ""


def _extract_page_images_from_doc(
    doc,
    pdf_path: str,
    page_no: int,
    output_dir: str,
    pdf_sha256: str,
    image_paths: list[str],
) -> None:
    """从已打开的 PDF 文档提取指定页图片，结果追加到 image_paths。"""
    if page_no < 0 or page_no >= doc.page_count:
        return

    page = doc[page_no]
    images = page.get_images(full=True)
    seen_xrefs: set[int] = set()

    for img_info in images:
        xref = img_info[0]
        if xref in seen_xrefs:
            continue
        seen_xrefs.add(xref)

        base_image = doc.extract_image(xref)
        if not base_image:
            continue

        image_bytes = base_image["image"]
        ext = base_image.get("ext", "png")

        image_path = get_embedded_image_path(
            source_path=pdf_path,
            output_dir=output_dir,
            source_sha256=pdf_sha256,
            position_name="page",
            position_number=page_no + 1,
            image_number=len(image_paths) + 1,
            extension=ext,
        )

        with open(image_path, "wb") as f:
            f.write(image_bytes)

        image_paths.append(image_path)


def extract_images_from_pdf_page(
    pdf_path: str,
    page_no: int,
    output_dir: str,
    pdf_sha256: str,
    doc=None,
) -> list[str]:
    """从 PDF 指定页面提取图片，保存到磁盘。

    Args:
        pdf_path: PDF 文件路径。
        page_no: 页码（0-based）。
        output_dir: 图片保存目录。
        pdf_sha256: 来源 PDF 的 SHA256。
        doc: 已打开的 PDF 文档；传入时可复用，避免每页重复打开文件。

    Returns:
        保存的图片文件路径列表。
    """
    image_paths: list[str] = []
    try:
        if doc is not None:
            _extract_page_images_from_doc(
                doc, pdf_path, page_no, output_dir, pdf_sha256, image_paths
            )
        else:
            import pymupdf

            with pymupdf.open(pdf_path) as opened_doc:
                _extract_page_images_from_doc(
                    opened_doc, pdf_path, page_no, output_dir, pdf_sha256, image_paths
                )

    except Exception as e:
        logger.exception(
            f"[ImageTextExtractor] PDF 图片提取失败: {pdf_path} p{page_no + 1} | error={e!s}"
        )

    return image_paths


def extract_images_from_docx(
    document, output_dir: str, source_path: str, source_sha256: str
) -> list[tuple[str, int, str]]:
    """提取 DOCX 正文（含表格、文本框）中的图片及其段落序号和关系ID。

    Args:
        document: 已加载的 python-docx 文档。
        output_dir: 图片保存目录。
        source_path: DOCX 文件路径，用于生成来源目录名。
        source_sha256: DOCX 文件 SHA256，用于区分同名文档。

    Returns:
        (保存的图片路径, 0-based 段落序号, r:embed 关系ID) 列表。
        关系ID 供调用方将图片映射回文本框等嵌套容器。
    """
    images: list[tuple[str, int, str]] = []
    try:
        from docx.oxml.ns import qn

        body_paragraphs = list(document.element.body.iter(qn("w:p")))
        for paragraph_index, paragraph in enumerate(body_paragraphs):
            for image_index, image_element in enumerate(paragraph.xpath(".//a:blip")):
                relationship_id = image_element.get(qn("r:embed"))
                if not relationship_id:
                    continue
                image_part = document.part.related_parts.get(relationship_id)
                if image_part is None:
                    continue

                ext = Path(str(image_part.partname)).suffix.lstrip(".") or "png"
                image_path = get_embedded_image_path(
                    source_path=source_path,
                    output_dir=output_dir,
                    source_sha256=source_sha256,
                    position_name="paragraph",
                    position_number=paragraph_index + 1,
                    image_number=image_index + 1,
                    extension=ext,
                )
                with open(image_path, "wb") as image_file:
                    image_file.write(image_part.blob)
                images.append((image_path, paragraph_index, relationship_id))

    except Exception as e:
        logger.exception(
            f"[ImageTextExtractor] DOCX 图片提取失败: {source_path} | error={e!s}"
        )

    return images
