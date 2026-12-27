# app-server/src/com/damon/ming/ai/vision/vision_service.py
"""视觉模型能力：封装图片描述的提示词、编码与调用参数。"""

from pathlib import Path
from typing import Any

from src.com.damon.ming.ai.inference.inference_router import RoleInference
from src.com.damon.ming.utils import encode_base64

_VLM_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


class VisionService:
    """视觉模型调用能力：调用方只需给出图片路径（可选附上 OCR 文字作为上下文）。"""

    def __init__(
        self,
        inference: RoleInference,
        request_timeout: float,
        options: dict[str, Any],
        prompt: str,
        ocr_context_template: str,
    ) -> None:
        self._inference = inference
        self._request_timeout = request_timeout
        self._options = dict(options)
        self._prompt = prompt
        self._ocr_context_template = ocr_context_template

    def describe_image(self, image_path: str, ocr_text: str | None = None) -> str:
        """用当前 vision 模型生成图片描述文本（异常交给调用方处理）。

        Args:
            image_path: 图片文件路径。
            ocr_text: 图片 OCR 识别文字，作为上下文帮助模型准确引用图中文字。
        """
        mime = _VLM_MIME_BY_SUFFIX.get(Path(image_path).suffix.lower())
        if mime is None:
            raise ValueError(f"不支持的图片格式: {image_path}")

        with open(image_path, "rb") as f:
            image_bytes = f.read()
        b64_image = encode_base64(image_bytes)

        text_blocks: list[dict[str, str]] = []
        if ocr_text and ocr_text.strip():
            text_blocks.append(
                {
                    "type": "text",
                    "text": self._ocr_context_template.format(
                        ocr_text=ocr_text.strip()
                    ),
                }
            )
        text_blocks.append({"type": "text", "text": self._prompt})
        text_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64_image}"},
            }
        )

        messages = [{"role": "user", "content": text_blocks}]
        content = self._inference.generate_sync(
            messages,
            options=self._options,
            request_timeout=self._request_timeout,
        )
        return (content or "").strip()
