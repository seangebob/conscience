"""No cloud SDK may enter the dependency tree."""

import tomllib
from pathlib import Path

LOCKFILE = Path(__file__).resolve().parent.parent / "uv.lock"

BANNED = {
    "openai", "anthropic", "cohere", "mistralai", "groq", "together",
    "google-generativeai", "google-genai", "google-cloud-aiplatform",
    "langchain-openai", "langchain-anthropic", "boto3", "replicate",
    "sentry-sdk", "posthog", "segment-analytics-python",
    # A client for downloading from Hugging Face, which `tokenizers` and
    # `transformers` pull in. The embedding model is fetched once by
    # scripts/fetch_model.py, so nothing in the pipeline needs one (M5).
    "huggingface-hub", "hf-xet",
}


def test_no_cloud_sdks_in_lockfile():
    packages = {p["name"] for p in tomllib.loads(LOCKFILE.read_text())["package"]}
    assert not packages & BANNED, f"cloud/telemetry SDKs in lockfile: {packages & BANNED}"
