"""Local configuration and scenario validation; these functions do not use the network."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
ASSESSMENT_NUMBER = "+18054398008"
LLM_MODEL = "gpt-6-luna"
DEFAULT_VOICE = "f786b574-daa5-4673-aa0c-cbe3e8534c02"
E164 = re.compile(r"\+[1-9][0-9]{7,14}\Z")
SIGNALWIRE_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sip\.signalwire\.com\Z")
SIP_USERNAME = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")


def load_scenarios(path: Path = ROOT / "scenarios.json") -> dict[str, dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError("scenarios.json must contain a nonempty JSON list")
    scenarios = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each scenario must be an object")
        for key in ("id", "reason_for_calling", "goal"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f"Scenario requires a nonempty {key}")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", item["id"]):
            raise ValueError("Scenario id must be a short lowercase identifier")
        if item["id"] in scenarios:
            raise ValueError(f"Duplicate scenario id: {item['id']}")
        patient = item.get("patient")
        if not isinstance(patient, dict) or not isinstance(patient.get("name"), str) or not patient["name"].strip():
            raise ValueError(f"{item['id']}: patient.name is required")
        if not isinstance(item.get("facts"), dict):
            raise ValueError(f"{item['id']}: facts must be an object")
        for key in ("behavior", "instructions"):
            value = item.get(key)
            if not isinstance(value, list) or not value or not all(isinstance(s, str) and s.strip() for s in value):
                raise ValueError(f"{item['id']}: {key} must be a nonempty list of strings")
        scenarios[item["id"]] = item
    return scenarios


def require_authorized_destination(number: str) -> str:
    if number != ASSESSMENT_NUMBER:
        raise ValueError(f"Only the assessment destination {ASSESSMENT_NUMBER} is permitted")
    return number


@dataclass(frozen=True)
class Config:
    livekit_url: str = ""
    livekit_api_key: str = field(default="", repr=False)
    livekit_api_secret: str = field(default="", repr=False)
    deepgram_api_key: str = field(default="", repr=False)
    openai_api_key: str = field(default="", repr=False)
    cartesia_api_key: str = field(default="", repr=False)
    sip_trunk_id: str = ""
    sip_provider: str = "signalwire"
    signalwire_call_mode: str = "rest_bridge"
    signalwire_space_url: str = ""
    signalwire_project_id: str = ""
    signalwire_api_token: str = field(default="", repr=False)
    livekit_sip_host: str = ""
    signalwire_sip_domain: str = ""
    signalwire_sip_username: str = field(default="", repr=False)
    signalwire_sip_password: str = field(default="", repr=False)
    caller_number: str = ""
    target_number: str = ASSESSMENT_NUMBER
    voice_id: str = DEFAULT_VOICE
    max_call_seconds: int = 240
    ring_timeout_seconds: int = 45
    s3_bucket: str = ""
    s3_region: str = ""
    s3_access_key: str = field(default="", repr=False)
    s3_secret_key: str = field(default="", repr=False)
    s3_endpoint: str = ""
    s3_force_path_style: bool = False
    output_dir: Path = ROOT / "outputs"

    @classmethod
    def from_env(cls) -> Config:
        names = {
            "livekit_url": "LIVEKIT_URL", "livekit_api_key": "LIVEKIT_API_KEY",
            "livekit_api_secret": "LIVEKIT_API_SECRET", "deepgram_api_key": "DEEPGRAM_API_KEY",
            "openai_api_key": "OPENAI_API_KEY", "cartesia_api_key": "CARTESIA_API_KEY",
            "sip_trunk_id": "SIP_OUTBOUND_TRUNK_ID", "caller_number": "SIP_CALLER_NUMBER",
            "signalwire_sip_domain": "SIGNALWIRE_SIP_DOMAIN",
            "signalwire_sip_username": "SIGNALWIRE_SIP_USERNAME",
            "signalwire_sip_password": "SIGNALWIRE_SIP_PASSWORD",
            "signalwire_space_url": "SIGNALWIRE_SPACE_URL",
            "signalwire_project_id": "SIGNALWIRE_PROJECT_ID",
            "signalwire_api_token": "SIGNALWIRE_API_TOKEN",
            "livekit_sip_host": "LIVEKIT_SIP_HOST",
            "s3_bucket": "RECORDING_S3_BUCKET", "s3_region": "RECORDING_S3_REGION",
            "s3_access_key": "RECORDING_S3_ACCESS_KEY", "s3_secret_key": "RECORDING_S3_SECRET_KEY",
            "s3_endpoint": "RECORDING_S3_ENDPOINT",
        }
        values = {key: os.getenv(env, "").strip() for key, env in names.items()}
        values.update(
            sip_provider=os.getenv("SIP_PROVIDER", "signalwire").strip().lower(),
            signalwire_call_mode=os.getenv("SIGNALWIRE_CALL_MODE", "rest_bridge").strip().lower(),
            target_number=os.getenv("ASSESSMENT_PHONE_NUMBER", ASSESSMENT_NUMBER).strip(),
            voice_id=os.getenv("CARTESIA_VOICE_ID", DEFAULT_VOICE).strip(),
            max_call_seconds=int(os.getenv("MAX_CALL_SECONDS", "240")),
            ring_timeout_seconds=int(os.getenv("RING_TIMEOUT_SECONDS", "45")),
            s3_force_path_style=os.getenv("RECORDING_S3_FORCE_PATH_STYLE", "false").lower() == "true",
        )
        config = cls(**values)
        config.validate()
        return config

    def validate(self) -> None:
        require_authorized_destination(self.target_number)
        if self.sip_provider not in ("signalwire", "generic"):
            raise ValueError("SIP_PROVIDER must be signalwire or generic")
        if self.sip_provider == "signalwire":
            if self.signalwire_call_mode not in ("rest_bridge", "sip"):
                raise ValueError("SIGNALWIRE_CALL_MODE must be rest_bridge or sip")
            if self.signalwire_space_url:
                space = urlparse(self.signalwire_space_url)
                if (space.scheme != "https" or not space.hostname or space.username or space.password
                        or space.path not in ("", "/") or space.query or space.fragment
                        or space.port or not re.fullmatch(r"[a-z0-9-]+\.signalwire\.com", space.hostname)):
                    raise ValueError("SIGNALWIRE_SPACE_URL must be your https://<space>.signalwire.com origin")
            if self.signalwire_project_id and not re.fullmatch(r"[a-fA-F0-9-]{36}", self.signalwire_project_id):
                raise ValueError("SIGNALWIRE_PROJECT_ID must be the project UUID")
            if self.livekit_sip_host and not re.fullmatch(r"[a-z0-9-]+\.sip\.livekit\.cloud", self.livekit_sip_host):
                raise ValueError("LIVEKIT_SIP_HOST must be your project's hostname ending in .sip.livekit.cloud")
            if self.signalwire_sip_domain and not SIGNALWIRE_DOMAIN.fullmatch(self.signalwire_sip_domain):
                raise ValueError("SIGNALWIRE_SIP_DOMAIN must be the hostname shown on your SIP Credential, ending in .sip.signalwire.com; omit sip:, ports, and paths")
            if self.signalwire_sip_username and not SIP_USERNAME.fullmatch(self.signalwire_sip_username):
                raise ValueError("SIGNALWIRE_SIP_USERNAME must use letters, numbers, underscores, dots, or hyphens")
        if self.caller_number and not E164.fullmatch(self.caller_number):
            raise ValueError("SIP_CALLER_NUMBER must be in E.164 format")
        if self.caller_number == self.target_number:
            raise ValueError("SIP_CALLER_NUMBER must be a number you own and have purchased or verified with your provider")
        if self.livekit_url:
            url = urlparse(self.livekit_url)
            if url.scheme != "wss" or not url.hostname or url.username or url.password:
                raise ValueError("LIVEKIT_URL must be a wss:// LiveKit server URL")
        if self.s3_endpoint:
            url = urlparse(self.s3_endpoint)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("RECORDING_S3_ENDPOINT must be an https:// storage endpoint")
        if not 30 <= self.max_call_seconds <= 600:
            raise ValueError("MAX_CALL_SECONDS must be between 30 and 600")
        if not 5 <= self.ring_timeout_seconds <= 80:
            raise ValueError("RING_TIMEOUT_SECONDS must be between 5 and 80")
        if not self.voice_id:
            raise ValueError("CARTESIA_VOICE_ID cannot be empty")

    def missing(self) -> list[str]:
        required = {
            "LIVEKIT_URL": self.livekit_url, "LIVEKIT_API_KEY": self.livekit_api_key,
            "LIVEKIT_API_SECRET": self.livekit_api_secret, "DEEPGRAM_API_KEY": self.deepgram_api_key,
            "OPENAI_API_KEY": self.openai_api_key, "CARTESIA_API_KEY": self.cartesia_api_key,
            "SIP_CALLER_NUMBER": self.caller_number,
            "RECORDING_S3_BUCKET": self.s3_bucket, "RECORDING_S3_REGION": self.s3_region,
            "RECORDING_S3_ACCESS_KEY": self.s3_access_key,
            "RECORDING_S3_SECRET_KEY": self.s3_secret_key,
        }
        if self.sip_provider == "signalwire":
            if self.signalwire_call_mode == "rest_bridge":
                required.update(SIGNALWIRE_SPACE_URL=self.signalwire_space_url,
                                SIGNALWIRE_PROJECT_ID=self.signalwire_project_id,
                                SIGNALWIRE_API_TOKEN=self.signalwire_api_token,
                                LIVEKIT_SIP_HOST=self.livekit_sip_host)
            else:
                required["SIP_OUTBOUND_TRUNK_ID"] = self.sip_trunk_id
                required.update(SIGNALWIRE_SIP_DOMAIN=self.signalwire_sip_domain,
                                SIGNALWIRE_SIP_USERNAME=self.signalwire_sip_username,
                                SIGNALWIRE_SIP_PASSWORD=self.signalwire_sip_password)
        else:
            required["SIP_OUTBOUND_TRUNK_ID"] = self.sip_trunk_id
        return [key for key, value in required.items() if not value]

    def require_signalwire_identity(self) -> None:
        self.validate()
        if not self.signalwire_sip_domain or not self.signalwire_sip_username:
            raise ValueError("Configure SIGNALWIRE_SIP_DOMAIN and SIGNALWIRE_SIP_USERNAME before using the SignalWire trunk")

    def require_ready(self) -> None:
        self.validate()
        if missing := self.missing():
            raise ValueError("Configure: " + ", ".join(missing))

    def redact(self, text: str) -> str:
        for secret in (self.livekit_api_key, self.livekit_api_secret, self.deepgram_api_key,
                       self.openai_api_key, self.cartesia_api_key, self.s3_access_key, self.s3_secret_key,
                       self.signalwire_sip_username, self.signalwire_sip_password,
                       self.signalwire_api_token):
            if secret:
                text = text.replace(secret, "[redacted]")
        return text
