"""
Unified multi-channel configuration loader for Daily Briefing.
Loads channel profiles from profiles/<channel>.json and secrets strictly from env / .env.
"""

import os
import json
from typing import Dict, Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")
PROMPTS_DIR = os.path.join(BASE_DIR, "prompts")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
STORAGE_DIR = os.path.join(BASE_DIR, "storage")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
LOG_FILE = os.path.join(LOGS_DIR, "briefing.log")
CHANNELS = ("global", "ai")


def load_dotenv(env_path: str = os.path.join(BASE_DIR, ".env")):
    """Load key=value pairs from .env if present without overriding existing env vars."""
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


load_dotenv()


def get_channel_paths(channel: str) -> Dict[str, str]:
    c_storage = os.path.join(STORAGE_DIR, channel)
    c_output = os.path.join(OUTPUT_DIR, channel)
    return {
        "profile_file": os.path.join(PROFILES_DIR, f"{channel}.json"),
        "storage_dir": c_storage,
        "state_file": os.path.join(c_storage, "state.json"),
        "history_file": os.path.join(c_storage, "history.json"),
        "send_journal_file": os.path.join(c_storage, "send_journal.json"),
        "event_memory_file": os.path.join(c_storage, "event_memory.json"),
        "raw_snapshots_dir": os.path.join(c_storage, "raw_snapshots"),
        "drafts_dir": os.path.join(c_output, "drafts"),
        "sent_dir": os.path.join(c_output, "sent"),
        "latest_html_file": os.path.join(c_output, "latest_digest.html"),
    }


def load_profile(channel: str) -> Dict[str, Any]:
    path = get_channel_paths(channel)["profile_file"]
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_profile(channel: str, profile: Dict[str, Any]):
    path = get_channel_paths(channel)["profile_file"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_prompt_text(filename: str) -> str:
    path = os.path.join(PROMPTS_DIR, os.path.basename(filename))
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def save_prompt_text(filename: str, content: str):
    path = os.path.join(PROMPTS_DIR, os.path.basename(filename))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


def load_llm_config() -> Dict[str, Any]:
    base_url = (
        os.getenv("LLM_BASE_URL")
        or os.getenv("DEEPSEEK_BASE_URL")
        or "https://api.deepseek.com"
    ).rstrip("/")
    api_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("DEEPSEEK_API_KEY")
        or ""
    ).strip()
    model = (
        os.getenv("LLM_MODEL")
        or os.getenv("DEEPSEEK_MODEL")
        or "deepseek-flash"
    ).strip()
    fallback_model = os.getenv("LLM_FALLBACK_MODEL", "").strip()
    use_proxy = os.getenv("LLM_USE_PROXY", "").strip().lower()
    auto_proxy = use_proxy == "true" or (
        use_proxy != "false" and "googleapis.com" in base_url
    )
    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "fallback_model": fallback_model,
        "use_proxy": auto_proxy,
        "timeout": int(os.getenv("LLM_TIMEOUT") or os.getenv("DEEPSEEK_TIMEOUT", "60")),
        "max_retries": int(os.getenv("LLM_MAX_RETRIES") or os.getenv("DEEPSEEK_MAX_RETRIES", "2")),
    }


def load_smtp_config() -> Dict[str, Any]:
    return {
        "smtp_server": os.getenv("SMTP_SERVER", "smtp.qq.com"),
        "smtp_port": int(os.getenv("SMTP_PORT", "465")),
        "smtp_user": os.getenv("SMTP_USER", ""),
        "smtp_password": os.getenv("SMTP_PASSWORD", ""),
        "use_ssl": os.getenv("SMTP_USE_SSL", "true").lower() == "true",
        "use_tls": os.getenv("SMTP_USE_TLS", "false").lower() == "true",
        "recipient": os.getenv("RECIPIENT_EMAIL", ""),
    }


def get_proxy_url() -> str:
    return (
        os.getenv("HTTP_PROXY")
        or os.getenv("http_proxy")
        or os.getenv("HTTPS_PROXY")
        or ""
    ).strip()


def get_ui_auth_token() -> str:
    return os.getenv("UI_AUTH_TOKEN", "").strip()
