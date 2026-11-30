import json
import sqlite3
from pathlib import Path
from typing import Any


# =========================================================
# SQLite 경로
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = PROJECT_ROOT / "data"

DB_PATH = DATA_DIR / "workflow_state.db"


# =========================================================
# DB 연결
# =========================================================

def _connect() -> sqlite3.Connection:

    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        DB_PATH,
        timeout=30,
    )

    connection.row_factory = (
        sqlite3.Row
    )

    return connection


# =========================================================
# DB 초기화
# =========================================================

def init_result_store() -> None:

    with _connect() as connection:

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_results (
                result_key TEXT PRIMARY KEY,
                bid_no TEXT NOT NULL,
                bid_order TEXT NOT NULL,
                business_id TEXT,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS human_reviews (
                result_key TEXT PRIMARY KEY,
                bid_no TEXT NOT NULL,
                bid_order TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS final_decisions (
                result_key TEXT PRIMARY KEY,
                bid_no TEXT NOT NULL,
                bid_order TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        connection.commit()


# =========================================================
# Agent 결과 저장
# =========================================================

def save_agent_result(
    result_key: str,
    data: dict[str, Any],
) -> None:

    bid_no = (
        data.get("bid_no")
        or ""
    )

    bid_order = (
        data.get("bid_order")
        or "000"
    )

    business_id = (
        data.get("business_id")
    )

    payload_json = json.dumps(
        data,
        ensure_ascii=False,
    )

    with _connect() as connection:

        connection.execute(
            """
            INSERT INTO agent_results (
                result_key,
                bid_no,
                bid_order,
                business_id,
                payload_json
            )
            VALUES (?, ?, ?, ?, ?)

            ON CONFLICT(result_key)
            DO UPDATE SET
                bid_no = excluded.bid_no,
                bid_order = excluded.bid_order,
                business_id = excluded.business_id,
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                result_key,
                bid_no,
                bid_order,
                business_id,
                payload_json,
            ),
        )

        connection.commit()


# =========================================================
# Agent 결과 조회
# =========================================================

def get_agent_result(
    result_key: str,
) -> dict[str, Any] | None:

    with _connect() as connection:

        row = connection.execute(
            """
            SELECT payload_json
            FROM agent_results
            WHERE result_key = ?
            """,
            (result_key,),
        ).fetchone()

    if row is None:
        return None

    return json.loads(
        row["payload_json"]
    )


# =========================================================
# Agent 결과 전체 목록 (최근 수정 순)
# =========================================================

def list_agent_results(
    limit: int = 50,
    offset: int = 0,
) -> list[tuple[str, dict[str, Any], str]]:
    """
    (result_key, payload, updated_at) 목록.
    화면의 분석 공고 목록에 사용한다.
    """

    with _connect() as connection:

        rows = connection.execute(
            """
            SELECT result_key, payload_json, updated_at
            FROM agent_results
            ORDER BY updated_at DESC, result_key
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()

    return [
        (
            row["result_key"],
            json.loads(row["payload_json"]),
            row["updated_at"],
        )
        for row in rows
    ]


# =========================================================
# 같은 공고번호의 Agent 결과 목록 (차수 무관)
# =========================================================

def find_agent_results_by_bid_no(
    bid_no: str,
) -> list[tuple[str, dict[str, Any]]]:
    """
    이전 공고의 분석 기록을 찾아
    에이전트 related_notices로 넘길 때 사용한다.
    """

    with _connect() as connection:

        rows = connection.execute(
            """
            SELECT result_key, payload_json
            FROM agent_results
            WHERE bid_no = ?
            ORDER BY bid_order
            """,
            (bid_no,),
        ).fetchall()

    return [
        (
            row["result_key"],
            json.loads(row["payload_json"]),
        )
        for row in rows
    ]


# =========================================================
# Agent 결과 일부 상태 수정
# =========================================================

def update_agent_result_fields(
    result_key: str,
    **fields: Any,
) -> dict[str, Any] | None:

    current = get_agent_result(
        result_key
    )

    if current is None:
        return None

    current.update(
        fields
    )

    save_agent_result(
        result_key,
        current,
    )

    return current


# =========================================================
# Human Review 저장
# =========================================================

def save_human_review(
    result_key: str,
    data: dict[str, Any],
) -> None:

    bid_no = (
        data.get("bid_no")
        or ""
    )

    bid_order = (
        data.get("bid_order")
        or "000"
    )

    payload_json = json.dumps(
        data,
        ensure_ascii=False,
    )

    with _connect() as connection:

        connection.execute(
            """
            INSERT INTO human_reviews (
                result_key,
                bid_no,
                bid_order,
                payload_json
            )
            VALUES (?, ?, ?, ?)

            ON CONFLICT(result_key)
            DO UPDATE SET
                bid_no = excluded.bid_no,
                bid_order = excluded.bid_order,
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                result_key,
                bid_no,
                bid_order,
                payload_json,
            ),
        )

        connection.commit()


# =========================================================
# Human Review 조회
# =========================================================

def get_human_review(
    result_key: str,
) -> dict[str, Any] | None:

    with _connect() as connection:

        row = connection.execute(
            """
            SELECT payload_json
            FROM human_reviews
            WHERE result_key = ?
            """,
            (result_key,),
        ).fetchone()

    if row is None:
        return None

    return json.loads(
        row["payload_json"]
    )
    
# =========================================================
# 최종 Human 결정 저장
# =========================================================

def save_final_decision(
    result_key: str,
    data: dict[str, Any],
) -> None:

    bid_no = (
        data.get("bid_no")
        or ""
    )

    bid_order = (
        data.get("bid_order")
        or "000"
    )

    payload_json = json.dumps(
        data,
        ensure_ascii=False,
    )

    with _connect() as connection:

        connection.execute(
            """
            INSERT INTO final_decisions (
                result_key,
                bid_no,
                bid_order,
                payload_json
            )
            VALUES (?, ?, ?, ?)

            ON CONFLICT(result_key)
            DO UPDATE SET
                bid_no = excluded.bid_no,
                bid_order = excluded.bid_order,
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                result_key,
                bid_no,
                bid_order,
                payload_json,
            ),
        )

        connection.commit()


# =========================================================
# 최종 Human 결정 조회
# =========================================================

def get_final_decision(
    result_key: str,
) -> dict[str, Any] | None:

    with _connect() as connection:

        row = connection.execute(
            """
            SELECT payload_json
            FROM final_decisions
            WHERE result_key = ?
            """,
            (result_key,),
        ).fetchone()

    if row is None:
        return None

    return json.loads(
        row["payload_json"]
    )