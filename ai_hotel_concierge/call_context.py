"""Call and participant metadata extraction utilities."""

from __future__ import annotations

import re
import uuid
from typing import Any, TypedDict
from urllib.parse import urlparse

from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import get_transport_client_id
from pipecat.transports.base_transport import BaseTransport


class ParticipantContext(TypedDict):
    participant_id: str
    participant_name: str
    from_number: str
    room_number: str


def sanitize_identifier(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "")
    return cleaned.strip("-_.")[:120]


def extract_call_id_from_body(body: Any) -> str:
    if hasattr(body, "model_dump"):
        body = body.model_dump()
    if not isinstance(body, dict):
        return ""

    for key in ("call_id", "callId", "CallUUID", "call_uuid", "callSid"):
        value = body.get(key)
        if value:
            return str(value)

    dialin = body.get("dialin_settings")
    if hasattr(dialin, "model_dump"):
        dialin = dialin.model_dump()
    if isinstance(dialin, dict):
        for key in ("call_id", "callId"):
            value = dialin.get(key)
            if value:
                return str(value)

    return ""


def extract_room_name(room_url: str) -> str:
    if not room_url:
        return ""
    path = urlparse(room_url).path.strip("/")
    if not path:
        return ""
    segments = [segment for segment in path.split("/") if segment]
    return segments[-1] if segments else ""


def resolve_call_id(transport: BaseTransport, runner_args: RunnerArguments) -> str:
    body_call_id = sanitize_identifier(extract_call_id_from_body(getattr(runner_args, "body", None)))
    if body_call_id:
        return body_call_id

    room_name = sanitize_identifier(extract_room_name(getattr(transport, "room_url", "")))
    if room_name:
        return f"daily-{room_name}"

    return uuid.uuid4().hex


def extract_participant_metadata(
    transport: BaseTransport, runner_args: RunnerArguments, client: Any | None = None
) -> ParticipantContext:
    metadata: ParticipantContext = {
        "participant_id": "",
        "participant_name": "",
        "from_number": "",
        "room_number": "",
    }

    body = getattr(runner_args, "body", {})
    if hasattr(body, "model_dump"):
        body = body.model_dump()
    if isinstance(body, dict):
        for key in ("from_number", "from", "From", "caller", "caller_number"):
            value = body.get(key)
            if value:
                metadata["from_number"] = str(value)
                break
        for key in ("room_number", "roomNumber", "room", "room_no", "roomNo", "room_id"):
            value = body.get(key)
            if value:
                metadata["room_number"] = str(value)
                break

        dialin = body.get("dialin_settings")
        if hasattr(dialin, "model_dump"):
            dialin = dialin.model_dump()
        if isinstance(dialin, dict):
            dialin_from = dialin.get("From") or dialin.get("from")
            if dialin_from:
                metadata["from_number"] = str(dialin_from)
            for key in ("room_number", "roomNumber", "room", "room_no", "roomNo", "room_id"):
                value = dialin.get(key)
                if value:
                    metadata["room_number"] = str(value)
                    break

    if isinstance(client, dict):
        participant_id = client.get("id") or client.get("participantId")
        if participant_id:
            metadata["participant_id"] = str(participant_id)

        info = client.get("info") if isinstance(client.get("info"), dict) else {}
        participant_name = (
            client.get("name")
            or client.get("userName")
            or client.get("user_name")
            or client.get("username")
            or info.get("userName")
            or info.get("name")
            or info.get("displayName")
        )
        if participant_name:
            metadata["participant_name"] = str(participant_name)

        from_number = (
            client.get("From")
            or client.get("from")
            or client.get("phone")
            or client.get("phoneNumber")
            or client.get("phone_number")
        )
        if from_number:
            metadata["from_number"] = str(from_number)

        room_number = (
            client.get("room")
            or client.get("roomNumber")
            or client.get("room_number")
            or info.get("room")
            or info.get("roomNumber")
            or info.get("room_number")
        )
        if room_number:
            metadata["room_number"] = str(room_number)

    if not metadata["participant_id"] and client is not None:
        extracted_id = get_transport_client_id(transport, client)
        if extracted_id:
            metadata["participant_id"] = str(extracted_id)

    if not metadata["participant_id"]:
        metadata["participant_id"] = "web_guest"

    return metadata
