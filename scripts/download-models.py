# scripts/download-models.py
"""
scripts/download-models.py —— 一键下载所有 AI 模型（Python 版，支持 Windows/Linux/macOS）

用法：
    python scripts/download-models.py                # 下载全部
    python scripts/download-models.py --inference    # 仅下载推理模型
    python scripts/download-models.py --vlm          # 仅下载 VLM 模型
    python scripts/download-models.py --embedding    # 仅 Embedding 模型
    python scripts/download-models.py --rerank       # 仅 Rerank 模型

配置：
    MODEL_ROOT_DIR 必须在项目根目录 .env 中配置，作为模型下载目录
    下载镜像固定使用 https://hf-mirror.com
"""

import argparse
import shutil
import sys
from pathlib import Path

HF_ENDPOINT = "https://hf-mirror.com"

# ── 模型清单 ──────────────────────────────────────────────────────
# 格式: (HuggingFace repo_id, 本地子目录, 描述)

# 推理模型统一维护在一个清单中，按需切换的模型也放在这里。
INFERENCE_MODELS = [
    (
        "Qwen/Qwen2.5-1.5B-Instruct",
        "inference/Qwen2.5-1.5B-Instruct",
        "主推理模型 (1.5B)",
    ),
    (
        "Qwen/Qwen2.5-0.5B-Instruct",
        "inference/Qwen2.5-0.5B-Instruct",
        "摘要模型 (0.5B)",
    ),
    ("Qwen/Qwen3Guard-Gen-0.6B", "inference/Qwen3Guard-Gen-0.6B", "护栏模型 (0.6B)"),
    (
        "Qwen/Qwen2.5-14B-Instruct",
        "inference/Qwen2.5-14B-Instruct",
        "主推理模型 (14B)",
    ),
    (
        "Qwen/Qwen2.5-3B-Instruct",
        "inference/Qwen2.5-3B-Instruct",
        "摘要模型 (3B)",
    ),
    (
        "Qwen/Qwen2.5-32B-Instruct-AWQ",
        "inference/Qwen2.5-32B-Instruct-AWQ",
        "专用摘要模型 (32B AWQ 4-bit)",
    ),
    (
        "Qwen/Qwen3-30B-A3B-Instruct-2507",
        "inference/Qwen3-30B-A3B-Instruct-2507",
        "摘要试用模型 (30B-A3B Instruct 2507)",
    ),
    # 保留 72B AWQ 下载项供后续切回时手动启用。
    # (
    #     "Qwen/Qwen2.5-72B-Instruct-AWQ",
    #     "inference/Qwen2.5-72B-Instruct-AWQ",
    #     "专用摘要模型 (72B AWQ 4-bit)",
    # ),
]

# VLM 模型：文档内嵌图片的语义描述（OCR 文字过少时的降级路径）。
VLM_MODELS = [
    (
        "Qwen/Qwen2.5-VL-3B-Instruct",
        "inference/Qwen2.5-VL-3B-Instruct",
        "VLM 图片描述模型 (3B)",
    ),
]

# embedding 使用 Hub 缓存目录，供容器中的模型服务和 app-server tokenizer 复用。
EMBEDDING_MODELS = [
    ("BAAI/bge-m3", "embedding", "BGE-M3 多语言嵌入"),
    ("Qwen/Qwen3-Embedding-4B", "embedding", "Qwen3 嵌入模型 (4B)"),
]

RERANK_MODELS = [
    (
        "BAAI/bge-reranker-v2-m3",
        "rerank/bge-reranker-v2-m3",
        "BGE-Reranker v2 M3（中英文重排）",
    ),
    (
        "Qwen/Qwen3-Reranker-4B",
        "rerank/Qwen3-Reranker-4B",
        "Qwen3 重排模型 (4B)",
    ),
]

DOWNLOAD_MARKER_NAME = ".initial-model-download-complete"


def get_download_manifest() -> str:
    """Return the unified model catalog so catalog changes trigger downloads."""
    models = [
        *INFERENCE_MODELS,
        *VLM_MODELS,
        *EMBEDDING_MODELS,
        *RERANK_MODELS,
    ]
    return "\n".join(f"{repo_id}:{local_subdir}" for repo_id, local_subdir, _ in models)


# ── 工具函数 ──────────────────────────────────────────────────────


def get_models_dir() -> Path:
    """严格读取项目根目录 .env 的 MODEL_ROOT_DIR 作为模型下载目录。"""
    model_root_dir = _read_project_env("MODEL_ROOT_DIR")
    if not model_root_dir:
        raise ValueError(
            "项目根目录 .env 中必须配置非空的 MODEL_ROOT_DIR 作为模型下载目录。"
        )
    return _resolve_project_path(model_root_dir)


