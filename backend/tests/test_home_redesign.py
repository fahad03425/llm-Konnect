import os
import sys
import time
import pytest
import pandas as pd
from starlette.testclient import TestClient

from app.main import app
from app.home.config import is_home_redesign_enabled
from app.home.contention import ForegroundContentionTracker
from app.home.revisions import SourceRevisionTracker
from app.home.store import StructuredFactsStore, PublishedArtifactStore
from app.home.builder import HomeBuilder
from app.home.worker import HomeWorkerSupervisor


@pytest.fixture
def test_client():
    with TestClient(app) as client:
        yield client


def test_home_feature_flag_reversibility(monkeypatch, test_client):
    """Test that Home redesign can be toggled via KONNECT_HOME_REDESIGN_ENABLED."""
    try:
        monkeypatch.setenv("KONNECT_HOME_REDESIGN_ENABLED", "true")
        assert is_home_redesign_enabled() is True
        res_on = test_client.get("/api/home/catalog?domain=pharmacy")
        assert res_on.status_code == 200

        monkeypatch.setenv("KONNECT_HOME_REDESIGN_ENABLED", "false")
        assert is_home_redesign_enabled() is False
        res_off = test_client.get("/api/home/overview?source_path=db://PharmacyPOS&domain=pharmacy")
        assert res_off.status_code == 400
        assert "disabled" in res_off.json().get("detail", "").lower()
    finally:
        monkeypatch.undo()


def test_source_revision_tracker(tmp_path):
    """Test revision computation, sequence advancement, and restart reconciliation."""
    db_file = str(tmp_path / "test_revs.sqlite3")
    tracker = SourceRevisionTracker(db_path=db_file)

    # 1. File source revision
    sample_csv = tmp_path / "test.csv"
    sample_csv.write_text("order_id,amount\n1,100\n", encoding="utf-8")
    rev1 = tracker.get_source_revision(str(sample_csv), "retail")
    assert rev1.startswith("fil_")
    assert tracker.get_version_seq(str(sample_csv), "retail") == 1

    # Same file, unchanged mtime/size -> same revision
    rev1_again = tracker.get_source_revision(str(sample_csv), "retail")
    assert rev1_again == rev1

    # 2. Advance revision after modification
    sample_csv.write_text("order_id,amount\n1,100\n2,200\n", encoding="utf-8")
    rev2 = tracker.advance_source(str(sample_csv), "retail")
    assert rev2 != rev1
    assert tracker.get_version_seq(str(sample_csv), "retail") == 2

    # 3. Composite group revision
    grp_rev1 = tracker.get_source_revision("db://PharmacyPOS,inventory", "pharmacy")
    grp_rev1_again = tracker.get_source_revision("db://PharmacyPOS,inventory", "pharmacy")
    assert grp_rev1 == grp_rev1_again

    # Invalidate member of group
    tracker.advance_source("PharmacyPOS", "pharmacy")
    grp_rev2 = tracker.get_source_revision("db://PharmacyPOS,inventory", "pharmacy")
    assert grp_rev2 != grp_rev1

    # 4. Restart reconciliation
    reconciled = tracker.reconcile_on_restart()
    assert isinstance(reconciled, dict)


