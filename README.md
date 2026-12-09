# Patient Simulator

A small Python CLI that calls the assessment receptionist and plays a patient through a separate STT → LLM → TTS pipeline. Two JSON scenarios are included: cooperative scheduling and a rescheduling request with a Thursday-to-Wednesday correction.

**Current status (2026-12-09):** 35 offline tests pass. Live preflight confirmed the configured LiveKit trunk and private storage access; a standalone pipeline check received a GPT-6 Luna text completion through the LiveKit plugin and generated 2.51775 seconds of Cartesia Sonic-3 audio with the configured voice. Native SIP calls remain unanswered; the latest fully inline attempt returned `404 Domain unavailable (not_found)`. Egress has uploaded and downloaded near-silent audio, but no successful conversation has been completed. The first milestone remains one complete, coherent recorded conversation, and this is not a completed assessment submission.

**Default transport:** `SIGNALWIRE_CALL_MODE=rest_bridge` is implemented but has not been tested live. It connects a SignalWire SIP leg into LiveKit and bridges it to an outbound call to the assessment line, avoiding dependence on LiveKit Cloud preserving SignalWire's required outbound From host. The remaining setup item is a SignalWire Calling-only API token. SignalWire remains the telephone carrier; patient behavior and the separate STT/LLM/TTS pipeline remain in Python and LiveKit.

## Setup

Use Python **3.12** (the version used for verification). The macOS system Python 3.9 is too old for this project.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env` with your own credentials and settings. The example contains blank credential fields. Public Silero and LiveKit local turn-detector assets are included in the installed packages; this implementation does not need a separate model download command.

On the machine where this project was created, a Python 3.12 environment with the dependencies is already available at `../../work/venv/bin/python` relative to this directory. You can use that interpreter in place of `python` without creating another environment.

## Environment variables

| Variables | Purpose |
| --- | --- |
| `LIVEKIT_URL` | Your project's `wss://` URL |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | Room, SIP, and Egress API access |
| `DEEPGRAM_API_KEY` | Streaming Deepgram STT |
| `OPENAI_API_KEY` | GPT-6 Luna access |
| `CARTESIA_API_KEY` | Cartesia streaming TTS |
| `SIP_PROVIDER` | Defaults to `signalwire`; `generic` retains ordinary phone-number From behavior |
| `SIGNALWIRE_CALL_MODE` | Default `rest_bridge`; retained `sip` mode is intended only for compatible native SIP deployments |
| `SIGNALWIRE_SPACE_URL` | REST bridge: your Space's HTTPS origin, such as `https://your-space.signalwire.com` |
| `SIGNALWIRE_PROJECT_ID` | REST bridge: the SignalWire project ID |
| `SIGNALWIRE_API_TOKEN` | REST bridge: a project API token with Calling-only scope; keep it in local `.env` |
| `LIVEKIT_SIP_HOST` | REST bridge: your LiveKit project's inbound SIP hostname, without `sip:`, ports, or paths |
| `SIGNALWIRE_SIP_DOMAIN` | Native SIP mode only: SIP Credential hostname ending in `.sip.signalwire.com` |
| `SIGNALWIRE_SIP_USERNAME` | Native SIP mode only: the SIP Credential and stored outbound-trunk username |
| `SIGNALWIRE_SIP_PASSWORD` | Native SIP mode only: SIP Credential password; keep it private and out of Git |
| `SIP_OUTBOUND_TRUNK_ID` | Native SIP/generic carrier mode: existing LiveKit outbound SIP trunk |
| `SIP_CALLER_NUMBER` | One purchased or verified E.164 originating number; REST bridge passes it as the PSTN caller ID |
| `ASSESSMENT_PHONE_NUMBER` | Defaults to `+18054398008`; any other value is rejected |
| `RECORDING_S3_BUCKET`, `RECORDING_S3_REGION` | Private recording storage |
| `RECORDING_S3_ACCESS_KEY`, `RECORDING_S3_SECRET_KEY` | Storage credentials for Egress upload and local download |
| `RECORDING_S3_ENDPOINT` | Optional HTTPS endpoint for S3-compatible storage; blank for AWS S3 |
| `RECORDING_S3_FORCE_PATH_STYLE` | Optional `true` for compatible storage that requires path addressing |
| `CARTESIA_VOICE_ID` | English voice; defaults to the voice in LiveKit's Cartesia example |
| `MAX_CALL_SECONDS` | SIP-enforced duration cap and local timer; default 240, range 30–600 |
| `RING_TIMEOUT_SECONDS` | Ring timeout; default 45, range 5–80 |

