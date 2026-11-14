"""
Home / Executive Overview Service.

Coordinates:
- Lightweight Home source catalog (independent of broad /api/files scan).
- Overview warm/cold reads with conditional ETag and last-verified preservation.
- Refresh orchestration, bounded background enqueuing, and status checks.
"""

import os
from typing import Dict, Any, Optional, List
from datetime import datetime

from app.core.config import settings
from app.ingestion.registry import file_registry
from app.ingestion.domain_scope import require_source_domain
from app.home.revisions import home_revision_tracker
from app.home.store import home_artifact_store, home_facts_store
from app.home.worker import home_worker

class HomeService:
    @staticmethod
    def get_catalog(domain: str) -> Dict[str, Any]:
        """
        Fast, lightweight source catalog for Home.
        Independent of broad filesystem scanning and vector store.
        """
        dom = domain.strip().lower()

        # 1. Registered database connections
        conns = [c for c in file_registry.list_db_connections() if c.domain == dom]
        unique_db_names = sorted([c.database_name for c in conns if c.database_name])

        whole_db_entries = [
            {
                "name": f"{db_name} (Whole Database)",
                "path": f"db://{db_name}",
                "kind": "whole_db",
                "dbName": db_name,
            }
            for db_name in unique_db_names
        ]

        # Consolidated DB entry if multiple exist
        all_db_entry = []
        if len(unique_db_names) > 1:
            all_db_entry = [
                {
                    "name": f"All Connected Databases ({len(unique_db_names)} DBs Consolidated)",
                    "path": "db://all",
                    "kind": "whole_db",
                    "dbName": "all",
                }
            ]

        db_datasets = [*all_db_entry, *whole_db_entries]

        # 2. Registered files and Shopify snapshots
        all_files = file_registry.list_files(domain=dom)
        file_datasets = []
        for f in all_files:
            fp = f.file_path or ""
            if f.source_type == "database" or fp.startswith("sql://") or fp.startswith("db://"):
                continue
            if fp.startswith("shopify://") or (f.file_size_bytes and f.file_size_bytes > 0):
                file_datasets.append({
                    "name": f.filename or os.path.basename(fp),
                    "path": fp,
                    "kind": "file",
                })

        return {
            "domain": dom,
            "db_datasets": db_datasets,
            "file_datasets": file_datasets,
        }

    @staticmethod
    def get_overview(
        source_path: str,
        domain: str,
        range_preset: str = "28d",
        granularity: str = "daily",
        client_revision: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Serves the published overview artifact.
        - Warm read: returns published artifact in < 20ms.
        - Conditional read: returns status: unchanged if client revision matches current.
        - Cold read: enqueues background worker build and returns bounded preparing response.
        """
        clean_path = (source_path or "").strip()
        if not clean_path:
            return {"status": "no_source", "domain": domain, "message": "No data source specified"}

        # Validate domain access
        require_source_domain(domain, path=clean_path)

        # Get authoritative committed revision
        current_rev = home_revision_tracker.get_source_revision(clean_path, domain)

        # Conditional read: return unchanged only if client's cached revision matches current AND range/granularity match
        expected_client_rev = f"{current_rev}_{range_preset}_{granularity}"
        if client_revision and client_revision == expected_client_rev:
            published = home_artifact_store.get_published(
                domain=domain,
                source_path=clean_path,
                revision=current_rev,
                range_preset=range_preset,
                granularity=granularity
            )
            if published:
                return {
                    "status": "unchanged",
                    "revision": current_rev,
                    "range_preset": range_preset,
                    "granularity": granularity,
                    "source_path": clean_path,
                    "domain": domain,
                }

        # 1. Warm read from published store
        published = home_artifact_store.get_published(
            domain=domain,
            source_path=clean_path,
            revision=current_rev,
            range_preset=range_preset,
            granularity=granularity
        )

        if published:
            return published

        # 2. Cold read / cache miss: enqueue background build
        job = home_worker.enqueue_build(
            source_path=clean_path,
            domain=domain,
            revision=current_rev,
            range_preset=range_preset,
            granularity=granularity
        )

        # Check if last verified artifact exists for fallback
        last_verified = home_artifact_store.get_last_verified(
            domain=domain,
            source_path=clean_path,
            range_preset=range_preset,
            granularity=granularity
        )
        if last_verified:
            last_verified["status"] = "preparing"
            last_verified["is_stale"] = True
            last_verified["active_job_id"] = job.job_id
            last_verified["retry_after"] = 2
            return last_verified

        # Initial cold preparing response
        return {
            "status": "preparing",
            "source_path": clean_path,
            "domain": domain,
            "revision": current_rev,
            "range_preset": range_preset,
            "granularity": granularity,
            "active_job_id": job.job_id,
            "retry_after": 2,
            "figures": None,
        }

    @staticmethod
    def refresh(
        source_path: str,
        domain: str,
        range_preset: str = "28d",
        granularity: str = "daily",
        force: bool = False
    ) -> Dict[str, Any]:
        """
        Manually trigger/request a refresh.
        Checks for new data, advances revision if changed or forced, and enqueues build.
        """
        clean_path = (source_path or "").strip()
        if not clean_path:
            return {"status": "no_source", "domain": domain}

        require_source_domain(domain, path=clean_path)

        if force:
            home_revision_tracker.advance_source(clean_path, domain)

        current_rev = home_revision_tracker.get_source_revision(clean_path, domain)

        job = home_worker.enqueue_build(
            source_path=clean_path,
            domain=domain,
            revision=current_rev,
            range_preset=range_preset,
            granularity=granularity
        )

        return {
            "status": "preparing",
            "job_id": job.job_id,
            "source_path": clean_path,
            "domain": domain,
            "revision": current_rev,
            "retry_after": 2,
        }

    @staticmethod
    def get_status(source_path: str, domain: str, job_id: Optional[str] = None) -> Dict[str, Any]:
        """Check status of active or recent build jobs."""
        clean_path = (source_path or "").strip()
        current_rev = home_revision_tracker.get_source_revision(clean_path, domain) if clean_path else ""

        if job_id:
            job = home_worker.get_job(job_id)
        else:
            job = home_worker.get_active_or_queued_job(clean_path, domain)

        if job:
            return {
                "status": job.status,
                "job_id": job.job_id,
                "source_path": job.source_path,
                "domain": job.domain,
                "revision": job.revision,
                "error": job.error,
                "retry_after": 2 if job.status in ("queued", "running") else 0,
            }

        # Check if already published
        published = home_artifact_store.get_published(domain, clean_path, current_rev)
        if published:
            return {
                "status": "ready",
                "source_path": clean_path,
                "domain": domain,
                "revision": current_rev,
                "retry_after": 0,
            }

        return {
            "status": "idle",
            "source_path": clean_path,
            "domain": domain,
            "revision": current_rev,
            "retry_after": 0,
        }

home_service = HomeService()

