"""概念快照同步契约测试：完整写正式、失败保留旧快照、按龄跳过。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from app.services import concept_sync


def _write_boards(root: Path) -> None:
    path = root / "ext_data" / "ext_gn_em" / "boards.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        {"code": ["BK001", "BK002"], "name": ["概念甲", "概念乙"]}
    ).write_parquet(path)


def _fake_page(*_args, **_kwargs) -> dict:
    return {
        "pages": 1,
        "data": [
            {
                "SECUCODE": "000001.SZ",
                "SECURITY_CODE": "000001",
                "SECURITY_NAME_ABBR": "平安银行",
                "NEW_BOARD_CODE": "BK001",
            },
            {
                "SECUCODE": "000001.SZ",
                "SECURITY_CODE": "000001",
                "SECURITY_NAME_ABBR": "平安银行",
                "NEW_BOARD_CODE": "BK002",
            },
        ],
    }


def _fake_partial_page(*_args, **_kwargs) -> dict:
    return {
        "pages": 1,
        "data": [
            {
                "SECUCODE": "000001.SZ",
                "SECURITY_CODE": "000001",
                "SECURITY_NAME_ABBR": "平安银行",
                "NEW_BOARD_CODE": "BK001",
            }
        ],
    }


def test_fetch_snapshot_complete_writes_official(tmp_path, monkeypatch) -> None:
    _write_boards(tmp_path)
    monkeypatch.setattr(concept_sync, "_fetch_page", _fake_page)
    meta = concept_sync.fetch_snapshot(tmp_path, rate=100, workers=1)

    assert meta["complete"] is True
    assert meta["written"] is True
    assert meta["boards_with_members"] == 2
    assert meta["stocks"] == 1
    assert meta["concepts"] == 2
    assert (tmp_path / "ext_data" / "ext_gn_em" / "part.parquet").exists()
    assert (tmp_path / "ext_data" / "ext_gn_em" / "meta.json").exists()
    assert not (tmp_path / "ext_data" / "ext_gn_em" / "part.partial.parquet").exists()


def test_incomplete_keeps_official_snapshot(tmp_path, monkeypatch) -> None:
    _write_boards(tmp_path)
    monkeypatch.setattr(concept_sync, "_fetch_page", _fake_page)
    concept_sync.fetch_snapshot(tmp_path, rate=100, workers=1)
    out = tmp_path / "ext_data" / "ext_gn_em"
    official_meta = (out / "meta.json").read_bytes()
    official_part = (out / "part.parquet").read_bytes()

    monkeypatch.setattr(concept_sync, "_fetch_page", _fake_partial_page)
    meta = concept_sync.fetch_snapshot(tmp_path, rate=100, workers=1)

    assert meta["complete"] is False
    assert meta["written"] is False
    assert meta["missing_boards"] == ["BK002:概念乙"]
    assert (out / "meta.json").read_bytes() == official_meta
    assert (out / "part.parquet").read_bytes() == official_part
    assert (out / "part.partial.parquet").exists()
    assert (out / "meta.partial.json").exists()
    partial_meta = json.loads((out / "meta.partial.json").read_text(encoding="utf-8"))
    assert partial_meta["complete"] is False


def test_sync_if_stale_skips_fresh_snapshot(tmp_path, monkeypatch) -> None:
    out = tmp_path / "ext_data" / "ext_gn_em"
    out.mkdir(parents=True, exist_ok=True)
    (out / "meta.json").write_text(json.dumps({
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "complete": True,
    }), encoding="utf-8")

    def _boom(*_args, **_kwargs):
        raise AssertionError("fresh snapshot should not fetch")

    monkeypatch.setattr(concept_sync, "_fetch_page", _boom)
    status = concept_sync.sync_if_stale(tmp_path, max_age_days=7)

    assert status["status"] == "skipped"
    assert status["written"] is False
    saved = json.loads((out / "sync_status.json").read_text(encoding="utf-8"))
    assert saved["status"] == "skipped"


def test_sync_if_stale_error_keeps_official_snapshot(tmp_path, monkeypatch) -> None:
    _write_boards(tmp_path)
    monkeypatch.setattr(concept_sync, "_fetch_page", _fake_page)
    concept_sync.fetch_snapshot(tmp_path, rate=100, workers=1)
    out = tmp_path / "ext_data" / "ext_gn_em"
    official_meta = (out / "meta.json").read_bytes()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(concept_sync, "_fetch_page", _boom)
    status = concept_sync.sync_if_stale(tmp_path, max_age_days=7, force=True)

    assert status["status"] == "error"
    assert status["written"] is False
    assert "network down" in status["message"]
    assert (out / "meta.json").read_bytes() == official_meta
    saved = json.loads((out / "sync_status.json").read_text(encoding="utf-8"))
    assert saved["status"] == "error"
