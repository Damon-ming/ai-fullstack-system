# app-server/src/com/damon/ming/router/upload/store/upload_enums.py
"""上传审计记录的 status 和 error_stage 枚举。

status 是粗粒度终态，error_stage 是细粒度失败原因分类。
两者均为字符串枚举，直接存入 upload_records 表。
"""

from enum import StrEnum


class UploadStatus(StrEnum):
    """upload_records.status —— 上传操作终态。"""

    PROCESSING = "processing"
    REJECTED = "rejected"
    FAILED = "failed"
    DUPLICATE = "duplicate"
    INDEXED = "indexed"
    DELETED = "deleted"


class UploadErrorStage(StrEnum):
    """upload_records.error_stage —— 失败原因分类标签。

    upload 运行时阶段（无前缀）与 bootstrap 启动恢复阶段（bootstrap_ 前缀）区分。
    磁盘删除结果通过后缀区分：无后缀=deleted，_tmp=转tmp，_disk_fail=彻底失败。
    """

    # ---- upload 运行时 ----
    REQUEST_VALIDATION = "request_validation"
    TYPE_VALIDATION = "type_validation"
    SIZE_VALIDATION = "size_validation"
    CONTENT_VALIDATION = "content_validation"
    PARSE = "parse"
    UPLOAD = "upload"
    REQUEST_CANCELLED = "request_cancelled"

    # ---- bootstrap 启动恢复：解析失败 ----
    BOOTSTRAP_PARSE_FAIL = "bootstrap_parse_fail"
    BOOTSTRAP_PARSE_FAIL_TMP = "bootstrap_parse_fail_tmp"
    BOOTSTRAP_PARSE_FAIL_DISK_FAIL = "bootstrap_parse_fail_disk_fail"

    # ---- bootstrap 启动恢复：缺 SHA ----
    BOOTSTRAP_MISSING_SHA = "bootstrap_missing_sha"
    BOOTSTRAP_MISSING_SHA_TMP = "bootstrap_missing_sha_tmp"
    BOOTSTRAP_MISSING_SHA_DISK_FAIL = "bootstrap_missing_sha_disk_fail"

    # ---- bootstrap 启动恢复：分块失败 ----
    BOOTSTRAP_SPLIT_FAIL = "bootstrap_split_fail"
    BOOTSTRAP_SPLIT_FAIL_TMP = "bootstrap_split_fail_tmp"
    BOOTSTRAP_SPLIT_FAIL_DISK_FAIL = "bootstrap_split_fail_disk_fail"

    # ---- bootstrap 启动恢复：入库失败 ----
    BOOTSTRAP_INDEX_FAIL = "bootstrap_index_fail"
    BOOTSTRAP_INDEX_FAIL_TMP = "bootstrap_index_fail_tmp"
    BOOTSTRAP_INDEX_FAIL_DISK_FAIL = "bootstrap_index_fail_disk_fail"

    # ---- bootstrap 启动恢复：磁盘文件缺失 ----
    BOOTSTRAP_DISK_MISSING = "bootstrap_disk_missing"
    BOOTSTRAP_DISK_MISSING_VECTOR = "bootstrap_disk_missing_vector"

    # ---- bootstrap 启动恢复：vectordb 操作失败 ----
    BOOTSTRAP_DELETE_VECTOR_FAIL = "bootstrap_delete_vector_fail"
    BOOTSTRAP_DELETE_DISK_FAIL = "bootstrap_delete_disk_fail"
    BOOTSTRAP_UPDATE_PATH_FAIL = "bootstrap_update_path_fail"


class DiscardResult(StrEnum):
    """_discard_file 磁盘清理结果。"""

    DELETED = "deleted"
    TMP = "tmp"
    FAILED = "failed"
    NOT_FOUND = "not_found"