Existing shell variables take precedence over `.env`. No alternative LLM is selected automatically.

## SIP and recording configuration

1. Follow [SignalWire setup and budget](SIGNALWIRE.md) to select one voice-capable originating number and create a Calling-only project API token for REST bridge mode. SignalWire supplies SIP/PSTN transport; the Python/LiveKit pipeline owns all patient behavior.
2. Set `SIGNALWIRE_CALL_MODE=rest_bridge`, the Space URL, project ID, API token, and `LIVEKIT_SIP_HOST`. The bridge creates a temporary authenticated LiveKit inbound trunk and direct dispatch rule for the current room. SignalWire's REST API then connects its SIP leg to LiveKit and executes an inline TwiML `Dial Number` to the fixed assessment destination with `SIP_CALLER_NUMBER` as caller ID. The telephone call to the assessment line is outbound. Cleanup removes the temporary SIP resources; verify this in the trace after a live run. No public inbound trunk or separately deployed agent worker is needed.
3. Enable Egress in the LiveKit project. Create a private S3 or S3-compatible bucket and credentials allowing recording upload and download under the `patient-simulator/` prefix. Egress runs on the LiveKit server, so a filesystem path on your laptop is not a cloud recording destination. A self-hosted installation additionally needs a working Egress service and SIP service.
4. Configure the storage variables in `.env`. The same storage credentials are used by Egress to upload and by boto3 to download. Keep storage private; a public bucket or publicly shared recording URL is unnecessary.

For Cloudflare R2, use the bucket's S3 endpoint, region `auto`, and `RECORDING_S3_FORCE_PATH_STYLE=true`. Use the S3 **Access Key ID** and **Secret Access Key**, rather than the separate Cloudflare API token value. The tested bucket uses Standard storage with public access disabled, and the token is limited to object read/write access for that bucket.

