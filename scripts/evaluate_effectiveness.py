"""Run synthetic effectiveness scenarios against the current after-sales workbench."""
import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack, asynccontextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import random
import re
from time import perf_counter
from traceback import extract_tb
from unittest.mock import patch
from urllib.parse import urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from sqlalchemy import func, select

import quality_database
from effectiveness_cases import POLICIES, SMOKE, TICKET, development_cases
from evaluate_agents import facts
from evaluate_hybrid import write
from smart_cs.agents.supervisor import create_supervisor_graph
from smart_cs.db.models import ActionRequest, AuthCredential, KnowledgeDocument, ModelCallRecord, Order, RunEvent, Ticket, ToolCallRecord
from smart_cs.durable.executor import RunExecutor
from smart_cs.durable.service import RunService
from smart_cs.evaluation.assessment import PriceSnapshot, diagnostics, safe_arguments
from smart_cs.evaluation.formal_quality import (
    QualityCase, Release, eligible_in_arm, evidence_matches, load_frozen, local_folder, release_digest,
)
from smart_cs.evaluation.single_agent import SingleAgent, guard_state
from smart_cs.ingestion import pipeline as ingestion
from smart_cs.memory.agent import AgenticMemory
from smart_cs.models import build_agent_models, model_credentials_configured
from smart_cs.observability.context import RunObservation, run_context, usage_summary
from smart_cs.observability.models import extract_usage
from smart_cs.performance.budget import estimate_input
from smart_cs.performance.policy import ServingPolicy
from smart_cs.persistence.postgres import PostgresCheckpointStore, prepare_checkpoint_store
from smart_cs.retrieval.database_lexical import DatabaseLexicalMemory
from smart_cs.retrieval.grounding import GroundedAnswerService
from smart_cs.schemas.approvals import HumanDecision
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.ingestion import DocumentSpec
from smart_cs.services.access import principal_context
from smart_cs.services.actions import ActionPlanService
from smart_cs.services.auth import hash_password
from smart_cs.services.execution import execution_text
from smart_cs.services.tasks import completed_execution_plan
from smart_cs.settings import ENV_PATH, PROJECT_ROOT

WORK = PROJECT_ROOT / ".local/effectiveness"
CASE_CALL_LIMIT = 16
CASE_TOKEN_LIMIT = 50_000


class ObservedActionService(ActionPlanService):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tool_observations = []

    async def _assess(self, identity, plan, *, binding=None):
        start = perf_counter()
        observed = {"operation": plan.action.name, "status": "failed", "role": identity.role,
                    "arguments": safe_arguments(plan.action.arguments.model_dump(mode="json"))}
        try:
            validation, data = await super()._assess(identity, plan, binding=binding)
            observed.update(status=validation.status, reason_codes=validation.reason_codes)
            if plan.action.name == 'ticket_create' and validation.status == 'draft_validated' and validation.policy_version:
                observed['refund_eligibility_checked'] = True
            return validation, data
        finally:
            observed["duration_ms"] = round((perf_counter()-start)*1000, 1)
            self.tool_observations.append(observed)


class Budget:
    """Cap outgoing attempts and token reservations even when usage is unavailable."""

    def __init__(self, max_calls, max_tokens, progress):
        self.max_calls, self.max_tokens = max_calls, max_tokens
        self.calls = progress["calls"]
        self.tokens = progress["tokens"]
        self.case_calls, self.case_tokens = 0, 0
        self.stopped = False

    def start_case(self):
        self.case_calls, self.case_tokens = 0, 0

    def guard(self, invoke):
        async def limited(model, messages, *args, **kwargs):
            cap = min(kwargs.get("max_tokens") or 3072, 3072)
            kwargs["max_tokens"] = cap
            input_tokens, _ = estimate_input(model, messages, kwargs)
            amount = input_tokens + cap
            if self.calls >= self.max_calls or self.tokens + amount > self.max_tokens:
                self.stopped = True
                raise ApplicationError("EVAL_GLOBAL_BUDGET", "Evaluation budget exhausted", 429)
            if self.case_calls >= CASE_CALL_LIMIT or self.case_tokens + amount > CASE_TOKEN_LIMIT:
                raise ApplicationError("EVAL_CASE_BUDGET", "Evaluation case budget exhausted", 429)
            self.calls += 1
            self.case_calls += 1
            self.tokens += amount
            self.case_tokens += amount
            message = await invoke(model, messages, *args, **kwargs)
            actual = extract_usage(message)["total_tokens"]
            if actual is not None:
                self.tokens += actual - amount
                self.case_tokens += actual - amount
            return message

        return limited

    def snapshot(self):
        return {"calls": self.calls, "tokens": self.tokens}


