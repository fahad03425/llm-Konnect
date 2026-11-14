"""Separate opt-in staging API; never mounted by app.main or the live router."""
from dataclasses import dataclass
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import threading
from typing import Callable, Literal

from fastapi import FastAPI, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.analytics.selection_contract import RequestSelection, TimeSelection, GrainSelection, resolve, _validate, FINANCIAL, INVENTORY, inventory_capabilities
from app.analytics.planner_shadow import file_sha
from app.analytics.planner_response import response


class Submission(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=1, max_length=4000)
    plan: dict
    scope: Literal['all_selected_records', 'date_range'] | None = None
    start: str | None = None
    end: str | None = None
    grain: Literal['inventory_record', 'source_product_identifier', 'batch'] | None = None
    confirmed: bool = False
    origin: Literal['real_user', 'operator_diagnostic']


class CachedSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scope: Literal['all_selected_records', 'date_range'] | None = None
    start: str | None = None
    end: str | None = None
    grain: Literal['inventory_record', 'source_product_identifier', 'batch'] | None = None
    confirmed: bool = False


@dataclass(frozen=True)
class Configuration:
    snapshot: Path
    snapshot_sha256: str
    policy: dict
    profile: dict
    validator: Callable
    repair: Callable
    audit_directory: Path
    token: str
    cached_requests: dict | None = None


def create_app(cfg: Configuration):
    if len(cfg.token) < 32:
        raise ValueError('Use a random staging token of at least 32 characters')
    if file_sha(cfg.snapshot) != cfg.snapshot_sha256 or cfg.profile.get('snapshot_sha256') != cfg.snapshot_sha256:
        raise ValueError('Snapshot/profile identity mismatch')
    cfg.audit_directory.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    app = FastAPI(title='Pharmacy planner staging', description='Local diagnostic service. No live answer replacement.')

    def authenticate(authorization: str = Header(default='')):
        if not hmac.compare_digest(authorization, 'Bearer ' + cfg.token):
            raise HTTPException(401, 'Staging authorization required')

    @app.get('/staging/context', dependencies=[Depends(authenticate)])
    def context():
        return dict(snapshot_sha256=cfg.snapshot_sha256, policy=cfg.policy,
                    inventory_capabilities=inventory_capabilities(cfg.snapshot,cfg.snapshot_sha256),
                    live_answer_replacement=False, inference=False)

    @app.post('/staging/evaluate', dependencies=[Depends(authenticate)])
    def evaluate(body: Submission):
        if not body.question.strip():
            raise HTTPException(422, 'Question cannot be blank')
        if not cfg.validator(body.plan):
            raise HTTPException(422, 'Plan violates frozen contract')
        if (body.start or body.end) and body.scope != 'date_range':
            raise HTTPException(422, 'Dates require explicit date-range scope')
        selected = body.scope is not None or body.grain is not None
        if selected and not body.confirmed:
            raise HTTPException(422, 'Confirm that scope/grain was explicitly selected')
        request_hash = hashlib.sha256(body.question.encode()).hexdigest()
        event = secrets.token_hex(16)
        selection = None
        if selected:
            time = TimeSelection(body.scope, cfg.policy['reference_date'], cfg.policy['timezone'],
                                 'explicit_ui_selection', event, body.start, body.end) if body.scope else None
            grain = GrainSelection(body.grain, 'explicit_ui_selection', event) if body.grain else None
            selection = RequestSelection(request_hash, cfg.snapshot_sha256, time, grain)
            error = _validate(selection, request_hash, cfg.snapshot_sha256, cfg.policy, False)
            if error:
                raise HTTPException(422, error)
        fixed, rules = cfg.repair(body.question, body.plan)
        pipelines = {}
        for name, plan in [('raw', body.plan), ('repaired', fixed)]:
            pipelines[name] = resolve(plan, cfg.snapshot, cfg.snapshot_sha256, cfg.policy, cfg.profile,
                                      cfg.validator, request_basis='supplied_extract', selection=selection,
                                      request_sha256=request_hash)
            # A model-predicted period/grain is not an independently confirmed
            # selection. Preserve the proposed execution, but withhold its answer
            # until the operator confirms the population in this staging workflow.
            requirements=[]
            if isinstance(plan,dict) and plan.get('metric') in FINANCIAL and not body.scope:
                requirements.append('selection_scope')
            if isinstance(plan,dict) and plan.get('metric') in INVENTORY and not body.grain:
                requirements.append('inventory_grain')
            if requirements and pipelines[name]['execution']['status']=='answer':
                pipelines[name]['withheld_execution']=pipelines[name]['execution']
                pipelines[name]['execution']=dict(status='clarify',reasons=requirements)
        record = dict(event_id=event, request_sha256=request_hash, snapshot_sha256=cfg.snapshot_sha256,
                      submission=body.model_dump(), repair_rules=rules, pipelines=pipelines,
                      responses={name: response(value['execution']) for name,value in pipelines.items()},
                      live_answer_replacement=False, label_status='unreviewed', independent_review=False)
        # One immutable file per event; never mix operator diagnostics with real-user observations.
        with lock:
            with (cfg.audit_directory / (event + '.json')).open('x', encoding='utf-8') as f:
                json.dump(record, f, ensure_ascii=False, indent=2)
        return record

    @app.get('/staging/cached', dependencies=[Depends(authenticate)])
    def cached_cases():
        return [dict(id=key,question=value['question']) for key,value in (cfg.cached_requests or {}).items()]

    @app.post('/staging/cached/{case_id}', dependencies=[Depends(authenticate)])
    def evaluate_cached(case_id: str, body: CachedSelection):
        cached=(cfg.cached_requests or {}).get(case_id)
        if cached is None:
            raise HTTPException(404,'Verified cached question unavailable')
        # A historical question can never become a newly collected observation.
        return evaluate(Submission(question=cached['question'],plan=cached['plan'],
            origin='operator_diagnostic',**body.model_dump()))

    return app
