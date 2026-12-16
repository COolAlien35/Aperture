"""
Gateway configuration — loads environment variables for all services.

Used by: everyone (Person A, B, C)
"""

import os
from dotenv import load_dotenv

load_dotenv()

# --- LLM Provider Keys ---
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")

# --- Infrastructure ---
REDIS_URL: str = os.getenv("REDIS_URL", "redis://redis:6379")
KAFKA_BROKER: str = os.getenv("KAFKA_BROKER", "kafka:9092")
DYNAMODB_ENDPOINT: str = os.getenv("DYNAMODB_ENDPOINT", "http://dynamodb-local:8000")

# --- Gateway Defaults ---
MAX_OUTPUT_TOKENS = 4096
DEFAULT_MAX_TOKENS = int(os.getenv("DEFAULT_MAX_TOKENS", str(MAX_OUTPUT_TOKENS)))
if not 1 <= DEFAULT_MAX_TOKENS <= MAX_OUTPUT_TOKENS:
    raise ValueError("DEFAULT_MAX_TOKENS must be between 1 and 4096")
GATEWAY_PORT: int = int(os.getenv("GATEWAY_PORT", "8000"))
