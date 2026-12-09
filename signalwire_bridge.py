"""SIP-first SignalWire transport; all conversation intelligence stays in LiveKit."""

from __future__ import annotations

import json
import secrets
from uuid import uuid4
from xml.etree import ElementTree as ET

import aiohttp
from google.protobuf.duration_pb2 import Duration
from livekit import api

from config import Config, require_authorized_destination

TERMINAL_STATUSES = {"completed", "busy", "failed", "no-answer", "canceled"}
SAFE_CALL_FIELDS = (
    "sid", "parent_call_sid", "to", "from", "status", "direction", "start_time", "end_time",
    "duration", "price", "price_unit", "sip_result_code", "audio_in_media_packet_count",
    "audio_out_media_packet_count", "audio_in_mos", "audio_rtt_avg",
)


def bridge_instructions(config: Config) -> str:
    """The only PSTN destination in these instructions is the assessment line."""
    config.validate()
    root = ET.Element("Response")
    dial = ET.SubElement(root, "Dial", callerId=config.caller_number,
                         timeout=str(config.ring_timeout_seconds), timeLimit=str(config.max_call_seconds))
    ET.SubElement(dial, "Number").text = require_authorized_destination(config.target_number)
    ET.SubElement(root, "Hangup")
    return ET.tostring(root, encoding="unicode")


class SignalWireBridge:
    def __init__(self, config: Config, lk, artifacts):
        self.config, self.lk, self.artifacts = config, lk, artifacts
        self.username = "patientbridge-" + uuid4().hex
        self._password = secrets.token_urlsafe(32)
        self.trunk_id = self.rule_id = self.call_sid = ""
        self.calls = {}
        self.http = aiohttp.ClientSession(
            auth=aiohttp.BasicAuth(config.signalwire_project_id, config.signalwire_api_token),
            timeout=aiohttp.ClientTimeout(total=20),
        )
        self.base = (config.signalwire_space_url.rstrip("/")
                     + "/api/laml/2010-04-01/Accounts/" + config.signalwire_project_id + "/Calls")

    async def request(self, method, suffix="", **kwargs):
        # Never log request bodies: SIP authentication is carried in this form.
        async with self.http.request(method, self.base + suffix, allow_redirects=False, **kwargs) as response:
            body = await response.json(content_type=None)
            if response.status >= 300:
                code = body.get("code", "unknown") if isinstance(body, dict) else "unknown"
                raise RuntimeError(f"SignalWire API HTTP {response.status}, code {code}")
            return body

    async def prepare(self, room_name):
        await self.request("GET", params={"PageSize": "1"})
        trunk = await self.lk.sip.create_sip_inbound_trunk(api.CreateSIPInboundTrunkRequest(
            trunk=api.SIPInboundTrunkInfo(
                name="patient-simulator-ephemeral", numbers=[self.username],
                auth_username=self.username, auth_password=self._password,
                max_call_duration=Duration(seconds=self.config.max_call_seconds + self.config.ring_timeout_seconds + 30),
                media=api.SIPMediaConfig(encryption=api.SIP_MEDIA_ENCRYPT_ALLOW),
            ),
        ))
        self.trunk_id = trunk.sip_trunk_id
        self.artifacts.metadata["bridge_inbound_trunk_id"] = self.trunk_id
        self.artifacts.flush()
        rule = await self.lk.sip.create_sip_dispatch_rule(api.CreateSIPDispatchRuleRequest(
            dispatch_rule=api.SIPDispatchRuleInfo(
                name="patient-simulator-ephemeral", trunk_ids=[self.trunk_id],
                rule=api.SIPDispatchRule(dispatch_rule_direct=api.SIPDispatchRuleDirect(room_name=room_name)),
            ),
        ))
        self.rule_id = rule.sip_dispatch_rule_id
        self.artifacts.metadata["bridge_dispatch_rule_id"] = self.rule_id
        self.artifacts.add_event("bridge_prepared", inbound_trunk_id=self.trunk_id, dispatch_rule_id=self.rule_id)
        self.artifacts.flush()

    async def dial(self):
        # SignalWire first calls the authenticated room. Only after that SIP leg
        # answers does cXML dial the PSTN assessment, so its greeting is captured.
        payload = {
            "To": f"sip:{self.username}@{self.config.livekit_sip_host};transport=tcp",
            "From": self.config.caller_number,
            "SipAuthUsername": self.username, "SipAuthPassword": self._password,
            "Timeout": "20", "Twiml": bridge_instructions(self.config),
        }
        result = await self.request("POST", data=payload)
        self.call_sid = result["sid"]
        self.artifacts.metadata["signalwire_call_sid"] = self.call_sid
        self.save_call(result)
        self.artifacts.add_event("bridge_sip_call_created", signalwire_call_sid=self.call_sid)
        self.artifacts.flush()

    def save_call(self, call):
        safe = {key: call[key] for key in SAFE_CALL_FIELDS if key in call}
        previous = self.calls.get(call.get("sid"), {})
        self.calls[call["sid"]] = safe
        if safe.get("status") != previous.get("status"):
            self.artifacts.add_event("carrier_call_status", call=safe)
        (self.artifacts.path / "carrier_calls.json").write_text(json.dumps(list(self.calls.values()), indent=2) + "\n")

    async def poll(self):
        if not self.call_sid:
            return None
        self.save_call(await self.request("GET", "/" + self.call_sid))
        children = await self.request("GET", params={"ParentCallSid": self.call_sid, "PageSize": "20"})
        for call in children.get("calls", []):
            # Do not let an ignored server-side filter mix in unrelated calls.
            if call.get("parent_call_sid") == self.call_sid:
                self.save_call(call)
                if call.get("to") == self.config.target_number:
                    self.artifacts.metadata["carrier_pstn_status"] = call.get("status")
                    self.artifacts.flush()
                    return call.get("status")
        return None

    async def hangup(self):
        if self.call_sid:
            result = await self.request("POST", "/" + self.call_sid, data={"Status": "completed"})
            self.save_call(result)

    async def close(self):
        errors = []
        for kind, resource_id in (("dispatch_rule", self.rule_id), ("trunk", self.trunk_id)):
            if not resource_id:
                continue
            try:
                if kind == "dispatch_rule":
                    await self.lk.sip.delete_sip_dispatch_rule(api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=resource_id))
                else:
                    await self.lk.sip.delete_sip_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=resource_id))
                self.artifacts.add_event("bridge_resource_removed", kind=kind, resource_id=resource_id)
            except Exception as error:
                errors.append(f"{kind}: {self.config.redact(str(error))}")
        await self.http.close()
        if errors:
            raise RuntimeError("; ".join(errors))
