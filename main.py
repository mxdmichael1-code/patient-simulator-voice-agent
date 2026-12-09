"""Preview by default. Only --call can connect to providers or dial."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging

from dotenv import load_dotenv

from config import Config, LLM_MODEL, ROOT, load_scenarios


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="basic_scheduling")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--call", action="store_true", help="Make one real call and use paid services")
    action.add_argument("--check", action="store_true", help="Validate local configuration; no network")
    action.add_argument("--list-scenarios", action="store_true", help="List available scenarios; no network")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env", override=False)
    try:
        scenarios = load_scenarios()
        if args.list_scenarios:
            for name, scenario in scenarios.items():
                print(f"{name}: {scenario['reason_for_calling']}")
            return 0
        if args.scenario not in scenarios:
            raise ValueError("Unknown scenario. Choose: " + ", ".join(scenarios))
        config = Config.from_env()
        if args.check:
            config.require_ready()
            print("Local configuration and scenarios are valid. Credentials and services have not been tested.")
            return 0
        if not args.call:
            print(json.dumps({
                "mode": "offline_preview", "scenario": args.scenario,
                "destination": config.target_number,
                "sip_provider": config.sip_provider,
                "caller_number_configured": bool(config.caller_number),
                "signalwire_identity_configured": bool(config.signalwire_sip_domain and config.signalwire_sip_username),
                "models": {"stt": "nova-3", "llm": LLM_MODEL, "reasoning_effort": "none", "tts": "sonic-3"},
                "missing_environment_variables": config.missing(),
                "next_step": "Configure .env, then use --call only when ready to authorize one real paid call.",
            }, indent=2))
            return 0
        config.require_ready()
        from agent import run_call

        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        result = asyncio.run(run_call(config, scenarios[args.scenario]))
        print(f"Call {result.metadata['status']}. Artifacts: {result.path}")
        return 0 if result.metadata["status"] == "ended" else 1
    except (ValueError, OSError, json.JSONDecodeError) as error:
        parser.exit(2, f"Configuration error: {error}\n")
    except KeyboardInterrupt:
        print("Interrupted. Cleanup was attempted; see the latest call metadata.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
