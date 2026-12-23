"""
poe/config.py — Centralized application configuration.

Loads settings from environment variables (and a .env file if present) and
exposes a single typed Settings dataclass used by the collector, blockchain
client, and agent layers.

Usage
-----
    from poe.config import Settings
    settings = Settings.from_env()
    print(settings.rpc_url)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Application-wide configuration, loaded once at startup."""

    # Blockchain
    rpc_url: str = ""
    contract_address: str = ""
    private_key: str = ""
    chain_id: int = 31337

    # Storage
    storage_dir: Path = field(default_factory=lambda: Path("~/.poe/sessions").expanduser())

    # Collector
    collector_name: str = "unknown"
    synthetic: bool = False

    @classmethod
    def from_env(cls, *, load_dotenv: bool = True) -> "Settings":
        """
        Build Settings from environment variables.

        If load_dotenv is true and python-dotenv is installed, a .env file in
        the repository root is loaded first (existing env vars take precedence).
        """
        if load_dotenv:
            _try_load_dotenv()

        return cls(
            rpc_url=os.environ.get("POE_RPC_URL", ""),
            contract_address=os.environ.get("POE_CONTRACT_ADDRESS", ""),
            private_key=os.environ.get("POE_PRIVATE_KEY", ""),
            chain_id=int(os.environ.get("POE_CHAIN_ID", "31337")),
            storage_dir=Path(os.environ.get("POE_STORAGE_DIR", "~/.poe/sessions")).expanduser(),
            collector_name=os.environ.get("POE_COLLECTOR_NAME", "unknown"),
            synthetic=os.environ.get("POE_SYNTHETIC", "false").lower() == "true",
        )

    def validate_blockchain(self) -> None:
        """Raise ValueError if blockchain-critical settings are missing."""
        missing = []
        if not self.rpc_url:
            missing.append("POE_RPC_URL")
        if not self.contract_address:
            missing.append("POE_CONTRACT_ADDRESS")
        if not self.private_key:
            missing.append("POE_PRIVATE_KEY")
        if missing:
            raise ValueError(
                f"Missing required environment variables: {', '.join(missing)}\n"
                "Copy .env.example to .env and fill in the values."
            )


def _try_load_dotenv() -> None:
    """Best-effort load of .env; silently skipped if python-dotenv is absent."""
    try:
        from dotenv import load_dotenv

        # Prefer a .env next to the package, fall back to repo root.
        for candidate in (Path(__file__).parent / ".env", Path(__file__).parent.parent / ".env"):
            if candidate.exists():
                load_dotenv(dotenv_path=candidate, override=False)
                break
    except ImportError:
        pass
