"""Offline R3 embedding limits, split fusion, and error diagnostics."""

from types import SimpleNamespace

from rag.common import RetrievalError
from rag.workflow.r3_node import search_r3
from rag.workflow.r3_tokens import MAX_EMBEDDING_TOKENS, embedding_encoding, split_query

FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129,
           "target_business_group_id": "BG-1"}


def run(pages, retrieve):
    return search_r3({"r1_qualification_pages": pages}, filters=FILTERS,
                     reference_path="references.json", retrieve=retrieve)


def page(text, condition="Q2"):
    return {"text": text, "query_ids": [condition]}


def hits(*ids):
    return [{"id": identifier, "text": identifier, "score": 1.0, "metadata": {}}
            for identifier in ids]


def test_encoding_uses_official_model_lookup(monkeypatch):
    import tiktoken
    import rag.workflow.r3_tokens as tokens

    expected = SimpleNamespace(name="cl100k_base")
    called = []
    monkeypatch.setattr(tokens, "_ENCODING", None)
    monkeypatch.setattr(tiktoken, "encoding_for_model",
                        lambda model: called.append(model) or expected)
    assert tokens.embedding_encoding() is expected
    assert called == ["text-embedding-3-small"]


def test_official_tokenizer_and_exact_boundary_keep_one_search():
    encoding = embedding_encoding()
    assert encoding.name == "cl100k_base"
    query = "a " * 8190 + "a"
    assert len(encoding.encode_ordinary(query)) == MAX_EMBEDDING_TOKENS
    calls = []
    result = run([page(query)], lambda text, *_args, **_kw: calls.append(text) or hits("a"))
    assert calls == [query]
    assert result["r3_query_status"]["Q2"] == [
        {"tokens": MAX_EMBEDDING_TOKENS, "attempts": 1, "outcome": "FOUND",
         "error": None, "errors": []}]


def test_over_limit_splits_at_pages_without_losing_text():
    encoding = embedding_encoding()
    first, second = "가나다 " * 2400, "마바사 " * 2400
    original = first + "\n" + second
    assert len(encoding.encode_ordinary(original)) > MAX_EMBEDDING_TOKENS
    chunks = split_query([first, second], encoding)
    assert len(chunks) > 1
    assert "".join(text for text, _ in chunks) == original
    assert all(tokens <= MAX_EMBEDDING_TOKENS for _, tokens in chunks)


def test_oversized_single_page_is_split_without_unicode_loss():
    encoding = embedding_encoding()
    original = "자격😀근거 " * 5000
    chunks = split_query([original], encoding)
    assert len(chunks) > 1
    assert "".join(text for text, _ in chunks) == original
    assert all(tokens <= MAX_EMBEDDING_TOKENS for _, tokens in chunks)


def test_split_chunks_fuse_within_condition_before_interleave(monkeypatch):
    import rag.workflow.r3_node as node

    monkeypatch.setattr(node, "split_query", lambda pages, _encoding: (
        [("part-1", 4), ("part-2", 4)] if pages == ["long"]
        else [("Q3", 2)]))
    calls = []

    def fake(query, *_args, **_kw):
        calls.append(query)
        return {"part-1": hits("a", "b", "c", "d", "e"),
                "part-2": hits("b", "f", "g", "h", "i"),
                "Q3": hits("j", "k", "l", "m", "n")}[query]

    result = run([page("long"), page("Q3", "Q3")], fake)
    assert calls == ["part-1", "part-2", "Q3"]
    assert [hit["id"] for hit in result["r3_hits"]] == ["b", "j", "a", "k", "f"]
    assert result["r3_condition_status"]["Q2"]["attempts"] == 2
    assert len(result["r3_hits"]) == 5


def test_split_condition_is_limited_to_five_before_global_merge():
    import rag.workflow.r3_node as node

    responses = {"part-1": hits("a", "b", "c", "d", "e"),
                 "part-2": hits("f", "g", "h", "i", "j")}
    merged = node._merge_condition_hits([responses["part-1"], responses["part-2"]])
    assert len(merged) == 5
    assert [hit["id"] for hit in merged] == ["a", "f", "b", "g", "c"]


def test_partial_chunk_failure_keeps_hits_and_error(monkeypatch):
    import rag.workflow.r3_node as node

    monkeypatch.setattr(node, "split_query", lambda *_args: [("first", 3), ("second", 4)])
    error = RetrievalError("R3", "config_error", "embedding request rejected")
    result = run([page("long")], lambda query, *_args, **_kw: hits("a") if query == "first" else (_ for _ in ()).throw(error))
    assert [hit["id"] for hit in result["r3_hits"]] == ["a"]
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
    assert result["r3_condition_status"]["Q2"]["error"] == error.to_state()
    assert result["r3_query_status"]["Q2"][1] == {
        "tokens": 4, "attempts": 1, "outcome": "FAILED", "error": error.to_state(),
        "errors": [error.to_state()]}


def test_all_chunks_fail_with_retryable_and_nonretryable_errors(monkeypatch):
    import rag.workflow.r3_node as node

    monkeypatch.setattr(node, "split_query", lambda *_args: [("first", 3), ("second", 4)])
    timeout = RetrievalError("R3", "timeout", "temporary")
    bad = RetrievalError("R3", "config_error", "bad input")
    calls = []

    def fake(query, *_args, **_kw):
        calls.append(query)
        raise timeout if query == "first" else bad

    result = run([page("long")], fake)
    assert calls == ["first", "first", "second"]
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"]["outcome"] == "FAILED"
    assert result["retrieval_status"]["r3"]["attempts"] == 3
    assert result["r3_query_status"]["Q2"][0]["attempts"] == 2
    assert result["r3_query_status"]["Q2"][0]["error"] == timeout.to_state()
    assert result["r3_query_status"]["Q2"][1]["error"] == bad.to_state()


def test_retry_success_keeps_first_error_in_chunk_diagnostics(monkeypatch):
    import rag.workflow.r3_node as node

    monkeypatch.setattr(node, "split_query", lambda *_args: [("first", 3)])
    timeout = RetrievalError("R3", "timeout", "temporary")
    calls = []

    def fake(*_args, **_kw):
        calls.append(1)
        if len(calls) == 1:
            raise timeout
        return hits("a")

    result = run([page("long")], fake)
    assert result["r3_hits"] == hits("a")
    assert result["r3_query_status"]["Q2"][0] == {
        "tokens": 3, "attempts": 2, "outcome": "FOUND", "error": None,
        "errors": [timeout.to_state()]}


def test_actual_split_search_keeps_all_query_text():
    original = "대기업 " * 5000
    calls = []
    result = run([page(original)], lambda query, *_args, **_kw: calls.append(query) or [])
    assert len(calls) > 1
    assert "".join(calls) == original.strip()
    assert all(item["tokens"] <= MAX_EMBEDDING_TOKENS
               for item in result["r3_query_status"]["Q2"])
    assert result["retrieval_status"]["r3"]["outcome"] == "EMPTY"


def test_tokenizer_failure_is_recorded_without_search(monkeypatch):
    import rag.workflow.r3_node as node

    monkeypatch.setattr(node, "embedding_encoding", lambda: (_ for _ in ()).throw(ConnectionError("encoding download")))
    result = run([page("자격")], lambda *_args, **_kw: (_ for _ in ()).throw(AssertionError("must not search")))
    status = result["retrieval_status"]["r3"]
    assert status["outcome"] == "FAILED" and status["attempts"] == 0
    assert status["error"]["source"] == "R3"
    assert status["error"]["reason"] == "config_error"
    assert "encoding download" in status["error"]["message"]
