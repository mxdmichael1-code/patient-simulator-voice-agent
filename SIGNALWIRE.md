# SignalWire setup and testing budget

Updated 2026-12-09. One authorized SIP dial attempt to the assessment line was rejected before answer with `404 Domain unavailable (not_found)`. Recording startup and private-storage download work, but the saved audio is near silence and no successful conversation has occurred. SignalWire supplies SIP/PSTN transport; LiveKit, Deepgram, GPT-6 Luna, and Cartesia provide the agent pipeline.

## Account and budget

SignalWire's free Trial Mode blocks outbound calls from SIP endpoints. Funding at least $5 removes that restriction. [Trial Mode](https://signalwire.com/docs/platform/trial-mode)

**$5 is not a fixed spending cap.** Adding a payment method enables Auto Top-Up, required for active resources. The documented minimum threshold is $5 and minimum recharge is $10. Falling below $5 can therefore trigger another charge soon after funding $5. Review Billing → Low Balance Settings before funding; this program does not control provider billing. [Auto Top-Up](https://signalwire.com/docs/platform/auto-top-up)

## SignalWire configuration

1. Create your SignalWire account and Space. Review the billing behavior above before entering payment details.
2. Establish one caller number. Purchase a voice-capable US local number, or verify an eligible existing number you own under Phone Numbers → Verified. Verification does not port that number, and eligibility is region-restricted: a number rejected as being outside an allowed region cannot be fixed by changing its formatting. Use a purchased US number for this setup when verification is unavailable. Keep the same originating number for the entire assessment. [Caller ID setup](https://signalwire.com/docs/platform/voice/how-to-set-caller-id-or-cnam)
3. Under Resources, create a **SIP Credential**. Choose a username and password yourself. Set its outbound call handler to `passthrough` so it can dial PSTN numbers. Copy its displayed SIP domain and username. Use the actual credential domain ending in `.sip.signalwire.com`, not the web dashboard URL. [SIP Credentials](https://signalwire.com/docs/platform/voice/sip/sip-credentials)
4. Set the credential's **Send As** to the exact caller number from step 2. Avoid the random-number default. The separate Caller ID text field does not replace Send As for calls to telephone numbers.
5. Match transport and media settings on both ends. One starting configuration is TCP signaling, optional SRTP, and PCMU enabled. The domain, username, and password must match the LiveKit trunk. [SIP settings and From-header requirements](https://signalwire.com/docs/platform/voice/sip)

## LiveKit outbound trunk

In LiveKit Cloud, open Telephony → SIP trunks → Create new trunk → Outbound → JSON editor. Use the structure below, replacing each descriptive placeholder with your real configuration. The password here is your SignalWire **SIP Credential password**, separate from an account API token.

```json
{
  "name": "patient-simulator-signalwire",
  "address": "<your SIP Credential domain>",
  "from_host": "<your SIP Credential domain>",
  "destination_country": "US",
  "numbers": ["<your purchased or verified E.164 caller number>"],
  "auth_username": "<your SIP Credential username>",
  "auth_password": "<your SIP Credential password>",
  "transport": "SIP_TRANSPORT_TCP",
  "media": {"encryption": "SIP_MEDIA_ENCRYPT_ALLOW"}
}
```

This is a documentation template, not deployable credentials. Enter the password in LiveKit's editor; do not save a filled copy in the repository. Copy the resulting LiveKit trunk ID. The CLI's preflight checks that its number list contains exactly the configured caller, its address/from_host match the SignalWire domain, and its authentication username matches the SIP Credential. [LiveKit trunk configuration](https://docs.livekit.io/telephony/making-calls/outbound-trunk/)

LiveKit's installed protocol supports `sip_from_header` with `SIPNamedDest`/`SIPUri`. The code supplies the credential username/domain there while retaining `sip_number` as the expected telephone caller number. It does not inject duplicate raw From headers. [LiveKit protocol definition](https://github.com/livekit/protocol/blob/main/protobufs/livekit_sip.proto)

## Local configuration

The following fields already exist in `.env`; fill in your real values after provider setup:

```dotenv
SIP_PROVIDER=signalwire
SIGNALWIRE_SIP_DOMAIN=
SIGNALWIRE_SIP_USERNAME=
SIP_OUTBOUND_TRUNK_ID=
SIP_CALLER_NUMBER=
```

Set `SIP_CALLER_NUMBER` to the same fixed SignalWire Send As number. You do not need a SignalWire account API key in this program, because LiveKit owns the SIP authentication. Existing STT, LLM, TTS, LiveKit, and recording-storage credentials are still required.

```bash
../../work/venv/bin/python main.py --check
../../work/venv/bin/python main.py --scenario basic_scheduling
```

Those commands do not call any service. When everything is configured and one paid call is authorized, use `--call`. The destination remains fixed to `+18054398008`.

## Rough runtime estimate

These are calculations, not measured usage. They assume an ordinary US local destination, a fresh free LiveKit Build allowance, no previous Cartesia use, short patient replies, and no premium provider features. Taxes, billing increments, retries, storage, and time spent ringing/setting up can change the result. Check actual balances after a test. These US rates do not quote calls to German mobile numbers; assessment calls remain restricted to `+18054398008`.

| Resource | Published allowance or rate | Planning consequence |
| --- | --- | --- |
| SignalWire voice | US outbound PSTN $0.008/min plus SIP $0.003/min; local number $0.50/month | Budget roughly $0.011 per connected minute for two transport legs. Ten 2–3-minute calls use about $0.22–$0.33, plus number rental if used. |
| LiveKit Build | 60 transcode/recording minutes per month, shared with ingress | Room recording includes setup/ringing time. This can run out before the SignalWire balance. |
| Cartesia Free | 20,000 credits/month; Sonic about 750–800 credits per generated audio minute | About 25–27 minutes of patient speech, roughly 50–65 minutes of conversation if the patient speaks 40–50% of the time. Interrupted or unused generated audio also consumes credits. |
| Deepgram Nova-3 English streaming | Published promotional $0.0048/min; regular $0.0077/min | About $0.10–$0.23 for 20–30 minutes, before any available free credits. |
| GPT-6 Luna, standard short context | $0.10/M input tokens and $0.50/M output tokens | Assuming 20,000 input and 1,000 output tokens per call, about $0.0025 per call, or $0.025 for ten. History is sent on successive turns. |

Sources: [SignalWire prices](https://signalwire.com/pricing), [per-leg billing](https://signalwire.com/docs/platform/voice/call-legs), [LiveKit prices](https://livekit.com/pricing), [Cartesia credits](https://www.cartesia.ai/pricing), [Deepgram prices](https://deepgram.com/pricing), [Luna prices](https://developers.openai.com/api/docs/models/gpt-6-luna).

**Practical first testing allowance: plan around 40–50 minutes of conversation, approximately 15–20 calls of 2–3 minutes, then review remaining quotas.** Cartesia and LiveKit can be the limiting free allowances. Ten full assessment calls should fit these assumptions, with room for a few retries; this is not guaranteed from API-key presence alone.

For SignalWire alone, $5 divided by $0.011 is about 455 connected minutes (7.6 hours), or about 409 minutes (6.8 hours) after one $0.50 number rental. This is a consumption calculation only: Auto Top-Up can charge the card long before that balance is exhausted. Separate OpenAI, Cartesia, Deepgram, LiveKit, and storage costs do not come out of the SignalWire balance.

## Live verification and current blocker

The 28 offline tests pass. Live read-only checks verified the stored LiveKit trunk's caller number, SignalWire address/from_host, and SIP username; OpenAI model lookup and R2 `HeadBucket` also succeeded. These checks do not prove SIP password authentication or PSTN delivery.

The first integration startup stopped before dialing because the recorder had not received its start signal. Publishing an empty audio track with the standard LiveKit SDK before Egress fixed that startup dependency. In the next run Egress became active before the single SIP dial attempt, finalized, uploaded, and downloaded an OGG successfully. The dial request returned `404 Domain unavailable (not_found)` before answer. The OGG is 7.306979 seconds of near silence, with an empty transcript and no LLM completion or TTS generation; it is not a completed assessment call.

An unauthenticated `REGISTER` diagnostic without `Contact` returned a 401 challenge for the expected SignalWire realm. This confirms a reachable SIP domain, not successful INVITE authentication or routing. The cause of the 404 remains unconfirmed. Keep `events.jsonl`, `execution.log`, and `metadata.json` when investigating; application logs do not substitute for provider-side SIP signaling records. No automatic redial is performed.

Still to verify after the signaling issue is resolved: the caller number actually presented to the assessment line, conversational STT/LLM/TTS behavior, both voices in the downloaded recording, and actual latency. A configured Send As value or a silent recording alone does not prove delivery or conversation quality.
