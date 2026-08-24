"""
Pydantic Schemas for AI Support Copilot, Live Chat, and Support Tickets.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    """Single chat turn representation."""

    role: str = Field(..., description="Role: 'user' or 'assistant'")
    content: str = Field(..., description="Message text content")


class ChatRequest(BaseModel):
    """Payload for AI support chat endpoint."""

    messages: list[ChatMessage] = Field(..., min_length=1, description="Conversation history turns")
    user_email: str | None = Field(default=None, description="Optional logged-in user email")


class ChatResponse(BaseModel):
    """AI Support Copilot generated response."""

    reply: str
    provider: str
    model: str


class TicketCreateRequest(BaseModel):
    """Payload for submitting a new support ticket / contact inquiry."""

    email: str = Field(..., description="Contact email address")
    full_name: str | None = Field(default=None, max_length=255, description="Customer or prospect full name")
    subject: str = Field(..., min_length=3, max_length=255, description="Inquiry subject or topic")
    message: str = Field(..., min_length=10, description="Full ticket message / question")
    source: str = Field(default="AI_CHAT", description="Source: 'AI_CHAT', 'CONTACT_FORM', 'EMAIL'")


class TicketResponse(BaseModel):
    """Support ticket detailed representation."""

    id: UUID
    ticket_number: int
    user_id: UUID | None = None
    email: str
    full_name: str | None = None
    subject: str
    message: str
    status: str
    priority: str
    source: str
    assigned_to: str | None = None
    ai_summary: str | None = None
    ai_suggested_reply: str | None = None
    staff_reply: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None


class TicketUpdateRequest(BaseModel):
    """Payload for updating ticket status or sending staff reply."""

    status: str | None = Field(default=None, description="'NEW', 'IN_PROGRESS', 'RESOLVED', 'CLOSED'")
    priority: str | None = Field(default=None, description="'LOW', 'NORMAL', 'HIGH', 'URGENT'")
    staff_reply: str | None = Field(default=None, description="Official response sent by helpdesk staff")
    assigned_to: str | None = Field(default=None, description="Assigned staff member")


class TicketListResponse(BaseModel):
    """Paginated list of support tickets."""

    items: list[TicketResponse]
    total: int
