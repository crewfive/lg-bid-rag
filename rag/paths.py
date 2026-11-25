"""Portable paths. RAG_DATA_ROOT controls processed/documents; Chroma keeps its own setting."""
import os
from pathlib import Path

def data_root():
    configured = os.environ.get("RAG_DATA_ROOT", "").strip()
    if configured:
        return Path(configured).expanduser().absolute()
    chroma = os.environ.get("RAG_CHROMA_PATH", "").strip()
    if chroma:
        return Path(chroma).expanduser().absolute().parent
    raise ValueError("RAG_DATA_ROOT를 지정하세요. 예: C:/RAGData")

def data_path(relative=""):
    return data_root() / relative
