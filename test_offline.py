"""Offline checks only. Provider and telephony tests use mocks, never credentials."""

import asyncio
import contextlib
import dataclasses
import io
import inspect
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from livekit import api
from livekit.agents import AgentSession
from livekit.agents.llm import ChatContext, ChatMessage
from livekit.plugins import openai, silero
from livekit.plugins import cartesia, deepgram

import agent
import main
import recording
from config import ASSESSMENT_NUMBER, Config, LLM_MODEL, load_scenarios


class ConfigurationTests(unittest.TestCase):
    def test_scenarios_have_two_distinct_objectives(self):
        scenarios = load_scenarios()
        self.assertEqual(set(scenarios), {"basic_scheduling", "rescheduling"})
        self.assertIn("Wednesday", scenarios["rescheduling"]["facts"]["final_preference"])

    def test_duplicate_scenario_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scenarios.json"
            sample = list(load_scenarios().values())[0]
            path.write_text(json.dumps([sample, sample]))
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_scenarios(path)

    def test_missing_patient_details_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scenarios.json"
            sample = list(load_scenarios().values())[0]
            sample["patient"] = {}
            path.write_text(json.dumps([sample]))
            with self.assertRaisesRegex(ValueError, "patient.name"):
                load_scenarios(path)

    def test_destination_rejected_at_configuration_and_dial_boundary(self):
        config = Config(target_number="123")
        with self.assertRaises(ValueError):
            config.validate()
        with self.assertRaises(ValueError):
            agent.make_sip_request(config, "test-room")

    def test_caller_must_be_e164_and_distinct(self):
        for value in ("123", ASSESSMENT_NUMBER):
            with self.assertRaises(ValueError):
                Config(caller_number=value).validate()

    def test_duration_limits_and_secure_urls(self):
        for config in (Config(max_call_seconds=0), Config(ring_timeout_seconds=100),
                       Config(livekit_url="http://localhost"), Config(s3_endpoint="http://storage")):
            with self.assertRaises(ValueError):
                config.validate()

    def test_missing_keys_fail_before_call_import(self):
        with patch.dict(os.environ, {}, clear=True), patch("main.load_dotenv"), patch("builtins.print"):
            with self.assertRaises(SystemExit) as result:
                main.main(["--call"])
            self.assertEqual(result.exception.code, 2)

    def test_default_preview_never_calls(self):
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch("main.load_dotenv"), \
             patch("agent.run_call", new_callable=AsyncMock) as call, contextlib.redirect_stdout(output):
            self.assertEqual(main.main([]), 0)
        call.assert_not_awaited()
        preview = json.loads(output.getvalue())
        self.assertEqual(preview["mode"], "offline_preview")
        self.assertEqual(preview["models"]["llm"], LLM_MODEL)

    def test_sip_request_has_server_side_limits_and_fixed_destination(self):
        config = Config(sip_provider="generic")
        request = agent.make_sip_request(config, "test-room")
        self.assertEqual(request.sip_call_to, ASSESSMENT_NUMBER)
        self.assertEqual(request.sip_number, config.caller_number)
        self.assertTrue(request.wait_until_answered)
        self.assertEqual(request.max_call_duration.seconds, config.max_call_seconds)
        self.assertEqual(request.ringing_timeout.seconds, config.ring_timeout_seconds)

    def test_egress_is_room_wide_audio_only_ogg(self):
        request = recording.make_egress_request(Config(), "test-room", "call/recording.ogg")
        self.assertEqual(request.WhichOneof("source"), "template")
        self.assertTrue(request.template.audio_only)
        self.assertFalse(request.template.layout)
        self.assertFalse(request.template.custom_base_url)
        self.assertEqual(request.outputs[0].file.file_type, api.EncodedFileType.OGG)
        self.assertEqual(request.outputs[0].file.filepath, "call/recording.ogg")

    def test_transcript_labels_timestamps_and_final_metric_updates(self):
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = recording.CallArtifacts(Path(temporary) / "call", {})
            artifacts.origin = 100.0
            receptionist = ChatMessage(role="user", content=["How can I help?"], created_at=101.2)
            patient = ChatMessage(role="assistant", content=["I'd like an appointment."], created_at=103.0,
                                  metrics={"started_speaking_at": 102.5, "e2e_latency": 0.9})
            artifacts.add_message(receptionist)
            artifacts.add_message(patient)
            patient.metrics["tts_node_ttfb"] = 0.2
            artifacts.add_message(patient)
            result = json.loads((artifacts.path / "transcript.json").read_text())["messages"]
            self.assertEqual([row["speaker"] for row in result], ["receptionist", "patient"])
            self.assertEqual(result[1]["timestamp_seconds"], 2.5)
            self.assertEqual(result[1]["metrics"]["tts_node_ttfb"], 0.2)
            self.assertIn("[00:02.500] patient:", (artifacts.path / "transcript.txt").read_text())

    def test_signalwire_is_default_and_requires_sip_identity(self):
        with patch.dict(os.environ, {}, clear=True):
            config = Config.from_env()
        self.assertEqual(config.sip_provider, "signalwire")
        self.assertIn("SIGNALWIRE_SIP_DOMAIN", config.missing())
        self.assertIn("SIGNALWIRE_SIP_USERNAME", config.missing())
        with self.assertRaisesRegex(ValueError, "SIGNALWIRE_SIP_DOMAIN"):
            agent.make_sip_request(config, "test-room")

    def test_signalwire_rejects_bad_domain_or_from_user(self):
        for domain in ("sip:example.sip.signalwire.com", "example.signalwire.com", "example.sip.signalwire.com:5060", "example.sip.signalwire.com/route"):
            with self.subTest(domain=domain), self.assertRaises(ValueError):
                Config(signalwire_sip_domain=domain).validate()
        with self.assertRaises(ValueError):
            Config(signalwire_sip_username="user\r\nFrom: other").validate()
        with self.assertRaisesRegex(ValueError, "SIP_PROVIDER"):
            Config(sip_provider="unknown").validate()

    def test_signalwire_from_identity_is_separate_from_phone_caller_id(self):
        config = Config(signalwire_sip_domain="example.sip.signalwire.com",
                        signalwire_sip_username="patient-simulator", caller_number="+12025550123")
        request = agent.make_sip_request(config, "test-room")
        decoded = api.CreateSIPParticipantRequest.FromString(request.SerializeToString())
        self.assertEqual(decoded.sip_from_header.WhichOneof("uri"), "values")
        self.assertEqual(decoded.sip_from_header.values.user, config.signalwire_sip_username)
        self.assertEqual(decoded.sip_from_header.values.host, config.signalwire_sip_domain)
        self.assertEqual(decoded.sip_number, config.caller_number)
        self.assertEqual(decoded.sip_call_to, ASSESSMENT_NUMBER)

    def test_generic_trunk_has_no_from_override(self):
        request = agent.make_sip_request(Config(sip_provider="generic"), "test-room")
        self.assertFalse(request.HasField("sip_from_header"))

    def test_signalwire_username_is_not_in_configuration_repr(self):
        config = Config(signalwire_sip_username="patient-sip-identity")
        self.assertNotIn("patient-sip-identity", repr(config))
        self.assertEqual(config.redact("SIP user patient-sip-identity rejected"), "SIP user [redacted] rejected")


class SDKCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_pipeline_arguments_bind_to_installed_sdk_signatures(self):
        factories = (deepgram.STT, openai.LLM, cartesia.TTS, AgentSession)

        def checked_factory(factory):
            def create(**kwargs):
                inspect.signature(factory).bind(**kwargs)
                return Mock()
            return create

        with patch("agent.deepgram.STT", side_effect=checked_factory(factories[0])) as stt, \
             patch("agent.openai.LLM", side_effect=checked_factory(factories[1])) as llm, \
             patch("agent.cartesia.TTS", side_effect=checked_factory(factories[2])) as tts, \
             patch("agent.AgentSession", side_effect=checked_factory(factories[3])):
            agent.build_session(Config())
        self.assertEqual(stt.call_args.kwargs["model"], "nova-3")
        self.assertEqual(llm.call_args.kwargs["reasoning_effort"], "none")
        self.assertEqual(tts.call_args.kwargs["model"], "sonic-3")
        self.assertEqual(tts.call_args.kwargs["speed"], 1.0)

    async def test_real_livekit_openai_adapter_streams_luna_without_reasoning(self):
        # Exercise the actual LiveKit request path against an in-memory client.
        stream = MagicMock()
        stream.__aenter__.return_value = stream
        stream.__aiter__.return_value = []
        client = Mock()
        client._base_url.host = "api.openai.com"
        client.chat.completions.create = AsyncMock(return_value=stream)
        model = openai.LLM(model=LLM_MODEL, client=client, reasoning_effort="none",
                           verbosity="low", max_completion_tokens=180,
                           parallel_tool_calls=False)
        history = ChatContext()
        history.add_message(role="user", content="How can I help?")
        try:
            patient = agent.PatientAgent(load_scenarios()["basic_scheduling"], Config(), Mock(), asyncio.Event())
            async with model.chat(chat_ctx=history, tools=patient.tools) as result:
                async for _ in result:
                    pass
            payload = client.chat.completions.create.call_args.kwargs
            self.assertEqual(payload["model"], "gpt-6-luna")
            self.assertEqual(payload["reasoning_effort"], "none")
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["max_completion_tokens"], 180)
            self.assertEqual(payload["tools"][0]["function"]["name"], "finish_call")
        finally:
            await model.aclose()

    async def test_silero_and_builtin_turn_detector_load_locally(self):
        from livekit.agents import inference
        vad = silero.VAD.load()
        vad_stream = vad.stream()
        detector = inference.TurnDetector(version="v1-mini")
        stream = detector.stream()
        try:
            self.assertIsInstance(vad, silero.VAD)
            self.assertEqual(detector.model, "turn-detector-v1-mini")
        finally:
            await stream.aclose()
            await vad_stream.aclose()

    async def test_recording_failure_is_reported(self):
        lk = Mock()
        lk.egress.list_egress = AsyncMock(return_value=api.ListEgressResponse(items=[
            api.EgressInfo(egress_id="recording-test", status=api.EGRESS_FAILED, error="storage failure"),
        ]))
        with self.assertRaisesRegex(RuntimeError, "storage failure"):
            await recording.wait_for_egress(lk, "recording-test", api.EGRESS_ACTIVE, timeout=1)

    async def test_trunk_with_multiple_originating_numbers_rejected(self):
        lk = Mock()
        lk.sip.list_outbound_trunk = AsyncMock(return_value=api.ListSIPOutboundTrunkResponse(items=[
            api.SIPOutboundTrunkInfo(sip_trunk_id="", numbers=["", ""]),
        ]))
        with self.assertRaisesRegex(ValueError, "single originating number"):
            await agent.verify_trunk(lk, Config(sip_provider="generic"))

    async def test_existing_trunk_with_single_configured_number(self):
        lk = Mock()
        lk.sip.list_outbound_trunk = AsyncMock(return_value=api.ListSIPOutboundTrunkResponse(items=[
            api.SIPOutboundTrunkInfo(sip_trunk_id="", numbers=[""]),
        ]))
        await agent.verify_trunk(lk, Config(sip_provider="generic"))
        lk.sip.list_outbound_trunk.assert_awaited_once()

    async def test_signalwire_trunk_checks_host_and_authentication_identity(self):
        config = Config(signalwire_sip_domain="example.sip.signalwire.com",
                        signalwire_sip_username="patient-simulator", caller_number="+12025550123")
        trunk = api.SIPOutboundTrunkInfo(address=config.signalwire_sip_domain,
                                       from_host=config.signalwire_sip_domain,
                                       auth_username=config.signalwire_sip_username,
                                       numbers=[config.caller_number])
        lk = Mock()
        lk.sip.list_outbound_trunk = AsyncMock(return_value=api.ListSIPOutboundTrunkResponse(items=[trunk]))
        await agent.verify_trunk(lk, config)
        for name, value in (("address", "other.sip.signalwire.com"), ("from_host", ""),
                            ("auth_username", "other-identity")):
            with self.subTest(field=name):
                invalid = api.SIPOutboundTrunkInfo()
                invalid.CopyFrom(trunk)
                setattr(invalid, name, value)
                lk.sip.list_outbound_trunk.return_value = api.ListSIPOutboundTrunkResponse(items=[invalid])
                with self.assertRaises(ValueError):
                    await agent.verify_trunk(lk, config)


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def exercise_call(self, failure=None, duration_limit=False):
        order = []
        session = Mock()
        session.stt.aclose = AsyncMock()
        session.llm.aclose = AsyncMock()
        session.tts.aclose = AsyncMock()
        session.on.side_effect = lambda _: lambda callback: callback
        session.history.items = []
        session.aclose = AsyncMock(side_effect=lambda: order.append("session_close"))
        captured = {}

        async def start(**kwargs):
            captured["agent"] = kwargs["agent"]
        session.start = AsyncMock(side_effect=start)
        room = Mock()
        room.on.side_effect = lambda _: lambda callback: callback
        room.disconnect = AsyncMock()
        recording_track_source = Mock()
        recording_track_source.aclose = AsyncMock()

        async def publish_recording_track(*args):
            order.append("recording_track_published")
            return recording_track_source

        lk = Mock()
        lk.room.create_room = AsyncMock()
        lk.room.delete_room = AsyncMock(side_effect=lambda _: order.append("delete_room"))
        lk.room.remove_participant = AsyncMock(side_effect=lambda _: order.append("hangup"))
        lk.egress.start_egress = AsyncMock(return_value=api.EgressInfo(egress_id="recording-test"))

        async def active(*args, **kwargs):
            if failure == "recording":
                raise RuntimeError("recording unavailable")
            order.append("recording_active")
            return api.EgressInfo(egress_id="recording-test", status=api.EGRESS_ACTIVE, started_at=time.time_ns())

        async def dial(request, **kwargs):
            order.append("dial")
            if failure == "dial":
                raise TimeoutError("dial outcome unknown")
            if not duration_limit:
                captured["agent"].done.set()
            return api.SIPParticipantInfo(sip_call_id="test-call")

        async def finish(*args):
            order.append("finish_recording")
            if failure == "finalization":
                raise api.TwirpError("not_found", "recording missing", status=404)

        lk.sip.create_sip_participant = AsyncMock(side_effect=dial)
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=lk)
        cm.__aexit__ = AsyncMock(return_value=False)
        with tempfile.TemporaryDirectory() as temporary:
            config = Config(output_dir=Path(temporary), sip_provider="generic")
            if duration_limit:
                config = dataclasses.replace(config, max_call_seconds=0)
            with patch.object(Config, "require_ready"), patch("agent.api.LiveKitAPI", return_value=cm), \
                 patch("agent.rtc.Room", return_value=room), patch("agent.connect_room", new_callable=AsyncMock), \
                 patch("agent.publish_recording_track", side_effect=publish_recording_track), \
                 patch("agent.verify_trunk", new_callable=AsyncMock), patch("agent.build_session", return_value=session), \
                 patch("agent.wait_for_egress", side_effect=active), patch("agent.finish_recording", side_effect=finish):
                result = await agent.run_call(config, load_scenarios()["basic_scheduling"])
                metadata = json.loads((result.path / "metadata.json").read_text())
        return metadata, order, lk

    async def test_recording_active_before_dial_and_cleanup_order(self):
        metadata, order, lk = await self.exercise_call()
        self.assertEqual(metadata["status"], "ended")
        self.assertLess(order.index("recording_track_published"), order.index("recording_active"))
        self.assertLess(order.index("recording_active"), order.index("dial"))
        self.assertLess(order.index("hangup"), order.index("finish_recording"))
        self.assertLess(order.index("finish_recording"), order.index("delete_room"))
        lk.sip.create_sip_participant.assert_awaited_once()

    async def test_failed_recording_prevents_dial(self):
        metadata, order, lk = await self.exercise_call(failure="recording")
        self.assertEqual(metadata["status"], "failed")
        self.assertFalse(metadata["dial_attempted"])
        lk.sip.create_sip_participant.assert_not_awaited()
        self.assertIn("delete_room", order)

    async def test_ambiguous_dial_timeout_is_not_retried_and_still_hangs_up(self):
        metadata, order, lk = await self.exercise_call(failure="dial")
        self.assertEqual(metadata["status"], "failed")
        self.assertTrue(metadata["dial_attempted"])
        lk.sip.create_sip_participant.assert_awaited_once()
        self.assertIn("hangup", order)
        self.assertIn("finish_recording", order)

    async def test_duration_limit_ends_call(self):
        metadata, order, _ = await self.exercise_call(duration_limit=True)
        self.assertEqual(metadata["end_reason"], "duration_limit")
        self.assertIn("hangup", order)

    async def test_missing_egress_is_failure_even_if_call_ended(self):
        metadata, order, _ = await self.exercise_call(failure="finalization")
        self.assertEqual(metadata["status"], "failed")
        self.assertEqual(metadata["recording"]["status"], "finalization_failed")
        self.assertIn("delete_room", order)


if __name__ == "__main__":
    unittest.main()
