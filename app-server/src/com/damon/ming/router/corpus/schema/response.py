# app-server/src/com/damon/ming/router/corpus/schemas/bean.py
"""
知识库目录树 —— 请求/响应 Schema。

一个接口同时返回目录结构和文件属性，前端递归渲染即可。
文件节点自带 size / created_at，无需额外 corpus 列表。
"""

from pydantic import BaseModel, Field


class CorpusNode(BaseModel):
    """知识库目录树节点。

    type="directory" 时 children 非空；空目录不会放入响应；
    type="file" 时 children 为空列表，文件属性挂在节点上。
    """

    display_name: str = Field(
        ..., description="展示名称（文件名附加 SHA 前缀；目录名保持原样）"
    )
    type: str = Field(..., description="节点类型：directory | file")
    path: str = Field("", description="相对 knowldeges/ 的路径，用于前端定位")
    size: int = Field(0, description="文件大小（bytes），目录为 0")
    created_at: str = Field("", description="文件创建时间（ISO8601），目录为空")
    file_id: str | None = Field(None, description="文件 ID，仅文件节点有值")
    owner_id: int | None = Field(None, description="上传者用户 ID，仅文件节点有值")
    children: list["CorpusNode"] = Field(
        default_factory=list, description="子节点（仅 directory 类型）"
    )


class CorpusTreeData(BaseModel):
    """知识库目录树响应数据。"""

    root: CorpusNode | None = Field(
        None, description="目录树根节点；知识库为空时为 null"
    )


class CorpusFileDownloadData(BaseModel):
    """知识库文件下载数据。"""

    fileName: str
    contentBase64: str


class CorpusFilesDeleteData(BaseModel):
    """批量删除结果；失败项由前端保留并可重试。"""

    deleted_count: int
    failed_file_ids: list[str]
