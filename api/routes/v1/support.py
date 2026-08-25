"""
Support Tickets, AI Chat Copilot, and Customer Helpdesk Endpoints.
"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi import status as http_status
from psycopg import AsyncConnection, sql

from api.database import get_db
from api.dependencies import get_current_user, get_optional_current_user, require_admin
from api.limiter import rate_limiter
from api.schemas.auth import UserProfileResponse
from api.schemas.support import (
    ChatRequest,
    ChatResponse,
    TicketCreateRequest,
    TicketListResponse,
    TicketResponse,
    TicketUpdateRequest,
)
from api.services.ai_service import ai_support_service
from clients.email_client import email_service

router = APIRouter(prefix="/support", tags=["Support & AI Copilot"])


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="AI Support Chat Copilot",
    description="Ask a question to DamData AI Copilot with SaaS knowledge base and instant assistance.",
)
async def ai_support_chat(
    request: Request,
    response: Response,
    payload: ChatRequest,
    current_user: UserProfileResponse | None = Depends(get_optional_current_user),
) -> ChatResponse:
    """Generates intelligent support and sales responses via configured AI model with rate limiting."""
    client_ip = request.client.host if request.client else "anonymous_chat"
    key_id = f"chat_{current_user.id}" if current_user else f"chat_{client_ip}"

    is_allowed, limit, remaining, reset_epoch, retry_after = await rate_limiter.check_rate_limit(
        key_id=key_id,
        limit_per_minute=15,
    )
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(reset_epoch)

    if not is_allowed:
        response.headers["Retry-After"] = str(retry_after)
        raise HTTPException(
            status_code=http_status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Zbyt wiele zapytań do asystenta AI. Odczekaj {retry_after}s przed kolejną wiadomością.",
        )

    user_email = payload.user_email or (current_user.email if current_user else None)
    dict_messages = [{"role": msg.role, "content": msg.content} for msg in payload.messages]

    result = await ai_support_service.generate_response(
        messages=dict_messages,
        user_email=user_email,
    )

    return ChatResponse(
        reply=result["reply"],
        provider=result.get("provider", "smart_rules"),
        model=result.get("model", "damdata-knowledge-engine-v1"),
    )


@router.post(
    "/tickets",
    response_model=TicketResponse,
    status_code=http_status.HTTP_201_CREATED,
    summary="Create Support Ticket / Contact Inquiry",
    description="Submits a new customer inquiry or support request into the ticketing system.",
)
async def create_support_ticket(
    payload: TicketCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: UserProfileResponse | None = Depends(get_optional_current_user),
    db: AsyncConnection = Depends(get_db),
) -> TicketResponse:
    """Creates a new support ticket and computes AI suggested response."""
    user_id = UUID(current_user.id) if current_user else None
    email = payload.email.strip().lower()
    full_name = payload.full_name or (current_user.full_name if current_user else None)

    # Generate AI summary and suggested reply for Helpdesk staff
    ai_analysis = ai_support_service._generate_smart_fallback(
        [{"role": "user", "content": f"{payload.subject}\n{payload.message}"}]
    )
    ai_suggested_reply = ai_analysis.get("reply")

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO support_tickets (
                user_id, email, full_name, subject, message, status, priority, source, ai_suggested_reply
            )
            VALUES (
                %(user_id)s, %(email)s, %(full_name)s, %(subject)s, %(message)s, 'NEW', 'NORMAL', %(source)s, %(ai_suggested_reply)s
            )
            RETURNING id, ticket_number, user_id, email, full_name, subject, message,
                      status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                      staff_reply, created_at, updated_at, resolved_at;
            """,
            {
                "user_id": user_id,
                "email": email,
                "full_name": full_name,
                "subject": payload.subject.strip(),
                "message": payload.message.strip(),
                "source": payload.source,
                "ai_suggested_reply": ai_suggested_reply,
            },
        )
        row = await cur.fetchone()
        await db.commit()

    # Schedule confirmation email to customer and notification alert to staff in background
    background_tasks.add_task(
        email_service.send_ticket_confirmation,
        email=email,
        ticket_number=row[1],
        subject=payload.subject.strip(),
        message=payload.message.strip(),
    )
    background_tasks.add_task(
        email_service.send_admin_new_ticket_alert,
        ticket_number=row[1],
        customer_email=email,
        customer_name=full_name,
        subject=payload.subject.strip(),
        message=payload.message.strip(),
        ai_suggested_reply=ai_suggested_reply,
    )

    return TicketResponse(
        id=row[0],
        ticket_number=row[1],
        user_id=row[2],
        email=row[3],
        full_name=row[4],
        subject=row[5],
        message=row[6],
        status=row[7],
        priority=row[8],
        source=row[9],
        assigned_to=row[10],
        ai_summary=row[11],
        ai_suggested_reply=row[12],
        staff_reply=row[13],
        created_at=row[14],
        updated_at=row[15],
        resolved_at=row[16],
    )


