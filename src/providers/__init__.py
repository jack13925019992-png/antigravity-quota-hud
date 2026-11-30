"""多平台 AI 配额数据源插件层"""
from .antigravity import AntigravityProvider
from .base import BaseQuotaProvider
from .chatgpt import CHATGPT_PLANS, ChatGPTProvider, ChatGPTState
from .claude import (
    CLAUDE_MIN_POLL_SECONDS,
    ClaudeProvider,
    clear_claude_credentials,
    detect_local_claude_oauth,
    load_claude_credentials,
    parse_claude_usage_payload,
    save_claude_credentials,
)
from .registry import ProviderRegistry

__all__ = [
    "AntigravityProvider",
    "BaseQuotaProvider",
    "CHATGPT_PLANS",
    "CLAUDE_MIN_POLL_SECONDS",
    "ChatGPTProvider",
    "ChatGPTState",
    "ClaudeProvider",
    "ProviderRegistry",
    "clear_claude_credentials",
    "detect_local_claude_oauth",
    "load_claude_credentials",
    "parse_claude_usage_payload",
    "save_claude_credentials",
]
