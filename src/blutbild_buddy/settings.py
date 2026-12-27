"""Settings of the server that admins change in the app."""

import ipaddress
import os
from dataclasses import asdict, dataclass, replace
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from blutbild_buddy.config import Folder
from blutbild_buddy.models import Setting

LLM = "language_model"


@dataclass(frozen=True)
class ModelSettings:
    program: str = "other"  # basalt, llama_cpp, ollama, lm_studio, vllm, other
    url: str = ""
    key: str = ""  # encrypted
    model: str = ""
    text_model: str = ""  # empty: the same model
    silence_minutes: int = 10
    read_twice: bool = False
    cloud_confirmed: bool = False
    # What the connection test found out about the server.
    answers: str = "schema"  # schema, json, text
    tested: bool = False

    @property
    def ready(self) -> bool:
        return bool(self.url and self.model) and (self.cloud_confirmed or not is_cloud(self.url))


def is_cloud(url: str) -> bool:
    """Whether health data would leave the home. In doubt: yes."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # A name without a dot can only be a computer in the same network.
        # Only fritz.box itself: everybody can buy other names that end with .box.
        return "." in host and host != "fritz.box" and not host.endswith(
            (".local", ".lan", ".home", ".home.arpa", ".internal", ".fritz.box"))
    return not (address.is_private or address.is_loopback or address.is_link_local)


def load_model(db: Session) -> ModelSettings:
    row = db.get(Setting, LLM)
    if row is None:
        # Starting values for the first launch.
        return ModelSettings(url=_base(os.environ.get("LLM_BASE_URL", "")),
                             model=os.environ.get("LLM_MODEL", ""))
    known = {name: value for name, value in row.value.items()
             if name in ModelSettings.__dataclass_fields__}
    return ModelSettings(**known)


def save_model(db: Session, settings: ModelSettings) -> None:
    row = db.get(Setting, LLM)
    if row is None:
        db.add(Setting(key=LLM, value=asdict(settings)))
    else:
        row.value = asdict(settings)


def _base(url: str) -> str:
    """Works with or without /v1 at the end, and with a pasted full address."""
    plain = url.strip().rstrip("/")
    for ending in ("/chat/completions", "/models"):
        plain = plain.removesuffix(ending)
    if plain and "://" not in plain:
        # Programs at home rarely know HTTPS. Over the internet nothing else is safe.
        plain = ("https://" if is_cloud("//" + plain) else "http://") + plain
    parts = urlsplit(plain)
    if plain and not parts.path.strip("/"):
        plain += "/v1"
    return plain


def with_url(settings: ModelSettings, url: str) -> ModelSettings:
    return replace(settings, url=_base(url))


def _cipher(folder: Folder):
    from cryptography.fernet import Fernet

    if not folder.key.exists():
        descriptor = os.open(folder.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(Fernet.generate_key())
    return Fernet(folder.key.read_bytes())


def encrypt(folder: Folder, text: str) -> str:
    return _cipher(folder).encrypt(text.encode()).decode() if text else ""


def decrypt(folder: Folder, text: str) -> str:
    """Empty if the key file is another one, for example after a restore elsewhere."""
    from cryptography.fernet import InvalidToken

    if not text:
        return os.environ.get("LLM_API_KEY", "")
    try:
        return _cipher(folder).decrypt(text.encode()).decode()
    except (InvalidToken, ValueError):
        return ""