def test_structured_facts_and_artifact_store(tmp_path):
    """Test structured facts persistence and encrypted artifact store with ETags."""
    facts_dir = str(tmp_path / "facts")
    artifact_dir = str(tmp_path / "artifacts")
    facts_store = StructuredFactsStore(root_dir=facts_dir)
    artifact_store = PublishedArtifactStore(root_dir=artifact_dir)

    # 1. Save and load structured facts
    df_sample = pd.DataFrame({
        "BillNo": [101, 102],
        "GrossAmount": [500.0, 300.0],
        "BillDate": ["2026-03-01", "2026-03-02"]
    })
    facts_store.save_table("TestDB", "SalesHeader", df_sample)
    tables = facts_store.list_tables("TestDB")
    assert "SalesHeader" in tables
    loaded_df = facts_store.load_table("TestDB", "SalesHeader")
    assert len(loaded_df) == 2
    assert loaded_df["GrossAmount"].sum() == 800.0

    # 2. Save, load, and check published artifact
    artifact_data = {
        "status": "published",
        "revision": "rev_test_123",
        "source_data_timestamp": "2026-03-02T12:00:00Z",
        "published_at": "2026-03-02T12:05:00Z",
        "figures": {
            "kpis": {"total_revenue": {"value": 800.0, "unit": "PKR"}},
            "range_total_revenue": 800.0
        }
    }
    from app.home.revisions import home_revision_tracker
    rev = home_revision_tracker.get_source_revision("test_src", "pharmacy")
    artifact_data["revision"] = rev
    saved = artifact_store.publish("pharmacy", "test_src", rev, "28d", "daily", artifact_data)
    assert saved is True

    loaded_art = artifact_store.get_published("pharmacy", "test_src", rev, "28d", "daily")
    assert loaded_art is not None
    assert loaded_art["figures"]["range_total_revenue"] == 800.0

    # Check ETag computation
    etag = artifact_store.compute_etag(loaded_art)
    assert etag == f'"{rev}_28d_daily"'

    # Check last verified fallback
    last_verified = artifact_store.get_last_verified("pharmacy", "test_src", "28d", "daily")
    assert last_verified is not None
    assert last_verified["figures"]["range_total_revenue"] == 800.0


def test_home_builder_pharmacy_pos_accuracy():
    """Verify PharmacyPOS whole-database build directly from MSSQL structured facts without Chroma.
    Asserts KPI revenue and 28d chart total sum match 100% exactly (0.00 difference)."""
    source_path = "db://PharmacyPOS"
    domain = "pharmacy"
    range_preset = "28d"
    granularity = "daily"

    result = HomeBuilder.build_artifact(source_path, domain, range_preset, granularity)
    assert result is not None
    assert result["status"] == "published"
    figures = result["figures"]
    kpis = figures["kpis"]
    trend = figures["trend"]

    kpi_rev = kpis["total_revenue"]["value"]
    trend_rev_sum = sum(p["revenue"] for p in trend)

    # Both must match exactly for the same resolved date window
    assert kpi_rev > 0
    assert abs(kpi_rev - trend_rev_sum) < 0.01, f"KPI rev ({kpi_rev}) != Trend sum ({trend_rev_sum})"
    assert abs(figures["range_total_revenue"] - kpi_rev) < 0.01

    # Verify pharmacy expiry and quality status are populated
    assert "expiry" in figures and figures["expiry"] is not None
    assert "already_expired_value" in figures["expiry"]
    assert "quality_status" in figures
    assert figures["quality_status"]["valid_records"] > 0
    assert figures["quality_status"]["data_quality_score"] > 80


def test_home_builder_shopify_sales_csv_accuracy():
    """Verify Shopify sales dataset (60,000 rows CSV) build accuracy and KPI/Trend consistency."""
    source_path = "data/uploads/shopify_sales_dataset_ml_eda.csv"
    if not os.path.exists(source_path):
        pytest.skip("Shopify CSV dataset not found at expected path")

    domain = "ecommerce"
    range_preset = "28d"
    granularity = "daily"

    result = HomeBuilder.build_artifact(source_path, domain, range_preset, granularity)
    assert result is not None
    assert result["status"] == "published"
    figures = result["figures"]
    kpis = figures["kpis"]
    trend = figures["trend"]

    kpi_gmv = kpis["total_revenue"]["value"]
    trend_sum = sum(p["revenue"] for p in trend)

    assert kpi_gmv > 0
    assert abs(kpi_gmv - trend_sum) < 0.01, f"Shopify GMV ({kpi_gmv}) != Trend sum ({trend_sum})"
    assert figures["quality_status"]["valid_records"] == 60000