@router.get(
    "/tickets",
    response_model=TicketListResponse,
    summary="List Support Tickets",
    description="Retrieves support tickets. Regular users see their own; Admins see all.",
)
async def list_support_tickets(
    status_filter: Annotated[
        str | None, Query(alias="status", description="Filter by status (NEW, IN_PROGRESS, RESOLVED)")
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
) -> TicketListResponse:
    """Lists tickets scoped to user role."""
    offset = (page - 1) * limit
    is_admin = current_user.is_admin

    async with db.cursor() as cur:
        if is_admin:
            # Admin sees all tickets with optional status filter
            where_conditions = []
            params: dict = {"limit": limit, "offset": offset}
            if status_filter:
                where_conditions.append(sql.SQL("status = %(status)s"))
                params["status"] = status_filter.upper()

            where_sql = sql.SQL("WHERE ") + sql.SQL(" AND ").join(where_conditions) if where_conditions else sql.SQL("")

            count_query = sql.SQL("SELECT COUNT(*) FROM support_tickets ") + where_sql + sql.SQL(";")
            await cur.execute(count_query, params)
            total_count = (await cur.fetchone())[0]

            list_query = (
                sql.SQL(
                    """
                    SELECT id, ticket_number, user_id, email, full_name, subject, message,
                           status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                           staff_reply, created_at, updated_at, resolved_at
                    FROM support_tickets
                    """
                )
                + where_sql
                + sql.SQL(
                    """
                    ORDER BY created_at DESC
                    LIMIT %(limit)s OFFSET %(offset)s;
                    """
                )
            )
            await cur.execute(list_query, params)
        else:
            # Regular user sees only their own tickets
            params = {
                "user_id": UUID(current_user.id),
                "email": current_user.email.lower(),
                "limit": limit,
                "offset": offset,
            }
            await cur.execute(
                """
                SELECT COUNT(*) FROM support_tickets
                WHERE user_id = %(user_id)s OR email = %(email)s;
                """,
                params,
            )
            total_count = (await cur.fetchone())[0]

            await cur.execute(
                """
                SELECT id, ticket_number, user_id, email, full_name, subject, message,
                       status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                       staff_reply, created_at, updated_at, resolved_at
                FROM support_tickets
                WHERE user_id = %(user_id)s OR email = %(email)s
                ORDER BY created_at DESC
                LIMIT %(limit)s OFFSET %(offset)s;
                """,
                params,
            )

        rows = await cur.fetchall()

    items = [
        TicketResponse(
            id=r[0],
            ticket_number=r[1],
            user_id=r[2],
            email=r[3],
            full_name=r[4],
            subject=r[5],
            message=r[6],
            status=r[7],
            priority=r[8],
            source=r[9],
            assigned_to=r[10],
            ai_summary=r[11],
            ai_suggested_reply=r[12],
            staff_reply=r[13],
            created_at=r[14],
            updated_at=r[15],
            resolved_at=r[16],
        )
        for r in rows
    ]

    return TicketListResponse(items=items, total=total_count)


@router.get(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    summary="Get Ticket Details",
    description="Retrieves a single support ticket by ID.",
)
async def get_support_ticket(
    ticket_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
) -> TicketResponse:
    """Fetches ticket details enforcing role access control."""
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, ticket_number, user_id, email, full_name, subject, message,
                   status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                   staff_reply, created_at, updated_at, resolved_at
            FROM support_tickets
            WHERE id = %(id)s;
            """,
            {"id": ticket_id},
        )
        row = await cur.fetchone()

    if not row:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Support ticket not found.",
        )

    # Allow if Admin OR owner of ticket
    if not current_user.is_admin and str(row[2]) != current_user.id and row[3] != current_user.email:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this ticket.",
        )

    return TicketResponse(
        id=row[0],
        ticket_number=row[1],
        user_id=row[2],
        email=row[3],
        full_name=row[4],
        subject=row[5],
        message=row[6],
        status=row[7],
        priority=row[8],
        source=row[9],
        assigned_to=row[10],
        ai_summary=row[11],
        ai_suggested_reply=row[12],
        staff_reply=row[13],
        created_at=row[14],
        updated_at=row[15],
        resolved_at=row[16],
    )


@router.patch(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    summary="Update Ticket / Resolve with Staff Reply",
    description="Updates ticket status, assigns staff member, or records resolution reply (Admin/Staff only).",
)
async def update_support_ticket(
    ticket_id: UUID,
    payload: TicketUpdateRequest,
    background_tasks: BackgroundTasks,
    current_admin: UserProfileResponse = Depends(require_admin),
    db: AsyncConnection = Depends(get_db),
) -> TicketResponse:
    """Updates ticket status and staff reply (Admin only)."""
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, ticket_number, user_id, email, full_name, subject, message,
                   status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                   staff_reply, created_at, updated_at, resolved_at
            FROM support_tickets
            WHERE id = %(id)s;
            """,
            {"id": ticket_id},
        )
        existing = await cur.fetchone()

        if not existing:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Support ticket not found.",
            )

        new_status = payload.status.upper() if payload.status else existing[7]
        new_priority = payload.priority.upper() if payload.priority else existing[8]
        new_staff_reply = payload.staff_reply if payload.staff_reply is not None else existing[13]
        new_assigned_to = payload.assigned_to if payload.assigned_to is not None else existing[10]
        resolved_at = (
            datetime.now(UTC)
            if new_status in ("RESOLVED", "CLOSED") and existing[7] not in ("RESOLVED", "CLOSED")
            else existing[16]
        )

        await cur.execute(
            """
            UPDATE support_tickets
            SET status = %(status)s,
                priority = %(priority)s,
                staff_reply = %(staff_reply)s,
                assigned_to = %(assigned_to)s,
                resolved_at = %(resolved_at)s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %(id)s
            RETURNING id, ticket_number, user_id, email, full_name, subject, message,
                      status, priority, source, assigned_to, ai_summary, ai_suggested_reply,
                      staff_reply, created_at, updated_at, resolved_at;
            """,
            {
                "id": ticket_id,
                "status": new_status,
                "priority": new_priority,
                "staff_reply": new_staff_reply,
                "assigned_to": new_assigned_to,
                "resolved_at": resolved_at,
            },
        )
        updated_row = await cur.fetchone()
        await db.commit()

    # Dispatch staff response email to customer if a new reply was provided
    if payload.staff_reply and payload.staff_reply.strip() and payload.staff_reply.strip() != (existing[13] or ""):
        background_tasks.add_task(
            email_service.send_ticket_reply_to_customer,
            email=existing[3],
            ticket_number=existing[1],
            subject=existing[5],
            staff_reply=payload.staff_reply.strip(),
        )

    return TicketResponse(
        id=updated_row[0],
        ticket_number=updated_row[1],
        user_id=updated_row[2],
        email=updated_row[3],
        full_name=updated_row[4],
        subject=updated_row[5],
        message=updated_row[6],
        status=updated_row[7],
        priority=updated_row[8],
        source=updated_row[9],
        assigned_to=updated_row[10],
        ai_summary=updated_row[11],
        ai_suggested_reply=updated_row[12],
        staff_reply=updated_row[13],
        created_at=updated_row[14],
        updated_at=updated_row[15],
        resolved_at=updated_row[16],
    )