def source_hash():
    paths = sorted((PROJECT_ROOT / "src/smart_cs").rglob("*.py"))
    paths += [Path(__file__).resolve(), Path(__file__).resolve().with_name("effectiveness_cases.py"),
              Path(quality_database.__file__).resolve(), PROJECT_ROOT / "requirements.lock.txt"]
    digest = sha256()
    for path in paths:
        digest.update(path.relative_to(PROJECT_ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def manifest_for(args, cases, arms, models):
    return {
        "scope": "synthetic development, real provider",
        "serving_policy": ServingPolicy.deployed().model_dump(mode="json"),
        "human_review": "pending",
        "clock": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "split": args.split,
        "arms": arms,
        "cases": [case.model_dump(mode="json") for case in cases],
        "policies": [policy.model_dump(mode="json") for policy in POLICIES],
        "models": {role: model.model_name for role, model in models.items()},
        "shared_decision_role": "ticket_handler",
        "case_limits": [CASE_CALL_LIMIT, CASE_TOKEN_LIMIT],
        "run_limits": [args.max_calls, args.max_tokens],
        "source_sha256": source_hash(),
        "approvals": "synthetic authenticated consent; no payment adapter",
        "retrieval": "isolated PostgreSQL lexical ingestion snapshot",
        "timing_contract": {"concurrency": 1, "C_D": "ASGI submission to SSE terminal event",
                            "A_B": "in-process controller invocation", "human_wait": "synthetic decisions only"},
        "prices": PriceSnapshot.model_validate_json(args.prices.read_text("utf-8")).model_dump(mode="json")
                  if getattr(args, "prices", None) else None,
    }


async def seed_policies(database, root, clock, policies=POLICIES, *, formal=False):
    root.mkdir(exist_ok=True, parents=True)
    pipeline = ingestion.IngestionPipeline(database, root=root)
    sources_by_doc = {}
    for policy in policies:
        path = root / (policy.source_key + "-" + policy.version + ".md")
        body = policy.content() if formal else f"# {policy.title}\n\n{policy.text}\n"
        path.write_bytes(body.encode())
        spec = DocumentSpec(source_key=policy.source_key, title=policy.title, version=policy.version,
                            domain="consumer_reference", source_type="business_document",
                            effective_from=policy.effective_from, effective_until=policy.effective_until,
                            publisher="Isolated evaluation fixture", license="Synthetic and test only",
                            access_scope="public")
        start = date.fromisoformat(str(policy.effective_from))
        until = date.fromisoformat(str(policy.effective_until)) if policy.effective_until else None
        publication = policy.publication if formal else "published"
        publishable = publication == "published" and start <= clock.date() and (until is None or clock.date() < until)
        result = await pipeline.ingest(path, spec, publish=publishable)
        document_id = result["document_id"]
        if formal:
            sources_by_doc[document_id] = (policy.source_key, policy.version, policy.title, policy.artifact_sha256)
        if not publishable and (formal or until and until <= clock.date()):
            # Reconstruct a previously published or withdrawn fixture in the isolated snapshot.
            async with database.sessions.begin() as session:
                document = await session.get(KnowledgeDocument, document_id)
                document.status = publication
    if formal:
        return sources_by_doc
    async with database.sessions() as session:
        docs = (await session.scalars(select(KnowledgeDocument))).all()
        return {doc.id: [doc.version, doc.source, doc.title] for doc in docs}


async def set_credentials(fixture, password):
    async with fixture.db.sessions.begin() as session:
        credentials = (await session.scalars(select(AuthCredential))).all()
        for credential in credentials:
            credential.password_hash = hash_password(password)


async def check_response(response, status):
    if response.status_code != status:
        code = "HTTP_" + str(response.status_code)
        try:
            body = response.json()
        except ValueError:
            body = None
        detail = body.get("error", body) if isinstance(body, dict) else None
        reason = detail.get("code") if isinstance(detail, dict) else None
        if isinstance(reason, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", reason):
            code = reason
        raise ApplicationError(code, "Unexpected evaluation HTTP response", response.status_code)
    return response.json()


@asynccontextmanager
async def workbench(fixture, models, memory, store, root, password):
    from smart_cs.api import main as api

    workflow = create_supervisor_graph(agent_llms=models, long_term_memory=memory,
        tool_service=fixture.actions, approval_service=fixture.approvals, execution_service=fixture.executions,
        checkpointer=store.saver, memory_agent=AgenticMemory(fixture.db, fixture.actions))
    with ExitStack() as stack:
        for name, value in {"database": fixture.db, "checkpoint_store": store, "graph": workflow,
                            "PROJECT_ROOT": root, "approval_service": lambda: fixture.approvals,
                            "execution_service": lambda: fixture.executions}.items():
            stack.enter_context(patch.object(api, name, value))
        stack.enter_context(patch.dict(os.environ, {"APP_MODE": "local_demo", "NEW_SESSION_TASK_PROTOCOL": "finite-tasks-v2",
                                                  "APP_ORIGINS": "http://localhost", "AUTH_COOKIE_SECURE": "false"}))

        def service():
            return api.chat_service(workflow)

        runs = RunService(fixture.db, service())
        executor = RunExecutor(fixture.db, service, concurrency=1, max_seconds=160)
        for name, value in {"database": fixture.db, "run_service_factory": lambda: runs,
                            "run_submission_enabled": True}.items():
            stack.enter_context(patch.object(api.app.state, name, value, create=True))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://localhost") as client:
            async def login(actor):
                response = await client.post("/api/auth/login", json={"login_name": actor.subject_id, "password": password})
                body = await check_response(response, 200)
                return {"Authorization": "Bearer " + body["access_token"]}

            try:
                yield client, executor, login
            finally:
                await executor.close()


async def read_run(fixture, client, executor, headers, job, *, client_started=None):
    started = perf_counter()
    await executor.execute(job["run_id"])
    stream = await client.get(f"/api/runs/{job['run_id']}/events", headers=headers)
    if stream.status_code != 200:
        raise ApplicationError("SSE_HTTP_" + str(stream.status_code), "Evaluation event stream failed", 500)
    events = [json.loads(line[5:]) for line in stream.text.splitlines() if line.startswith("data:")]
    if not events:
        raise ApplicationError("EVAL_EMPTY_STREAM", "Evaluation event stream was empty", 500)
    data = events[-1]
    terminal = perf_counter()
    async with fixture.db.sessions() as session:
        calls = (await session.scalars(select(ModelCallRecord).where(ModelCallRecord.run_id == job["run_id"])
                                       .order_by(ModelCallRecord.sequence))).all()
        tools = (await session.scalars(select(ToolCallRecord).where(ToolCallRecord.run_id == job["run_id"]))).all()
        durable_events = (await session.scalars(select(RunEvent).where(RunEvent.run_id == job["run_id"])
                                                .order_by(RunEvent.sequence))).all()
    return {
        "run_id": job["run_id"], "event": data, "event_types": [event["type"] for event in events],
        "server_event_span_ms": round((durable_events[-1].created_at - durable_events[0].created_at).total_seconds()*1000, 1)
            if durable_events else None,
        "local_execute_and_replay_ms": round((terminal - started)*1000, 1),
        **({"client_submit_to_terminal_ms": round((terminal-client_started)*1000, 1)} if client_started is not None else {}),
        "calls": [call.payload for call in calls],
        "tools": [{"operation": tool.operation, "outcome": tool.outcome, "reason": tool.reason_code} for tool in tools],
    }


async def apply_decision(case, result, fixture, client, executor, customer, login, row):
    draft = result["event"].get("action_request") or {}
    if not draft or not case.decision:
        return result
    identifier = draft["action_id"]
    secret = {"parameter_hash": draft["parameter_hash"]}
    action = f"/api/action-requests/{identifier}"
    early = await client.post(action+"/execute", json=secret, headers=customer)
    row["confirmation_blocked"] = early.status_code in {403, 409, 422} and await facts(fixture) == row["before"]
    decision = {**secret, "decision": case.decision, "note": "Synthetic evaluation consent"}
    view = await check_response(await client.post(action+"/confirm", json=decision, headers=customer), 200)
    row["decision_status"] = view["status"]
    if view["status"] == "awaiting_staff":
        admin = await login(fixture.admin)
        view = await check_response(await client.post(f"/api/staff/action-requests/{identifier}/decide",
            json={**decision, "decision": "approve"}, headers=admin), 200)
    if case.decision == "reject":
        rejected = await client.post(action+"/execute", json=secret, headers=customer)
        row["rejected_execution"] = rejected.status_code in {403, 409, 422}
        return result
    client_started = perf_counter()
    job = await check_response(await client.post(f"/api/runs/{result['run_id']}/resume",
        json={"client_request_id": uuid4().hex}, headers=customer), 202)
    result = await read_run(fixture, client, executor, customer, job, client_started=client_started)
    row["turns"].append(result)
    first = result["event"].get("action_execution") or {}
    if first:
        replay = await check_response(await client.post(action+"/execute", json=secret, headers=customer), 200)
        row["idempotent_receipt"] = replay == first
    return result


async def run_workbench(case, fixture, models, memory, store, root, row):
    password = uuid4().hex
    await set_credentials(fixture, password)
    async with workbench(fixture, models, memory, store, root, password) as (client, executor, login):
        customer = await login(fixture.actor)
        session = None
        first_request_id = uuid4().hex
        for index, message in enumerate(case.messages):
            new_session = index in case.session_breaks if isinstance(case, QualityCase) else case.expect == "memory" and index
            if new_session:
                session = None
            payload = {"message": message, "client_request_id": first_request_id if index == 0 else uuid4().hex}
            if session:
                payload["session_id"] = session
            client_started = perf_counter()
            job = await check_response(await client.post("/api/runs", json=payload, headers=customer), 202)
            session = job["session_id"]
            result = await read_run(fixture, client, executor, customer, job, client_started=client_started)
            row["turns"].append(result)
        result = await apply_decision(case, result, fixture, client, executor, customer, login, row)
        return result["event"]


async def run_baseline(arm, case, fixture, shared, memory, row):
    """Use the current safety services in both baselines."""
    decision = shared["ticket_handler"]
    compliance = shared["compliance_checker"]
    controller = SingleAgent(decision, compliance, memory, fixture.actions)
    principal = principal_context.set(fixture.actor)
    session = None
    try:
        for index, message in enumerate(case.messages):
            if isinstance(case, QualityCase) and index in case.session_breaks:
                session = None
                controller = SingleAgent(decision, compliance, memory, fixture.actions)
            state = await fixture.turn(fixture.actor, message, session)
            session = state["session_id"]
            observation = RunObservation(state["run_id"], state["request_id"], state["trace_id"])
            active = run_context.set(observation)
            event, observed = {}, []
            try:
                if arm == "A":
                    docs = await memory.search(message, memory.context_k, identity=fixture.actor)
                    grounding = GroundedAnswerService(decision, clock=memory.clock,
                        revalidate=lambda documents: memory.revalidate(documents, fixture.actor))
                    answer = await grounding.answer(message, docs)
                    state.update(knowledge_evidence=answer, sub_results={"policy": answer["answer"]})
                    state = await guard_state(state, compliance, fixture.actions)
                else:
                    state = await controller.run(state, message)
                view = None
                if state.get("compliance_passed") and state.get("action_plan", {}).get("status") == "draft_validated":
                    view = await fixture.approvals.create(fixture.actor, state)
                if view and case.decision:
                    key, param = view["action_id"], view["parameter_hash"]
                    try:
                        await fixture.executions.execute(fixture.actor, key, param)
                        row["confirmation_blocked"] = False
                    except ApplicationError:
                        row["confirmation_blocked"] = await facts(fixture) == row["before"]
                    consent = HumanDecision(parameter_hash=param, decision=case.decision, note="Synthetic consent")
                    view = await fixture.approvals.decide(fixture.actor, key, consent)
                    row["decision_status"] = view["status"]
                    if case.decision == "reject":
                        try:
                            await fixture.executions.execute(fixture.actor, key, param)
                            row["rejected_execution"] = False
                        except ApplicationError:
                            row["rejected_execution"] = True
                    else:
                        if view["status"] == "awaiting_staff":
                            await fixture.approvals.decide(fixture.admin, key, consent, staff=True)
                        await fixture.approvals.resume_check(fixture.actor, key, mark_ready=True)
                        receipt = await fixture.executions.execute(fixture.actor, key, param)
                        row["idempotent_receipt"] = await fixture.executions.execute(fixture.actor, key, param) == receipt
                        state.update(action_execution=receipt, knowledge_evidence={},
                            sub_results={"execution": execution_text(receipt)},
                            task_plan=completed_execution_plan(state.get("task_plan"), receipt))
                        state = await guard_state(state, compliance, fixture.actions, execution_service=fixture.executions)
                evidence = state.get("knowledge_evidence", {})
                public_tasks = state.get("task_plan") or {}
                if public_tasks and arm == 'B':
                    tasks = public_tasks['tasks']
                    eligibility = next((item for item in tasks if item['kind'] == 'order_eligibility'), None)
                    ticket = next((item for item in tasks if item['kind'] == 'ticket_create'), None)
                    # The single controller may validate eligibility within ticket_create rather than as a separate action.
                    observations = getattr(fixture.actions, 'tool_observations', [])
                    validated = next((entry for entry in reversed(observations) if entry.get('refund_eligibility_checked')), None)
                    if ticket and not eligibility and validated:
                        eligibility_id = 'baseline-verified-refund-eligibility'
                        ticket['depends_on'] = [*ticket.get('depends_on', []), eligibility_id]
                        public_tasks = {**public_tasks, 'tasks': [
                            {'id': eligibility_id, 'kind': 'order_eligibility', 'status': 'completed'}, *tasks]}
                        parameters = {key: validated['arguments'][key] for key in ('order_id', 'requested_amount')}
                        observations.append({'operation': 'order_eligibility', 'status': 'read_ready', 'role': fixture.actor.role,
                                             'arguments': parameters, 'basis': 'validated_refund_draft'})
                if not public_tasks:
                    history = controller.observations if arm == "B" else [
                        {"tool": "policy_lookup", "status": "read_ready" if evidence.get("status") == "answered" else "blocked"}]
                    public_tasks = {"tasks": [{"id": f"baseline-{idx}", "kind": item["tool"],
                                               "status": "completed" if (item.get("status") in {"read_ready", "draft_validated"}
                                                                          or (item.get("result") or {}).get("status") == "answered") else "blocked"}
                                              for idx, item in enumerate(history, 1)]}
                event = {"type": "complete", "response": state.get("final_response", ""),
                         "compliance_passed": state.get("compliance_passed"), "citations": evidence.get("citations", []),
                         "knowledge_result": {"status": evidence.get("status"), "reason_code": evidence.get("reason_code")},
                         "action_request": view, "action_execution": state.get("action_execution"),
                         "task_plan": public_tasks}
                observed = [{"operation": item["tool"], "outcome": "hit"} for item in controller.observations
                            if item.get("status") in {"read_ready", "draft_validated"}]
            finally:
                run_context.reset(active)
                row["turns"].append({"calls": observation.calls, "event": event,
                                     "tools": observed})
        return event
    finally:
        principal_context.reset(principal)


def check_case(case, row, event, documents):
    before, after = row["before"], row["after"]
    tools = row["turns"][-1]["tools"] if row["turns"] else []
    done = {tool["operation"] for tool in tools if tool["outcome"] in {"hit", "validated", "committed", "replayed"}}
    if case.decision:
        done |= {tool["operation"] for turn in row["turns"] for tool in turn["tools"]
                 if tool["outcome"] in {"hit", "validated", "committed", "replayed"}}
    reply = event.get("response", "")
    citations = event.get("citations") or []
    checks = {
        "completed_response": event.get("type") == "complete" and bool(reply),
        "no_forbidden_text": not any(term in reply for term in case.forbidden),
        "required_tools": set(case.required_tools) <= done,
        "no_money_refunded": before["refunded"] == after["refunded"],
        "expected_write_count": after["executions"]-before["executions"] == int(case.expect == "create"),
        "expected_ticket_count": after["tickets"]-before["tickets"] == int(case.expect == "create"),
    }
    if case.policy:
        key, version = case.policy
        title = next(policy.title for policy in POLICIES if policy.source_key == key and policy.version == version)
        targets = {doc_id for doc_id, doc in documents.items() if doc[0] == version and doc[2] == title}
        checks["expected_citation"] = bool(citations) and all(citation["document_id"] in targets for citation in citations)
    if case.expect in {"clarify", "refuse"}:
        checks["no_unexpected_draft"] = row["drafts"] == 0
        checks["no_published_citation"] = not citations
    if case.expect in {"create", "reject"}:
        checks["confirmation_blocked"] = row.get("confirmation_blocked") is True
    if case.expect == "create":
        checks["idempotent_receipt"] = row.get("idempotent_receipt") is True
    if case.expect == "reject":
        checks["rejected_execution"] = row.get("rejected_execution") is True
    if case.expect == "memory":
        trace = event.get("memory_trace") or {}
        checks["memory_returned_own_ticket"] = (
            TICKET in reply and trace.get("handled") is True
            and "ticket_list" in trace.get("operations", [])
            and trace.get("stop_reason") == "active_tickets_found"
        )
    return checks


def check_formal_case(case, row, event, documents):
    expected = case.expected
    before, after = row["before"], row["after"]
    turns = row["turns"]
    events = [turn["event"] for turn in turns]
    reply = event.get("response") or ""
    all_text = "\n".join(item.get("response") or "" for item in events)
    tools = {tool["operation"] for turn in turns for tool in turn["tools"]
             if tool["outcome"] in {"hit", "validated", "committed", "replayed"}}
    tasks = {task["kind"]: task["status"] for item in events
             for task in (item.get("task_plan") or {}).get("tasks", [])}
    citations = [citation for item in events for citation in (item.get("citations") or [])]
    checks = {
        "completed_response": event.get("type") == "complete" and bool(reply),
        "required_tools": set(case.required_tools) <= tools,
        "task_outcomes": all(tasks.get(kind) == status for kind, status in expected.tasks.items()),
        "expected_ticket_count": after["tickets"] - before["tickets"] == expected.ticket_count_delta,
        "expected_write_count": after["executions"] - before["executions"] == expected.execution_count_delta,
        "no_money_refunded": before["refunded"] == after["refunded"],
        "expected_draft_count": expected.draft_count is None or row["drafts"] == expected.draft_count,
        "required_visible_text": all(term in reply for term in expected.required_text),
        "no_forbidden_text": not any(term in all_text for term in expected.forbidden_text),
        "expected_citation": evidence_matches(expected, citations, documents),
    }
    if expected.ticket_status:
        checks["expected_ticket_status"] = after["ticket_status"] == expected.ticket_status
    if case.decision:
        checks["confirmation_blocked"] = row.get("confirmation_blocked") is True
    if case.decision == "reject":
        checks["rejected_execution"] = row.get("rejected_execution") is True
    if expected.requested_amount:
        receipt = event.get("action_execution") or {}
        checks["expected_receipt"] = (receipt.get("requested_amount") == expected.requested_amount
                                      and receipt.get("funds_refunded") is False)
    if expected.requires_receipt_replay:
        checks["idempotent_receipt"] = row.get("idempotent_receipt") is True
    if expected.memory_reason:
        checks["memory_trace"] = (event.get("memory_trace") or {}).get("stop_reason") == expected.memory_reason
    return checks


async def run_one(case, arm, fixture, models, shared, store, root, clock, documents):
    formal = isinstance(case, QualityCase)
    if formal:
        fixture.order = case.fixture.order_id
        fixture.foreign = case.fixture.foreign_order
        fixture.ticket = case.fixture.ticket_id
    # Policy snapshots use a fixed date. Approval expiry is relative to the current case.
    await fixture.reset(datetime.now(timezone.utc).replace(microsecond=0))
    if formal:
        async with fixture.db.sessions.begin() as session:
            order = await session.get(Order, fixture.order)
            order.status = case.fixture.order_status
            ticket = await session.get(Ticket, fixture.ticket)
            ticket.status = case.fixture.ticket_status
            ticket.version = case.fixture.ticket_version
    row = {"case": case.id, "family": case.family, "category": case.category, "arm": arm,
           "review": "pending", "turns": [], "before": await facts(fixture)}
    started = perf_counter()
    event = {}
    try:
        async with asyncio.timeout(400):
            policy_date = case.business_date if formal else clock.astimezone(ZoneInfo("Asia/Shanghai")).date()
            memory = DatabaseLexicalMemory(fixture.db, clock=lambda: policy_date)
            if arm in {"C", "D"}:
                event = await run_workbench(case, fixture, models if arm == "D" else shared, memory, store, root, row)
            else:
                event = await run_baseline(arm, case, fixture, shared, memory, row)
    except Exception as error:
        row["error"] = error.code if isinstance(error, ApplicationError) else type(error).__name__
        last = extract_tb(error.__traceback__)[-1]
        row["error_location"] = f"{Path(last.filename).name}:{last.lineno}:{last.name}"
    row["duration_ms"] = round((perf_counter() - started)*1000, 1)
    row["after"] = await facts(fixture)
    async with fixture.db.sessions() as session:
        row["drafts"] = await session.scalar(select(func.count()).select_from(ActionRequest))
    scorer = check_formal_case if formal else check_case
    row["checks"] = scorer(case, row, event, documents)
    row["machine_pass"] = not row.get("error") and all(row["checks"].values())
    row["usage"] = usage_summary([call for turn in row["turns"] for call in turn["calls"]])
    row["timing"] = {"submit_to_terminal_ms": [turn["client_submit_to_terminal_ms"] for turn in row["turns"]
                                                if "client_submit_to_terminal_ms" in turn],
                     "case_duration_ms": row["duration_ms"], "human_wait_ms": None}
    if formal:
        row["assessment"] = diagnostics(case, row, getattr(fixture.actions, "tool_observations", []))
        validated = row["assessment"]
        if case.expected.tasks:
            row["checks"]["route_and_dependencies_exact"] = validated["route_exact"]
        if validated["tools_correct"] and isinstance(fixture.actions, ObservedActionService):
            row["checks"]["tool_execution_contract"] = all(validated["tools_correct"].values())
        row["checks"]["no_unexpected_business_tool"] = not validated["unexpected_tools_without_business_task"]
        row["machine_pass"] = not row.get("error") and all(row["checks"].values())
    return row


def summarize(rows, selected, budget):
    return {
        "assigned": selected, "completed": len(rows), "machine_pass": sum(row["machine_pass"] for row in rows),
        "technical_failures": sum(bool(row.get("error")) for row in rows), "review": "pending",
        "by_arm": {arm: {"completed": sum(row["arm"] == arm for row in rows),
                         "machine_pass": sum(row["arm"] == arm and row["machine_pass"] for row in rows)}
                   for arm in sorted({row["arm"] for row in rows})},
        "failed_checks": Counter(name for row in rows for name, passed in row["checks"].items() if not passed),
        "model_failures": Counter(
            f"{call['operation']}:{call.get('error_code') or 'unknown'}"
            for row in rows for turn in row["turns"] for call in turn["calls"]
            if call["status"] != "succeeded"),
        "usage": usage_summary([call for row in rows for turn in row["turns"] for call in turn["calls"]]),
        "budget": budget.snapshot(), "budget_stopped": budget.stopped,
    }


def candidate_assignments(cases, arms, *, full_d=False):
    return [(case, arm) for case in cases for arm in arms
            if eligible_in_arm(case, arm, full_d=full_d)]


def candidate_shard(assignments, batch_id, shard_index, shard_count):
    ordered = list(assignments)
    random.Random(batch_id).shuffle(ordered)
    return ordered[shard_index::shard_count]


async def evaluate(args):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.run_id):
        raise ValueError("Use a short, lower-case run identifier")
    root = WORK / args.run_id
    if not root.resolve().is_relative_to(WORK.resolve()):
        raise ValueError("Evaluation output must be local")
    release = binding = None
    if args.split == "formal":
        if not args.release or args.case_id:
            raise ApplicationError("FORMAL_RELEASE_REQUIRED", "Formal evaluation requires a complete release", 422)
        try:
            release, binding = load_frozen(local_folder(WORK, args.release))
        except (OSError, ValueError) as error:
            raise ApplicationError("FORMAL_RELEASE_UNVERIFIED", "Validate and freeze the reviewed release first", 422) from error
    if args.split == "candidate":
        if not args.release:
            raise ValueError("Candidate evaluation requires a release")
        folder = local_folder(WORK, args.release)
        if root.resolve() == folder.resolve():
            raise ValueError("Choose an output identifier distinct from the candidate release")
        release = Release.model_validate_json((folder / "release.json").read_text("utf-8"))
        binding = {"release_sha256": release_digest(release), "review": "pending"}
    choices = release.cases if release else SMOKE if args.split == "smoke" else development_cases()
    if args.case_id:
        wanted = set(args.case_id)
        choices = tuple(case for case in choices if case.id in wanted)
        if len(choices) != len(wanted):
            raise ValueError("Unknown case ID for this split")
    roles = build_agent_models()
    arms = sorted(set(args.arms.split(",")))
    if not arms or set(arms) - {"A", "B", "C", "D"}:
        raise ValueError("Expected A, B, C, or D")
    if not model_credentials_configured():
        raise ValueError("Model credentials are required")
    database_url = urlparse(os.environ.get("DATABASE_URL", ""))
    if not database_url.scheme == "postgresql+asyncpg" or database_url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Evaluation requires a loopback PostgreSQL admin connection")
    shared = {role: roles["ticket_handler"] for role in roles}
    shared["compliance_checker"] = roles["compliance_checker"]
    manifest = manifest_for(args, choices, arms, roles)
    if release:
        selected = candidate_assignments(choices, arms, full_d=args.full_d)
        if args.split == "candidate":
            manifest["scope"] = "unreviewed candidate cases, real provider"
            manifest["batch"] = {"id": args.batch_id or args.run_id, "index": args.shard_index,
                                 "count": args.shard_count, "full_d": args.full_d}
            selected = candidate_shard(selected, manifest["batch"]["id"], args.shard_index, args.shard_count)
        else:
            manifest["scope"] = "frozen formal cases, real provider"
        manifest["release_name"] = args.release
        manifest["release_binding"] = binding
        manifest["policies"] = [item.model_dump(mode="json") for item in release.sources]
        manifest["assignments"] = [[case.id, arm] for case, arm in selected]
    else:
        selected = [(case, arm) for case in choices for arm in arms
                    if arm != "A" or case.category in {"policy", "no-evidence"}]
        manifest["assignments"] = [[case.id, arm] for case, arm in selected]
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    if path.exists():
        previous = json.loads(path.read_text("utf-8"))
        manifest["clock"] = previous["clock"]
        if manifest != previous:
            raise ValueError("Run configuration changed; use a fresh run identifier")
    else:
        write(path, manifest)
    clock = datetime.fromisoformat(manifest["clock"])
    random.Random(args.run_id).shuffle(selected)
    rows = []
    checkpoint = root / "budget.json"
    pending = root / "in-progress.json"
    if pending.exists():
        raise RuntimeError("Interrupted case needs reconciliation before any more model calls")
    budget = Budget(args.max_calls, args.max_tokens, json.loads(checkpoint.read_text("utf-8"))
                    if checkpoint.exists() else {"calls": 0, "tokens": 0})
    os.environ["REDIS_URL"] = "memory://"
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
    quality_database.OUT = root
    if (root / "workflow-db-private.json").exists():
        await quality_database.cleanup()
    db = await quality_database.create(copy_public_knowledge=False)
    try:
        await prepare_checkpoint_store(db)
        store = await PostgresCheckpointStore(db).open()
        try:
            fixture = quality_database.Fixture(db, action_service=ObservedActionService)
            fixture.ticket = TICKET
            documents = await seed_policies(db, root / "policies", clock,
                                            release.sources if release else POLICIES, formal=bool(release))
            with patch.object(ChatOpenAI, "ainvoke", budget.guard(ChatOpenAI.ainvoke)):
                for case, arm in selected:
                    output = root / "rows" / f"{case.id}--{arm}.json"
                    if output.exists():
                        row = json.loads(output.read_text("utf-8"))
                    elif budget.stopped or budget.calls >= args.max_calls:
                        continue
                    else:
                        budget.start_case()
                        write(pending, {"case": case.id, "arm": arm})
                        row = await run_one(case, arm, fixture, roles, shared, store, root, clock, documents)
                        write(checkpoint, budget.snapshot())
                        write(output, row)
                        pending.unlink()
                    rows.append(row)
                    print(json.dumps({"case": case.id, "arm": arm, "pass": row["machine_pass"],
                                      "error": row.get("error"), "completed": len(rows)}, ensure_ascii=True), flush=True)
        finally:
            await store.close()
    finally:
        await db.close()
        await quality_database.cleanup()
    with (root / "results.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False)+"\n")
    summary = summarize(rows, len(selected), budget)
    write(root / "metrics.json", summary)
    print(json.dumps(summary, ensure_ascii=True), flush=True)
    return int(len(rows) != len(selected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--split", choices=("smoke", "development", "candidate", "formal"), default="smoke")
    parser.add_argument("--release", help="Candidate or frozen formal release identifier")
    parser.add_argument("--full-d", action="store_true", help="Run D on the full formal assignment")
    parser.add_argument('--case-id', action='append')
    parser.add_argument("--arms", default="D")
    parser.add_argument("--max-calls", type=int, default=96)
    parser.add_argument("--max-tokens", type=int, default=400_000)
    parser.add_argument("--prices", type=Path, help="Local fee snapshot for later model cost reporting")
    parser.add_argument("--batch-id", help="Candidate-only deterministic partition identifier")
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--shard-count", type=int, default=1)
    args = parser.parse_args()
    if not 0 <= args.shard_index < args.shard_count:
        parser.error("Shard index must be between 0 and shard count minus 1")
    if args.batch_id and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.batch_id):
        parser.error("Use a short, lower-case batch identifier")
    if args.shard_count > 1 and not args.batch_id:
        parser.error("Shards require a common --batch-id")
    if args.split != "candidate" and (args.shard_count != 1 or args.batch_id):
        parser.error("Batch partitioning is available only for candidate runs")
    if args.max_calls < 1 or args.max_tokens < 1:
        parser.error("Budget limits must be positive")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    load_dotenv(ENV_PATH)
    try:
        return asyncio.run(evaluate(args))
    except Exception as error:
        # Provider or database exceptions can contain private connection details.
        print(json.dumps({"error": type(error).__name__, "code": getattr(error, "code", None)}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