def _resolve_project_path(value: str) -> Path:
    """展开用户目录，并将相对路径按项目根目录解析。"""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    return path.resolve()


def _read_project_env(name: str) -> str | None:
    """读取项目根目录 .env 中的简单 KEY=VALUE 配置。"""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.is_file():
        return None

    for line in env_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() != name:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        return value or None
    return None


def download_hf_model(
    repo_id: str, local_subdir: str, desc: str, models_dir: Path, *, cache: bool = False
) -> bool:
    """下载或恢复模型；embedding 使用 Hub 缓存，其他模型使用固定目录。"""
    target = models_dir / local_subdir
    print(f"  [下载] {desc}\n        repo: {repo_id}\n        dest: {target}")
    try:
        from huggingface_hub import snapshot_download

        options = {"cache_dir" if cache else "local_dir": str(target)}
        snapshot_download(repo_id=repo_id, endpoint=HF_ENDPOINT, **options)
        print(f"  [完成] {desc}")
        return True
    except ImportError:
        print("  [失败] 请先安装依赖：python -m pip install huggingface-hub")
        return False
    except Exception as exc:
        print(f"  [失败] {desc}: {exc}")
        return False


def print_disk_space(path: Path) -> None:
    """打印磁盘可用空间。"""
    try:
        usage = shutil.disk_usage(path)
        avail_gib = usage.free / (1024**3)
        print(f"  可用空间: {avail_gib:.1f} GiB")
    except OSError:
        pass


# ── 下载任务 ──────────────────────────────────────────────────────


def download_category(title: str, models, download_fn) -> None:
    print(f"\n{'=' * 50}")
    print(f"  {title}")
    print(f"{'=' * 50}")
    for args in models:
        download_fn(*args)


def main():
    parser = argparse.ArgumentParser(description="AI Fullstack System 模型下载脚本")
    parser.add_argument("--all", action="store_true", help="下载全部模型")
    parser.add_argument("--inference", action="store_true", help="仅下载推理模型")
    parser.add_argument("--vlm", action="store_true", help="仅下载 VLM 模型")
    parser.add_argument(
        "--embedding", action="store_true", help="仅下载 Embedding 模型"
    )
    parser.add_argument("--rerank", action="store_true", help="仅下载 Rerank 模型")
    parser.add_argument(
        "--if-missing",
        action="store_true",
        help="仅在统一模型清单尚未成功下载时执行（供部署脚本使用）",
    )
    args = parser.parse_args()

    try:
        models_dir = get_models_dir()
    except ValueError as exc:
        parser.error(str(exc))

    if args.if_missing and (
        args.inference or args.vlm or args.embedding or args.rerank
    ):
        parser.error("--if-missing 不能与分类筛选参数同时使用")

    marker_path = models_dir / DOWNLOAD_MARKER_NAME
    manifest = get_download_manifest()
    if (
        args.if_missing
        and marker_path.is_file()
        and marker_path.read_text(encoding="utf-8") == manifest
    ):
        print(f"统一模型清单已完成下载，跳过: {models_dir}")
        return 0

    # 如果没有任何 --xxx 标记，下载全部
    no_filter = args.all or not (
        args.inference or args.vlm or args.embedding or args.rerank
    )

    print("=" * 60)
    print("  AI Fullstack System —— 模型一键下载")
    print(f"  模型目录: {models_dir}")
    print(f"  HF 镜像:  {HF_ENDPOINT}")
    print("=" * 60)

    # 创建目录
    for subdir in ["inference", "embedding", "rerank"]:
        (models_dir / subdir).mkdir(parents=True, exist_ok=True)

    print_disk_space(models_dir)

    results = {"success": 0, "fail": 0}

    # 定义下载器
    def _download(repo, subdir, desc, *, cache=False):
        r = download_hf_model(repo, subdir, desc, models_dir, cache=cache)
        results["success" if r else "fail"] += 1

    if no_filter or args.embedding:
        download_category(
            "Embedding 模型",
            EMBEDDING_MODELS,
            lambda *args: _download(*args, cache=True),
        )
    if no_filter or args.rerank:
        download_category("Rerank 模型", RERANK_MODELS, _download)
    if no_filter or args.inference:
        download_category("推理模型", INFERENCE_MODELS, _download)
    if no_filter or args.vlm:
        download_category("VLM 模型", VLM_MODELS, _download)
    print(f"\n{'=' * 60}")
    print(f"  下载完毕 —— 成功: {results['success']}  失败: {results['fail']}")
    print(f"{'=' * 60}")
    if results["fail"]:
        return 1
    if args.if_missing:
        marker_path.write_text(manifest, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
