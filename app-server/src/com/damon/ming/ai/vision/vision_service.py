# app-server/src/com/damon/ming/ai/vision/vision_service.py
"""视觉模型能力：封装图片描述的提示词、编码与调用参数。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.com.damon.ming.ai.inference.inference_gateway import RoleInference
from src.com.damon.ming.utils import encode_base64

_VLM_PROMPT = "请用中文描述这张图片的内容，包括所有可见的文字、数据、图表信息。"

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
    """视觉模型调用能力：调用方只需给出图片路径。"""

    def __init__(
        self,
        inference: RoleInference,
        request_timeout: float,
        options: dict[str, Any],
    ) -> None:
        self._inference = inference
        self._request_timeout = request_timeout
        self._options = dict(options)

    def describe_image(self, image_path: str) -> str:
        """用当前 vision 模型生成图片描述文本（异常交给调用方处理）。"""
        with open(image_path, "rb") as f:
            image_bytes = f.read()

        mime = _VLM_MIME_BY_SUFFIX.get(Path(image_path).suffix.lower(), "image/png")
        b64_image = encode_base64(image_bytes)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _VLM_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64_image}"},
                    },
                ],
            }
        ]
        content = self._inference.generate_sync(
            messages,
            options=self._options,
            request_timeout=self._request_timeout,
        )
        return (content or "").strip()
