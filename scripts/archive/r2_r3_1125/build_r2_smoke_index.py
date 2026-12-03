from rag.paths import data_path
import hashlib
import json
from pathlib import Path

import chromadb
from rag.common import (
    chroma_path,
    make_embedding_client,
    EMBEDDING_MODEL,
)

INPUT = data_path('processed/r2_smoke_documents.json')
MANIFEST = data_path('processed/r2_smoke_index_manifest.json')


def main():
    documents = json.loads(INPUT.read_text(encoding="utf-8"))

    if len(documents) != 4:
        raise ValueError(f"입력 문서가 4건인지 확인하세요: {len(documents)}건")

    ids = [doc["id"] for doc in documents]
    if len(set(ids)) != len(ids):
        raise ValueError("중복 문서 ID가 있습니다.")

    # 자료나 모델이 바뀌면 별도 컬렉션 사용
    fingerprint = hashlib.sha256(
        (
            EMBEDDING_MODEL
            + json.dumps(documents, ensure_ascii=False, sort_keys=True)
        ).encode("utf-8")
    ).hexdigest()[:12]

    collection_name = f"r2_smoke_{fingerprint}"

    storage = Path(chroma_path("R2"))
    storage.mkdir(parents=True, exist_ok=True)

    db = chromadb.PersistentClient(path=str(storage))
    collection = db.get_or_create_collection(name=collection_name)

    existing_ids = set(collection.get()["ids"])
    pending = [doc for doc in documents if doc["id"] not in existing_ids]

    print("입력 문서:", len(documents))
    print("컬렉션:", collection_name)
    print("이미 저장된 문서:", len(existing_ids))
    print("새로 임베딩할 문서:", len(pending))

    if pending:
        client = make_embedding_client()
        response = client.embeddings.create(
            model=EMBEDDING_MODEL,
            input=[doc["text"] for doc in pending],
        )

        embeddings = [
            item.embedding
            for item in sorted(response.data, key=lambda item: item.index)
        ]

        collection.upsert(
            ids=[doc["id"] for doc in pending],
            documents=[doc["text"] for doc in pending],
            metadatas=[doc["metadata"] for doc in pending],
            embeddings=embeddings,
        )

    stored_ids = set(collection.get()["ids"])
    if stored_ids != set(ids):
        raise RuntimeError("저장된 문서 ID와 입력 문서 ID가 다릅니다.")

    manifest = {
        "source": "R2",
        "purpose": "후보 4건 소규모 검색 테스트",
        "input_file": str(INPUT),
        "chroma_path": str(storage),
        "collection_name": collection_name,
        "embedding_model": EMBEDDING_MODEL,
        "document_count": collection.count(),
        "rfp_publication_time_verified": False,
    }

    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n색인 완료:", collection.count(), "건")
    print("검색 설정 저장:", MANIFEST)


if __name__ == "__main__":
    main()