def test_home_worker_isolation_and_coalescing():
    """Verify single-concurrency, queue coalescing, and collapsing superseded jobs."""
    supervisor = HomeWorkerSupervisor()

    # 1. Coalescing identical jobs
    job1 = supervisor.enqueue_build("src_A", "pharmacy", "rev_1", "28d", "daily")
    job2 = supervisor.enqueue_build("src_A", "pharmacy", "rev_1", "28d", "daily")
    assert job1.job_id == job2.job_id
    with supervisor._lock:
        assert len(supervisor._queue) == 1

    # 2. Collapsing superseded jobs (newer revision for same source replaces older queued job)
    job3 = supervisor.enqueue_build("src_A", "pharmacy", "rev_2", "28d", "daily")
    assert job3.job_id != job1.job_id
    with supervisor._lock:
        assert len(supervisor._queue) == 1
        assert supervisor._queue[0].revision == "rev_2"

    # 3. Bounded queue capacity
    for i in range(15):
        supervisor.enqueue_build(f"src_uniq_{i}", "pharmacy", "rev_1", "28d", "daily")
    with supervisor._lock:
        assert len(supervisor._queue) <= 10


def test_foreground_contention_tracking():
    """Verify foreground tracker marks busy states for chat, reports, and ingestion."""
    tracker = ForegroundContentionTracker()
    assert tracker.is_busy() is False

    with tracker.track_chat():
        assert tracker.is_busy() is True
        assert tracker.get_status()["active_chat"] == 1

    assert tracker.is_busy() is False

    with tracker.track_report():
        assert tracker.is_busy() is True
        assert tracker.get_status()["active_report"] == 1

    assert tracker.is_busy() is False

    with tracker.track_ingestion():
        assert tracker.is_busy() is True
        assert tracker.get_status()["active_ingestion"] == 1

    assert tracker.is_busy() is False


def test_home_api_performance_and_conditional_reads(test_client):
    """Benchmark warm read (< 200 ms p95), cold ack (< 250 ms p95), and 304 conditional reads."""
    # Warm up client / ASGI pipeline
    test_client.get("/api/home/catalog?domain=pharmacy")

    # 1. Cold read acknowledgement latency
    cold_times = []
    for i in range(5):
        t0 = time.perf_counter()
        res_cold = test_client.get(
            f"/api/home/overview?source_path=db://new_unbuilt_{i}&domain=pharmacy&range_preset=28d&granularity=daily"
        )
        cold_times.append((time.perf_counter() - t0) * 1000)
        assert res_cold.status_code in (200, 202)
        if res_cold.status_code == 202:
            assert res_cold.headers.get("Retry-After") == "2"

    p95_cold = sorted(cold_times)[int(len(cold_times) * 0.95)]
    assert p95_cold < 250, f"Cold ack latency {p95_cold:.2f} ms exceeded 250 ms target"

    # 2. Warm read latency on PharmacyPOS
    # Ensure warm published artifact exists
    from app.home.store import home_artifact_store
    from app.home.revisions import home_revision_tracker
    rev = home_revision_tracker.get_source_revision("db://PharmacyPOS", "pharmacy")
    existing_art = home_artifact_store.get_published("pharmacy", "db://PharmacyPOS", rev, "28d", "daily")
    if not existing_art:
        built = HomeBuilder.build_artifact("db://PharmacyPOS", "pharmacy", "28d", "daily", revision=rev)
        home_artifact_store.publish("pharmacy", "db://PharmacyPOS", rev, "28d", "daily", built)

    warm_latencies = []
    for _ in range(10):
        t_start = time.perf_counter()
        res_warm = test_client.get(
            "/api/home/overview?source_path=db://PharmacyPOS&domain=pharmacy&range_preset=28d&granularity=daily"
        )
        warm_latencies.append((time.perf_counter() - t_start) * 1000)

    p95_warm = sorted(warm_latencies)[int(len(warm_latencies) * 0.95)]
    assert p95_warm < 200, f"Warm read p95 {p95_warm:.2f} ms exceeded 200 ms target"

    # 3. Conditional read with ETag
    if res_warm.status_code == 200:
        etag = res_warm.headers.get("ETag")
        if etag:
            t_cond = time.perf_counter()
            res_cond = test_client.get(
                "/api/home/overview?source_path=db://PharmacyPOS&domain=pharmacy&range_preset=28d&granularity=daily",
                headers={"If-None-Match": etag}
            )
            cond_ms = (time.perf_counter() - t_cond) * 1000
            assert res_cond.status_code == 304
            assert cond_ms < 50, f"Conditional 304 read {cond_ms:.2f} ms exceeded 50 ms"
