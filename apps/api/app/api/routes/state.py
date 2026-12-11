"""Authenticated owner-scoped API routes for AURA state controls, audit history, and tasks."""

from __future__ import annotations

import uuid
from typing import Any, Callable, TypeVar

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.coordination import (
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyRetryExhaustedError,
    begin_idempotent_operation,
    complete_idempotent_operation,
    fail_idempotent_operation,
)
from app.db.models import User
from app.db.session import get_db
from app.schemas.state import (
    EndTaskResponse,
    ForgetPreferenceResponse,
    ManualPreferenceCreateRequest,
    ManualPreferenceUpdateRequest,
    StateEventsPageResponse,
    StateFieldKey,
    StateItemResponse,
    StateOverviewResponse,
    TaskResponse,
    TaskStartRequest,
)
from app.services.auth import AuthContext, get_current_user, require_authenticated_csrf
from app.services.state_manager import (
    create_or_update_manual_preference,
    edit_state_item,
    end_task,
    forget_preference,
    list_conversation_tasks,
    list_state_events,
    resolve_effective_state,
    start_task,
)

state_router = APIRouter(prefix="/state", tags=["state"])
tasks_router = APIRouter(tags=["tasks"])

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)


def _request_id_from_headers(request: Request) -> str | None:
    req_id = request.headers.get("X-Request-ID")
    if req_id and len(req_id) <= 128:
        return req_id
    return None


def _run_with_optional_idempotency(
    db: Session,
    *,
    user_id: uuid.UUID,
    operation: str,
    idempotency_key: str | None,
    payload: Any,
    success_status: int,
    resource_type: str,
    fn: Callable[[], ResponseModelT],
    resource_id_getter: Callable[[ResponseModelT], uuid.UUID | None],
) -> JSONResponse | ResponseModelT:
    if not idempotency_key:
        return fn()

    cleaned_key = idempotency_key.strip()
    if not cleaned_key or len(cleaned_key) > 128:
        raise ApiError(
            status_code=422,
            code="INVALID_IDEMPOTENCY_KEY",
            message="Idempotency-Key must be between 1 and 128 characters.",
        )

    try:
        claim = begin_idempotent_operation(
            db,
            user_id=user_id,
            operation=operation,
            idempotency_key=cleaned_key,
            payload=payload,
        )
    except IdempotencyConflictError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_CONFLICT", message=str(exc)) from exc
    except IdempotencyInProgressError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_IN_PROGRESS", message=str(exc)) from exc
    except IdempotencyRetryExhaustedError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_RETRY_EXHAUSTED", message=str(exc)) from exc

    if claim.replayed:
        return JSONResponse(
            status_code=claim.record.response_status_code or success_status,
            content=claim.record.response_payload,
            headers={"Cache-Control": "no-store"},
        )

    # Flush claim before domain work; commit completes both claim & domain work
    claim_id = claim.record.id
    db.commit()

    try:
        result = fn()
        encoded = jsonable_encoder(result)
        rec = db.get(type(claim.record), claim_id)
        if rec is not None:
            complete_idempotent_operation(
                db,
                rec,
                status_code=success_status,
                response_payload=encoded,
                resource_type=resource_type,
                resource_id=resource_id_getter(result),
            )
            db.commit()
        return result
    except Exception as exc:
        db.rollback()
        rec = db.get(type(claim.record), claim_id)
        if rec is not None:
            fail_idempotent_operation(db, rec, error_message=str(exc)[:1000])
            db.commit()
        raise


