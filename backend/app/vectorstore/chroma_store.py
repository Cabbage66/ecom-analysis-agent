from functools import lru_cache
from math import isfinite
from threading import Lock
from typing import TypedDict

import chromadb
from chromadb.api.types import Metadata, Where
from chromadb.errors import NotFoundError

from app.config import CHROMA_DIR, settings


class IndexDocument(TypedDict):
    """集合中的文档编号、检索文本及元数据。"""

    id: str
    text: str
    metadata: Metadata


_client_lock = Lock()


@lru_cache(maxsize=1)
def _create_client() -> chromadb.ClientAPI:
    """创建写入本地目录的 Chroma 客户端。"""
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def _get_client() -> chromadb.ClientAPI:
    """在当前进程中复用同一个客户端。"""
    # 串行完成首次创建，避免同时进来的请求各自初始化客户端。
    with _client_lock:
        return _create_client()


def _validate_vectors(vectors: list[list[float]], vector_size: int) -> None:
    """拒绝无法参与余弦比较的向量。"""
    if vector_size <= 0 or any(
        len(vector) != vector_size
        or not all(isfinite(value) for value in vector)
        or not any(vector)
        for vector in vectors
    ):
        raise ValueError("向量为空、维度不一致或数值无效，请检查向量模型")


def replace_documents(
    documents: list[IndexDocument],
    vectors: list[list[float]],
) -> int:
    """用当前文档和向量重建本项目的集合。"""
    if not documents or len(documents) != len(vectors):
        raise ValueError("文档不能为空，且文档与向量数量必须一致")

    vector_size = len(vectors[0])
    _validate_vectors(vectors, vector_size)
    client = _get_client()
    write_batch_size = client.get_max_batch_size()
    try:
        client.delete_collection(name=settings.CHROMA_COLLECTION)
    except NotFoundError:
        # 首次构建时还没有旧集合。
        pass

    metadata = {
        "model": settings.EMBEDDING_MODEL,
        "base_url": settings.EMBEDDING_BASE_URL.rstrip("/"),
        "vector_size": vector_size,
        "ready": False,
    }
    collection = client.create_collection(
        name=settings.CHROMA_COLLECTION,
        embedding_function=None,
        configuration={"hnsw": {"space": "cosine"}},
        metadata=metadata,
    )
    for start in range(0, len(documents), write_batch_size):
        end = start + write_batch_size
        batch = documents[start:end]
        # 同一位置的编号、文本、元数据与向量对应同一条文档。
        collection.add(
            ids=[item["id"] for item in batch],
            documents=[item["text"] for item in batch],
            metadatas=[item["metadata"] for item in batch],
            embeddings=vectors[start:end],
        )

    if collection.count() != len(documents):
        raise ValueError("Chroma 写入条数不一致，请重建索引")
    metadata["ready"] = True
    collection.modify(metadata=metadata)
    return len(documents)


class SearchHit(TypedDict):
    """供业务层回查的编号和相似度。"""

    id: int
    score: float


def open_collection() -> chromadb.Collection:
    """读取已建好的集合并校验向量模型配置。"""
    try:
        collection = _get_client().get_collection(
            name=settings.CHROMA_COLLECTION,
            embedding_function=None,
        )
    except NotFoundError as exc:
        raise ValueError("Chroma 索引不存在，请先重建索引") from exc

    metadata = collection.metadata or {}
    if metadata.get("ready") is not True:
        raise ValueError("Chroma 索引尚未构建完成，请重建索引")
    # 模型或距离配置变更后，需要重建索引。
    if (
        metadata.get("model") != settings.EMBEDDING_MODEL
        or metadata.get("base_url") != settings.EMBEDDING_BASE_URL.rstrip("/")
        or collection.configuration["hnsw"]["space"] != "cosine"
    ):
        raise ValueError("向量模型或索引配置已变更，请重建索引")
    return collection


class SearchHit(TypedDict):
    """供业务层回查的编号和相似度。"""

    id: int
    score: float


def open_collection() -> chromadb.Collection:
    """读取已建好的集合并校验向量模型配置。"""
    try:
        collection = _get_client().get_collection(
            name=settings.CHROMA_COLLECTION,
            embedding_function=None,
        )
    except NotFoundError as exc:
        raise ValueError("Chroma 索引不存在，请先重建索引") from exc

    metadata = collection.metadata or {}
    if metadata.get("ready") is not True:
        raise ValueError("Chroma 索引尚未构建完成，请重建索引")
    # 模型或距离配置变更后，需要重建索引。
    if (
        metadata.get("model") != settings.EMBEDDING_MODEL
        or metadata.get("base_url") != settings.EMBEDDING_BASE_URL.rstrip("/")
        or collection.configuration["hnsw"]["space"] != "cosine"
    ):
        raise ValueError("向量模型或索引配置已变更，请重建索引")
    return collection