The retained native `sip` path verifies a stored outbound trunk, then builds an inline SIP request with the SignalWire domain, username, and password. It is not the recommended path on the currently tested LiveKit Cloud account: captured INVITEs used the LiveKit From host despite the configured SignalWire host, and SignalWire returned 404. A [LiveKit community response](https://community.livekit.io/t/from-host-on-outbound-sip-trunk-is-stored-but-has-no-effect-livekit-cloud/2518) says setting a custom From host requires Enterprise. A compatible native SIP deployment must be verified explicitly before relying on that path. See [SignalWire setup](SIGNALWIRE.md) for the retained configuration.

References: [SignalWire SIP identity requirements](https://signalwire.com/docs/platform/voice/sip), [LiveKit outbound trunks](https://docs.livekit.io/telephony/making-calls/outbound-trunk/), and [Egress overview](https://docs.livekit.io/transport/media/ingress-egress/egress/). For a different existing carrier, set `SIP_PROVIDER=generic` and configure its supported outbound trunk.

Keep the SignalWire API token, native SIP Credential password, temporary LiveKit inbound SIP password, storage keys, and all other credentials out of Git. `.env.example` contains blank credential fields; the private GitHub upload uses a source allowlist and excludes `.env`, local credentials, and unreviewed output.

## Run

The default command is an **offline preview**, even when credentials are present:

```bash
python main.py --scenario basic_scheduling
python main.py --list-scenarios
python main.py --check
python -m unittest -v test_offline
```

`--check` validates local settings and scenarios. It does not authenticate credentials or contact any service. It exits with a configuration error while required fields are missing.

After setup, when you intend to authorize one real telephone call and its provider charges:

```bash
python main.py --scenario basic_scheduling --call
```

For the second scenario:

```bash
python main.py --scenario rescheduling --call
```

Only `--call` connects to providers or dials. Each invocation attempts one call. There are no automatic call retries, because an API timeout can leave the dial outcome uncertain. Ctrl-C attempts hangup and artifact cleanup; the SIP duration cap also limits a call if the local process exits unexpectedly. The only permitted destination is **+1-805-439-8008**. Never call the number displayed by the product's account-confirmation screen.

## Outputs and review

```text
outputs/call_<date>_<time>_<unique-id>/
  recording.ogg
  transcript.txt
  transcript.json
  metadata.json
  metrics.jsonl
  events.jsonl
  execution.log
  carrier_calls.json   # REST bridge mode, when carrier responses are available
```

Egress records all participants in the isolated room as one mixed audio-only OGG. Before requesting Egress, the CLI publishes an empty audio track through the standard LiveKit SDK. This lets the recorder become active before the SIP participant exists; it does not generate patient speech. The CLI waits for Egress to become active before dialing and checks its status during the call. After hangup, it stops Egress, waits for completion, and downloads the object. If a step fails, metadata preserves the Egress ID and private storage location. The files `recording.ogg` and `metrics.jsonl` only exist if those stages produced data. A downloaded OGG may contain only silence when dialing fails, so file presence alone does not establish a successful conversation.

Transcripts label the remote SIP side as `receptionist` and the simulator as `patient`. They use SDK speech timestamps when available and message creation times otherwise, relative to Egress start. They are not sample-aligned subtitles. The final history is saved again at shutdown to include late transcripts and updated metrics; interrupted assistant turns are flagged. The receptionist transcript is STT output, and the patient transcript is the SDK's spoken-text history, so listen to the recording when verifying exact wording.

`transcript.json` keeps LiveKit's per-turn `e2e_latency`, `llm_node_ttft`, `tts_node_ttfb`, and `transcription_delay` when available. `metrics.jsonl` stores component-native STT, LLM, and TTS metrics. STT duration is not a universal transcription-latency measurement. LiveKit's response-start latency does not measure sound arriving at the remote telephone. The 0.7–1.5 second response target is an aim, not a measured result.

`events.jsonl` records actual startup, recorder readiness, dialing, state changes, final STT text, conversation items, errors, and cleanup events. Its elapsed times start at the CLI run, while transcript times start at Egress when available. `execution.log` retains the application log with configured credential strings redacted. These files help locate the failing stage; they are not a packet capture or a complete provider-side SIP trace. `metadata.json` records whether dialing was attempted, so a pre-dial failure can be distinguished from an uncertain dial outcome.

In REST bridge mode, `carrier_calls.json` retains selected response fields for the SignalWire SIP leg and its PSTN child leg: identifiers, status, destination, timestamps, duration, and provider price when supplied. Missing price or duration fields are not zero-cost or zero-duration measurements. These carrier records do not include STT, LLM, TTS, LiveKit, or storage billing.

In REST bridge mode, Python first starts the LiveKit room and recording, then prepares a temporary authenticated SIP route into that room. Python asks SignalWire's REST API to connect the SIP leg to LiveKit; inline TwiML bridges that leg to an outbound call to the assessment receptionist. Once connected, incoming receptionist audio follows LiveKit → Deepgram STT → OpenAI text generation → Cartesia TTS → LiveKit → SignalWire → the telephone. SignalWire executes transport instructions rather than hosted agent behavior. Separately, Egress uploads the room recording to private storage and boto3 downloads the completed object. Inspect the event trace, native metrics, and spoken-text transcript together; none substitutes for listening to the audio.

For the first live run, listen to the whole OGG and verify both voices, the opening greeting, coherent turns, interruptions, final booking or next step, and the goodbye. Inspect the transcript and metrics next. `metadata.json` deliberately leaves `both_speakers_listened_to` false until a person verifies the audio. `status: ended` means the call lifecycle ended; it does not certify that the patient achieved the goal. `simulator_outcome` is the simulator's own report and needs review.

If an OGG upload finishes but the local download fails, retrieve the object using the `recording.storage_uri` and `recording.object_key` in metadata through your private storage console. Keep partial or failed calls separate from submission-quality calls.

## Models and compatibility

Checked against official documentation and installed SDK source, with live integration checks on **2026-12-09**, using LiveKit Agents/plugins **1.8.13**, `livekit-api` **1.2.3**, and OpenAI Python **3.62.2**:

- **Deepgram `nova-3`**, English: LiveKit's streaming STT plugin. [Documentation](https://docs.livekit.io/agents/models/stt/deepgram/)
- **OpenAI `gpt-6-luna`**, `reasoning_effort="none"`, low verbosity, 180 completion-token limit: the direct LiveKit OpenAI Chat Completions plugin. A mock-client test verifies the outgoing model ID, reasoning setting, streaming flag, and finish-call tool schema. A live standalone check through that plugin received a text completion. Function-tool execution and patient responses within a phone conversation remain unverified. Chat Completions provides the required text-plus-function workflow in this mode. [OpenAI model reference](https://developers.openai.com/api/docs/models/gpt-6-luna), [LiveKit plugin](https://docs.livekit.io/agents/models/llm/openai/)
- **Cartesia `sonic-3`**, configurable English voice, speed `1.0`: LiveKit's streaming plugin with its supported parameters. A standalone check generated 2.51775 seconds of audio with the configured voice; telephone delivery remains unverified. [Documentation](https://docs.livekit.io/agents/models/tts/cartesia/)
- **Silero VAD and LiveKit `TurnDetector(version="v1-mini")`**: local inference, with 0.3–2.5 seconds of endpointing delay. This avoids a separate cloud turn-detector request while retaining LiveKit's turn and interruption handling. Preemptive generation is disabled initially to avoid wasted speculative generations. [Turn-detector documentation](https://docs.livekit.io/agents/logic/turns/turn-detector/)
- **Recording** uses the SDK's current `StartEgress` API with `TemplateSource(audio_only=True)` and OGG output. An empty SDK audio track permits recorder startup before dialing. No custom recorder is included. [Egress API](https://docs.livekit.io/reference/other/egress/api/)

## Verification and remaining work

**35 offline tests passed.** They cover scenarios, destination and caller restrictions, native SIP request construction and trunk validation, REST bridge configuration and transport behavior, timeout bounds, request schemas, default preview behavior, transcript labels/timestamps, real SDK LLM request construction with a mock client, local VAD/turn-detector loading, recording-before-dial ordering, duration termination, and cleanup after failures. Syntax checks, dependency imports, and `pip check` also passed in the development environment. The lifecycle and bridge tests mock external services; they are not end-to-end call tests.

Live evidence so far:

- The stored LiveKit trunk matches the configured caller number, SignalWire host, and SIP username. The selected OpenAI model can be retrieved, and private R2 `HeadBucket` access returns HTTP 200.
- A separate live pipeline preflight received a GPT-6 Luna text completion through the LiveKit plugin and produced 2.51775 seconds of Cartesia Sonic-3 audio with the configured voice. This proves those standalone requests, not a working telephone conversation.
- The first startup attempt stopped before dialing because Egress awaited its start signal. Publishing the empty SDK audio track resolved that startup issue.
- The next run made exactly one native SIP participant/dial request to the assessment line. It was rejected before answer with `404 Domain unavailable (not_found)`. The captured INVITE's From host was the LiveKit SIP domain despite the configured SignalWire host, identifying the incompatibility being addressed by REST bridge mode. There is no automatic redial.
- Egress became active, finalized, uploaded, and downloaded an OGG. The measured file duration is 7.306979 seconds and its audio is near silence. The transcript is empty; a Deepgram stream was acquired, but no conversational STT result, LLM completion, or TTS generation occurred.
- Further native SIP diagnostics remained unanswered. The latest fully inline run, `call_20261209_152916_28004e31`, also returned `404 Domain unavailable (not_found)` before answer.
- An unauthenticated SIP `REGISTER` diagnostic without `Contact` received a 401 challenge with the expected domain realm. This establishes that the SIP domain responds; it does not establish successful authentication, INVITE routing, or PSTN delivery.
- REST bridge mode is implemented as the new default, but its API token is still missing locally and it has not been tested live. Temporary inbound authentication, the REST-created SIP leg, outbound PSTN bridge, and cleanup still need a functional live call; the earlier silent OGG is evidence for Egress only.

Still unverified: successful SignalWire/LiveKit telephone delivery, the caller ID actually presented to the destination, conversational STT/LLM/TTS behavior and function-tool use, actual phone-response latency, interruption quality, and both voices in a coherent recorded conversation. The current failed/silent recordings do not count toward the ten-call submission. The sample rescheduling appointment is fictional and may not exist in the test system; that scenario asks for a next step rather than inventing a record.

Add scenarios by appending JSON objects to `scenarios.json`; `--list-scenarios` and validation pick them up automatically. There is no bug evaluator, batch caller, database, or UI in this milestone.

## Challenge submission requirements still outstanding

The [source challenge](https://docs.google.com/document/d/14HEvQebqiLV3mt0D-frWIJzI8S6kmDhmDLMmd3rFpPM/edit) was read in full. Its final submission requires **at least 10 full conversations**, typically 1–3 minutes each, with both sides in OGG/MP3 recordings and transcripts, a grounded bug report with call/timestamp evidence, and working code in a **private** GitHub repository. The two starter scenarios are the foundation for that later work, not the complete assessment.

Before testing, create the requested product test account at `pgai.us/athena` for context. Use only the assessment number above. Keep one originating E.164 number throughout and include it in the submission.

Include this README and the two-paragraph [architecture document](ARCHITECTURE.md). A [private repository](https://github.com/mxdmichael1-code/patient-simulator-voice-agent) has been created. Add reviewed call evidence explicitly; generated outputs are ignored by default to avoid accidental publication. Never commit `.env` or storage credentials. Keep the repository private after submission. The required invitation to `eng-challenge@prettygoodai.com` and final submission through the challenge's linked form remain outstanding; no collaborators have been invited by this implementation task.

Record two Loom videos in your own voice with your webcam on: a walkthrough of at most three minutes, and a separate recording of you prompting AI to debug and fix the code. Share them only by link; do not post the solution or videos publicly. Do not use the company's name or abbreviation in the repository name, description, README title, or Loom. Include API/phone receipts if requesting reimbursement. The stated reimbursement cap is $20. The challenge asks candidates not to contact the team outside its submission process.

## Files

```text
patient-simulator/
  main.py             # Preview/check/list and explicit one-call entry point
  agent.py            # Patient prompt, LiveKit pipeline, SIP lifecycle
  signalwire_bridge.py # REST-controlled SIP/PSTN transport and temporary routing
  recording.py        # Egress, private download, transcripts and metrics
  config.py           # Environment and scenario validation
  scenarios.json      # Two starter scenarios
  requirements.txt
  .env.example
  .gitignore
  README.md
  ARCHITECTURE.md
  SIGNALWIRE.md       # Carrier setup, fixed caller ID, and estimated testing budget
  test_offline.py
  outputs/
```