@state_router.get(
    "",
    response_model=StateOverviewResponse,
    summary="Read authoritative resolved preferences and active/overridden items",
)
def get_state_overview(
    response: Response,
    conversation_id: uuid.UUID | None = Query(default=None),
    task_id: uuid.UUID | None = Query(default=None),
    turn_id: uuid.UUID | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StateOverviewResponse:
    response.headers["Cache-Control"] = "no-store"
    return resolve_effective_state(
        db,
        user_id=current_user.id,
        conversation_id=conversation_id,
        task_id=task_id,
        turn_id=turn_id,
    )


@state_router.get(
    "/events",
    response_model=StateEventsPageResponse,
    summary="List paginated immutable preference change history for the authenticated user",
)
def get_state_events(
    response: Response,
    field_key: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StateEventsPageResponse:
    response.headers["Cache-Control"] = "no-store"
    return list_state_events(
        db,
        user_id=current_user.id,
        field_key=field_key,
        limit=limit,
        offset=offset,
    )


@state_router.post(
    "",
    response_model=StateItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or manually update a user preference in the Inspector",
)
def create_manual_preference(
    payload: ManualPreferenceCreateRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> StateItemResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    req_id = _request_id_from_headers(request)
    return _run_with_optional_idempotency(
        db,
        user_id=auth.user.id,
        operation="state.create",
        idempotency_key=idempotency_key,
        payload=payload.model_dump(mode="json"),
        success_status=status.HTTP_201_CREATED,
        resource_type="state_item",
        fn=lambda: create_or_update_manual_preference(
            db,
            user_id=auth.user.id,
            field_key=payload.field_key,
            value=payload.value,
            scope=payload.scope,
            conversation_id=payload.conversation_id,
            task_id=payload.task_id,
            turn_id=payload.turn_id,
            change_reason=payload.change_reason,
            expiry=payload.expiry,
            request_id=req_id,
        ),
        resource_id_getter=lambda item: item.id,
    )


@state_router.patch(
    "/{state_item_id}",
    response_model=StateItemResponse,
    summary="Edit an active preference with optimistic revision conflict detection",
)
def patch_state_item(
    state_item_id: uuid.UUID,
    payload: ManualPreferenceUpdateRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> StateItemResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    req_id = _request_id_from_headers(request)
    return _run_with_optional_idempotency(
        db,
        user_id=auth.user.id,
        operation="state.patch",
        idempotency_key=idempotency_key,
        payload={"state_item_id": str(state_item_id), **payload.model_dump(mode="json")},
        success_status=status.HTTP_200_OK,
        resource_type="state_item",
        fn=lambda: edit_state_item(
            db,
            user_id=auth.user.id,
            state_item_id=state_item_id,
            expected_revision=payload.expected_revision,
            value=payload.value,
            scope=payload.scope,
            conversation_id=payload.conversation_id,
            task_id=payload.task_id,
            turn_id=payload.turn_id,
            change_reason=payload.change_reason,
            request_id=req_id,
        ),
        resource_id_getter=lambda item: item.id,
    )


@state_router.delete(
    "/key/{field_key}",
    response_model=ForgetPreferenceResponse,
    summary="Forget one preference key across scopes and place a forgetting barrier",
)
def delete_preference_by_key(
    field_key: StateFieldKey,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> ForgetPreferenceResponse:
    response.headers["Cache-Control"] = "no-store"
    res = forget_preference(
        db,
        user_id=auth.user.id,
        field_key=field_key,
        request_id=_request_id_from_headers(request),
    )
    return ForgetPreferenceResponse.model_validate(res)


@state_router.delete(
    "/{state_item_id}",
    response_model=ForgetPreferenceResponse,
    summary="Forget a preference by item ID and place a per-key barrier",
)
def delete_preference_by_item(
    state_item_id: uuid.UUID,
    request: Request,
    response: Response,
    expected_revision: int | None = Query(default=None, ge=1),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> ForgetPreferenceResponse:
    response.headers["Cache-Control"] = "no-store"
    res = forget_preference(
        db,
        user_id=auth.user.id,
        state_item_id=state_item_id,
        expected_revision=expected_revision,
        request_id=_request_id_from_headers(request),
    )
    return ForgetPreferenceResponse.model_validate(res)


@tasks_router.get(
    "/conversations/{conversation_id}/tasks",
    response_model=list[TaskResponse],
    summary="List tasks inside an owned conversation",
)
def get_conversation_tasks(
    conversation_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TaskResponse]:
    response.headers["Cache-Control"] = "no-store"
    tasks = list_conversation_tasks(db, user_id=current_user.id, conversation_id=conversation_id)
    return [TaskResponse.model_validate(t) for t in tasks]


@tasks_router.post(
    "/conversations/{conversation_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a single active task in an owned conversation",
)
def post_start_task(
    conversation_id: uuid.UUID,
    payload: TaskStartRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> TaskResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    req_id = _request_id_from_headers(request)
    return _run_with_optional_idempotency(
        db,
        user_id=auth.user.id,
        operation="task.start",
        idempotency_key=idempotency_key,
        payload={"conversation_id": str(conversation_id), **payload.model_dump(mode="json")},
        success_status=status.HTTP_201_CREATED,
        resource_type="task",
        fn=lambda: TaskResponse.model_validate(
            start_task(
                db,
                user_id=auth.user.id,
                conversation_id=conversation_id,
                goal=payload.goal,
                request_id=req_id,
            )
        ),
        resource_id_getter=lambda task: task.id,
    )


@tasks_router.post(
    "/tasks/{task_id}/end",
    response_model=EndTaskResponse,
    summary="Complete an active task and expire its task-scoped preferences",
)
def post_end_task(
    task_id: uuid.UUID,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> EndTaskResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    req_id = _request_id_from_headers(request)

    def _do_end() -> EndTaskResponse:
        task, expired_count = end_task(
            db,
            user_id=auth.user.id,
            task_id=task_id,
            request_id=req_id,
        )
        return EndTaskResponse(
            task=TaskResponse.model_validate(task),
            expired_items_count=expired_count,
        )

    return _run_with_optional_idempotency(
        db,
        user_id=auth.user.id,
        operation="task.end",
        idempotency_key=idempotency_key,
        payload={"task_id": str(task_id)},
        success_status=status.HTTP_200_OK,
        resource_type="task",
        fn=_do_end,
        resource_id_getter=lambda res: res.task.id,
    )
