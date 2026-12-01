import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


class MissingAPIKey(ValueError):
    pass


def live_model():
    from deepagents.profiles import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile
    from langchain_openai import ChatOpenAI

    config = dotenv_values(ROOT / ".env", interpolate=False)
    key = os.getenv("OPENAI_KEY") or config.get("OPENAI_KEY")
    if not key or not key.strip():
        raise MissingAPIKey("Set OPENAI_KEY in the project's .env file to run the live designer.")
    name = os.getenv("OPENAI_CHAT_MODEL") or config.get("OPENAI_CHAT_MODEL") or "gpt-4.1-mini"
    # Step 2 delegates only to local tools. Deep Agents otherwise adds a default subagent.
    register_harness_profile(f"openai:{name}", HarnessProfile(
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
    ))
    return ChatOpenAI(model=name, api_key=key, base_url="https://api.openai.com/v1", timeout=60, max_retries=1)
