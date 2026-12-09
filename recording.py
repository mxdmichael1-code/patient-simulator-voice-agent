"""LiveKit Egress recording and small, local call artifacts."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config as S3Config
from livekit import api

from config import Config


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CallArtifacts:
    def __init__(self, path: Path, metadata: dict):
        path.mkdir(parents=True, exist_ok=False)
        self.path = path
        self.origin = time.time()
        self.started_monotonic = time.monotonic()
        self.messages: dict[str, dict] = {}
        self.metadata = {**metadata, "started_at": utc_now(), "status": "starting"}
        self.flush()

    def flush(self) -> None:
        # Replace whole files atomically so an interrupted call retains readable evidence.
        ordered = sorted(self.messages.values(), key=lambda row: row["timestamp_seconds"])
        self.write_json("metadata.json", self.metadata)
        self.write_json("transcript.json", {
            "time_origin_unix": self.origin,
            "time_origin": "egress start when available, otherwise local run start",
            "timestamp_note": "SDK speech timestamps when available; message creation time otherwise. Not sample-aligned.",
            "messages": ordered,
        })
        lines = []
        for row in ordered:
            seconds = row["timestamp_seconds"]
            minutes, seconds = divmod(seconds, 60)
            suffix = " [interrupted]" if row["interrupted"] else ""
            lines.append(f"[{int(minutes):02d}:{seconds:06.3f}] {row['speaker']}{suffix}: {row['text']}")
        self.write_text("transcript.txt", "\n".join(lines) + ("\n" if lines else ""))

    def write_json(self, filename: str, data: object) -> None:
        self.write_text(filename, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    def write_text(self, filename: str, text: str) -> None:
        destination = self.path / filename
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(destination)

    def add_message(self, item) -> None:
        if item.role not in ("user", "assistant") or not item.text_content:
            return
        metrics = dict(item.metrics)
        timestamp = metrics.get("started_speaking_at", item.created_at)
        self.messages[item.id] = {
            "id": item.id,
            "speaker": "receptionist" if item.role == "user" else "patient",
            "timestamp_seconds": round(max(0.0, timestamp - self.origin), 3),
            "timestamp_source": "speech_start" if "started_speaking_at" in metrics else "message_created",
            "created_at_unix": item.created_at,
            "text": item.text_content,
            "interrupted": item.interrupted,
            "metrics": metrics,
        }
        self.flush()

    def add_metric(self, metric) -> None:
        with (self.path / "metrics.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(metric.model_dump(mode="json")) + "\n")

    def add_event(self, event: str, **details) -> None:
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps({
                "at": utc_now(),
                "elapsed_seconds": round(time.monotonic() - self.started_monotonic, 3),
                "event": event,
                **details,
            }, ensure_ascii=False) + "\n")


def make_egress_request(config: Config, room_name: str, key: str) -> api.StartEgressRequest:
    return api.StartEgressRequest(
        room_name=room_name,
        template=api.TemplateSource(audio_only=True),
        outputs=[api.Output(file=api.FileOutput(file_type=api.EncodedFileType.OGG, filepath=key))],
        storage=api.StorageConfig(s3=api.S3Upload(
            access_key=config.s3_access_key, secret=config.s3_secret_key,
            region=config.s3_region, endpoint=config.s3_endpoint,
            bucket=config.s3_bucket, force_path_style=config.s3_force_path_style,
        )),
    )


async def get_egress(lk: api.LiveKitAPI, egress_id: str):
    result = await lk.egress.list_egress(api.ListEgressRequest(egress_id=egress_id))
    if not result.items:
        raise RuntimeError(f"Egress {egress_id} was not found")
    return result.items[0]


async def wait_for_egress(lk: api.LiveKitAPI, egress_id: str, desired: int, timeout: float):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        info = await get_egress(lk, egress_id)
        if info.status == desired:
            return info
        if info.status not in (api.EGRESS_STARTING, api.EGRESS_ACTIVE, api.EGRESS_ENDING):
            raise RuntimeError(f"Egress ended as {api.EgressStatus.Name(info.status)}: {info.error}")
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError(f"Egress did not reach {api.EgressStatus.Name(desired)}")
        await asyncio.sleep(0.5)


def download_recording(config: Config, key: str, path: Path) -> None:
    client = boto3.client(
        "s3", region_name=config.s3_region, endpoint_url=config.s3_endpoint or None,
        aws_access_key_id=config.s3_access_key, aws_secret_access_key=config.s3_secret_key,
        config=S3Config(
            connect_timeout=10, read_timeout=20, retries={"max_attempts": 2},
            s3={"addressing_style": "path" if config.s3_force_path_style else "auto"},
        ),
    )
    temporary = path.with_suffix(".ogg.part")
    try:
        client.download_file(config.s3_bucket, key, str(temporary))
        with temporary.open("rb") as file:
            if file.read(4) != b"OggS":
                raise RuntimeError("Downloaded recording does not have an OGG header")
        temporary.replace(path)
    finally:
        client.close()
        temporary.unlink(missing_ok=True)


async def finish_recording(lk, config: Config, artifacts: CallArtifacts) -> None:
    recording = artifacts.metadata["recording"]
    info = await get_egress(lk, recording["egress_id"])
    if info.status in (api.EGRESS_STARTING, api.EGRESS_ACTIVE):
        await lk.egress.stop_egress(api.StopEgressRequest(egress_id=info.egress_id))
    info = await wait_for_egress(lk, info.egress_id, api.EGRESS_COMPLETE, timeout=60)
    recording.update(
        status="egress_complete",
        started_at_unix_ns=info.started_at, ended_at_unix_ns=info.ended_at,
        file_sizes=[file.size for file in info.file_results],
    )
    artifacts.flush()
    await asyncio.to_thread(download_recording, config, recording["object_key"], artifacts.path / "recording.ogg")
    recording.update(status="downloaded", ogg_header_checked=True, both_speakers_listened_to=False)
    artifacts.flush()
