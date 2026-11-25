from rag.paths import data_path
import hashlib
import json
from pathlib import Path

import chromadb

from rag.common import (
    EMBEDDING_MODEL,
    chroma_path,
    make_embedding_client,
)


def main():
    input_path = data_path('processed/r3_documents_reviewed.json')
    docs = json.loads(input_path.read_text(encoding="utf-8-sig"))

    if not docs:
        raise ValueError("검색용 데이터가 비어 있습니다.")

    ids = [doc["id"] for doc in docs]
    if len(ids) != len(set(ids)):
        raise ValueError("문서 ID가 중복됩니다.")

    for doc in docs:
        if not doc["text"].strip():
            raise ValueError(f"검색 문장이 비어 있습니다: {doc['id']}")
        for key, value in doc["metadata"].items():
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError(
                    f"metadata 값 확인 필요: {doc['id']} / {key}"
                )

    # 자료나 모델이 바뀌면 별도 컬렉션을 사용합니다.
    signature = json.dumps(
        {"model": EMBEDDING_MODEL, "documents": docs},
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:12]
    collection_name = f"r3_reviewed_{digest}"

    storage_path = Path(chroma_path("R3"))
    storage_path.mkdir(parents=True, exist_ok=True)

    db = chromadb.PersistentClient(path=str(storage_path))
    collection = db.get_or_create_collection(
        name=collection_name,
        embedding_function=None,
        metadata={"embedding_model": EMBEDDING_MODEL},
    )

    # 같은 자료로 재실행하면 이미 저장된 문서는 건너뜁니다.
    existing_ids = set(collection.get(include=[])["ids"])
    pending = [doc for doc in docs if doc["id"] not in existing_ids]

    print("입력 문서:", len(docs))
    print("컬렉션:", collection_name)
    print("이미 저장된 문서:", len(existing_ids))
    print("새로 임베딩할 문서:", len(pending))

    if pending:
        client = make_embedding_client()

        for start in range(0, len(pending), 16):
            batch = pending[start:start + 16]
            response = client.embeddings.create(
                model=EMBEDDING_MODEL,
                input=[doc["text"] for doc in batch],
            )
            vectors = [
                item.embedding
                for item in sorted(response.data, key=lambda item: item.index)
            ]

            collection.upsert(
                ids=[doc["id"] for doc in batch],
                documents=[doc["text"] for doc in batch],
                metadatas=[doc["metadata"] for doc in batch],
                embeddings=vectors,
            )
            print(f"저장 진행: {collection.count()}/{len(docs)}")

    saved_ids = set(collection.get(include=[])["ids"])
    if saved_ids != set(ids):
        raise RuntimeError("입력 문서와 저장된 문서 ID가 다릅니다.")

    # 다음 검색 코드에서 사용할 설정입니다.
    manifest_path = input_path.with_name("r3_index_manifest.json")
    manifest_path.write_text(
        json.dumps(
            {
                "collection_name": collection_name,
                "chroma_path": str(storage_path),
                "embedding_model": EMBEDDING_MODEL,
                "input_path": str(input_path),
                "document_count": collection.count(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("\n색인 완료:", collection.count(), "건")
    print("검색 설정 저장:", manifest_path)


if __name__ == "__main__":
    main()