"""Qwen3-Reranker causal-LM scoring, sharing the existing windowing logic."""

import threading

import torch
from src.com.damon.ming.ai.rag.rerank import register_reranker
from src.com.damon.ming.ai.rag.rerank.base_reranker import (
    BaseReranker,
    resolve_max_seq_len,
)
from src.com.damon.ming.ai.rag.rerank.cross_encoder_reranker import (
    CrossEncoderReranker,
)
from src.com.damon.ming.ai.rag.rerank.params import RerankerParams
from src.com.damon.ming.log import pin
from transformers import AutoModelForCausalLM, AutoTokenizer


class Qwen3RerankerModel:
    """Score each query/document pair by the final yes/no token probability."""

    _PREFIX = (
        "<|im_start|>system\n"
        "Judge whether the Document meets the requirements based on the Query and "
        'the Instruct provided. Note that the answer can only be "yes" or "no".'
        "<|im_end|>\n<|im_start|>user\n"
    )
    _SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    _INSTRUCTION = "Given a query, retrieve relevant passages that answer the query"
    # 手工拼接的模板与官方 chat template、BPE 跨边界合并可能产生 token 数偏差，
    # 该余量保证截断后的序列始终装得下完整的 Q&A 打分格式，非精确校验。
    _PROMPT_TOKEN_MARGIN = 16

    def __init__(self, params: RerankerParams) -> None:
        self.logger = pin("Qwen3RerankerModel")
        self.device = torch.device(
            params.device or ("cuda" if torch.cuda.is_available() else "cpu")
        )
        self.max_seq_len = resolve_max_seq_len(
            params.model_name, params.max_seq_len, self.logger
        )
        self.batch_size = params.batch_size
        self.tokenizer = AutoTokenizer.from_pretrained(
            params.model_name, padding_side="left"
        )
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        self._prefix_tokens = self.tokenizer.encode(
            self._PREFIX, add_special_tokens=False
        )
        self._suffix_tokens = self.tokenizer.encode(
            self._SUFFIX, add_special_tokens=False
        )
        self.pair_special_token_count = (
            len(self._prefix_tokens)
            + len(self._suffix_tokens)
            + len(
                self.tokenizer.encode(
                    f"<Instruct>: {self._INSTRUCTION}\n<Query>: \n<Document>: ",
                    add_special_tokens=False,
                )
            )
            + self._PROMPT_TOKEN_MARGIN
        )
        if self.max_seq_len <= self.pair_special_token_count:
            raise ValueError("Qwen3 reranker max_seq_len 小于提示词固定开销")

        dtype = torch.float16 if self.device.type == "cuda" else torch.float32
        self.logger.info(
            "加载 Qwen3 reranker: %s | device=%s", params.model_name, self.device
        )
        self.model = AutoModelForCausalLM.from_pretrained(
            params.model_name, dtype=dtype
        ).to(self.device)
        self.model.eval()
        self._false_id = self.tokenizer.convert_tokens_to_ids("no")
        self._true_id = self.tokenizer.convert_tokens_to_ids("yes")
        if (
            not isinstance(self._false_id, int)
            or not isinstance(self._true_id, int)
            or self._false_id == self._true_id
            or self._false_id == self.tokenizer.unk_token_id
            or self._true_id == self.tokenizer.unk_token_id
        ):
            raise ValueError("Qwen3 reranker tokenizer 缺少 yes/no token")
        self._infer_lock = threading.Lock()

    def score_pairs(
        self,
        query: str,
        texts: list[str],
        cancel_event: threading.Event | None = None,
    ) -> list[float]:
        scores: list[float] = []
        for start in range(0, len(texts), self.batch_size):
            if cancel_event is not None and cancel_event.is_set():
                return []
            batch_texts = texts[start : start + self.batch_size]
            pairs = [
                f"<Instruct>: {self._INSTRUCTION}\n<Query>: {query}\n<Document>: {document}"
                for document in batch_texts
            ]
            pair_tokens = self.tokenizer(
                pairs,
                padding=False,
                truncation=True,
                max_length=self.max_seq_len
                - len(self._prefix_tokens)
                - len(self._suffix_tokens),
                add_special_tokens=False,
            )["input_ids"]
            sequences = [
                self._prefix_tokens + tokens + self._suffix_tokens
                for tokens in pair_tokens
            ]
            with self._infer_lock:
                inputs = self.tokenizer.pad(
                    {"input_ids": sequences},
                    padding=True,
                    return_attention_mask=True,
                    return_tensors="pt",
                ).to(self.device)
                with torch.inference_mode():
                    logits = self.model(**inputs).logits[:, -1, :]
                    yes_no = logits[:, [self._false_id, self._true_id]].float()
                    batch_scores = torch.softmax(yes_no, dim=-1)[:, 1]
                scores.extend(batch_scores.cpu().tolist())
        return scores


@register_reranker("qwen3")
class Qwen3Reranker(CrossEncoderReranker):
    """Reuse section windows, headings, score aggregation, and top-k selection."""

    def __init__(self, params: RerankerParams) -> None:
        BaseReranker.__init__(self, params)
        self.logger = pin("Qwen3Reranker")
        self.model = Qwen3RerankerModel(params)
