import hashlib
import os
import uuid
from collections.abc import Iterable
from pathlib import Path

from fastapi import HTTPException, Response, UploadFile
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from src.recording.constants import CHUNK_SIZE, PARTIAL_SUFFIX
from src.recording.model import Recording
from src.recording.repository import RecordingRepository
from src.recording.schema.request import UploadRecordingRequest
from src.recording.schema.update import RecordingUpdate
from src.recording.task import process_recording
from src.shared.audit_request.log import audit_log, current_audit_request_id
from src.shared.config import settings


async def _copy_in_chunks(upload: UploadFile, destination: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with destination.open("wb") as output:
        while chunk := await upload.read(CHUNK_SIZE):
            _ = output.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        output.flush()
        os.fsync(output.fileno())
    return size, digest.hexdigest()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _discard(paths: Iterable[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _discard_empty_folder(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass


async def upload_recording_service(
    request: UploadRecordingRequest,
    session: AsyncSession,
) -> Response:

    folder_name = f"{request.date.isoformat()}-{request.contact}-{request.direction}"

    folder = settings.recordings_dir / folder_name

    if not folder.resolve().is_relative_to(settings.recordings_dir.resolve()):
        raise HTTPException(status_code=422, detail="contact: invalid recording folder")

    files = {
        "mixed": folder / f"mixed.{request.mixed.filename.split('.')[-1].lower()}",  # pyright: ignore[reportOptionalMemberAccess]
        "uplink": folder / f"uplink.{request.uplink.filename.split('.')[-1].lower()}",  # pyright: ignore[reportOptionalMemberAccess]
        "downlink": folder
        / f"downlink.{request.downlink.filename.split('.')[-1].lower()}",  # pyright: ignore[reportOptionalMemberAccess]
    }

    repository = RecordingRepository(session)
    previous = await repository.get_by_folder(folder_name)
    if previous is not None and previous.deleted_at is not None:
        _ = await repository.lock_by_folder(folder_name)

    existed = folder.exists()
    folder.mkdir(exist_ok=True)
    uploads = {
        "mixed": request.mixed,
        "uplink": request.uplink,
        "downlink": request.downlink,
    }
    partials = {
        name: file.with_name(f"{file.name}.{uuid.uuid4().hex}{PARTIAL_SUFFIX}")
        for name, file in files.items()
    }

    try:
        copied = {
            name: await _copy_in_chunks(upload, partials[name])
            for name, upload in uploads.items()
        }
        sizes: dict[str, JsonValue] = {name: size for name, (size, _) in copied.items()}
        hashes = {name: digest for name, (_, digest) in copied.items()}

        await audit_log(
            "INFO",
            "Recording received",
            {
                "date": request.date.isoformat(),
                "direction": request.direction,
                "sizes": sizes,
            },
        )

        if (
            existed
            and all(file.exists() for file in files.values())
            and all(_hash_file(file) == hashes[name] for name, file in files.items())
        ):
            _discard(partials.values())
            await audit_log("INFO", "Recording already exists with the same content")
            return Response(status_code=200)

        if existed:
            await audit_log("INFO", "Overwriting existing recording with new content")

        for name, file in files.items():
            _ = partials[name].replace(file)
    except BaseException:
        _discard(partials.values())
        if not existed:
            _discard_empty_folder(folder)
        raise

    audio_format = files["mixed"].suffix
    recording = await repository.get_by_folder(folder_name)
    if recording is None:
        recording = await repository.create(
            Recording(
                folder=folder_name,
                date=request.date,
                contact=request.contact,
                direction=request.direction,
                audio_format=audio_format,  # pyright: ignore[reportArgumentType]
                mixed_sha256=hashes["mixed"],
                uplink_sha256=hashes["uplink"],
                downlink_sha256=hashes["downlink"],
                audit_request_id=current_audit_request_id.get(),
            ),
            actor="request",
        )
        version = recording.version
    else:
        version = recording.version + 1
        await repository.update(
            recording.id,
            RecordingUpdate(
                audio_format=audio_format,  # pyright: ignore[reportArgumentType]
                mixed_sha256=hashes["mixed"],
                uplink_sha256=hashes["uplink"],
                downlink_sha256=hashes["downlink"],
                version=version,
                status="pending",
                progress=None,
                estimated_finish_at=None,
                audit_request_id=current_audit_request_id.get(),
                deleted_at=None,
            ),
            actor="request",
        )

    await audit_log("INFO", "Recording saved", {"recording_id": str(recording.id)})

    job_id = await process_recording.configure(lock=str(recording.id)).defer_async(
        recording_id=str(recording.id), version=version
    )
    await audit_log("INFO", "Recording queued for processing", {"job_id": job_id})

    return Response(status_code=201)
