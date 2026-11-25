"""R2 source-summary retrieval; agency supplement and Agent selection are separate."""
from rag.r3 import retrieve as _retrieve

def retrieve(query, filters, top_k=5, *, method="vector", pool_size=20, manifest_path=None, vector_weight=1.0, bm25_weight=1.0, trace=None):
    return _retrieve(query, filters, top_k, method=method, pool_size=pool_size,
        manifest_path=manifest_path, vector_weight=vector_weight,
        bm25_weight=bm25_weight, trace=trace, _source="R2")
