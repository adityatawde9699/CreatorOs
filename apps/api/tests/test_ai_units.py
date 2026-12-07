from decimal import Decimal

import pytest
from pydantic import BaseModel, Field, ValidationError

from creatoros.ai.crypto import decrypt_secret, encrypt_secret
from creatoros.ai.errors import ProviderBillingError, ProviderUnavailableError, from_status
from creatoros.ai.net import UnsafeURLError, validate_base_url
from creatoros.ai.pricing import Price, estimate_max_cost, usage_cost
from creatoros.ai.schema import strict_json_schema
from creatoros.ai.types import TokenUsage
from creatoros.prompts import load_prompt

pytestmark = pytest.mark.no_db

D = Decimal


def test_usage_cost_with_cache_and_long_context() -> None:
    price = Price(D(1), D(5), D("0.1"), D("1.25"), 100, D(2), D(10))
    small = TokenUsage(
        model="m", input_tokens=50, output_tokens=10, cached_input_tokens=20, cache_write_tokens=10
    )
    assert usage_cost(small, price) == (50 * D(1) + 10 * D(5) + 20 * D("0.1") + 10 * D("1.25")) / D(
        1_000_000
    )
    large = TokenUsage(model="m", input_tokens=200, output_tokens=10)
    assert usage_cost(large, price) == (200 * D(2) + 10 * D(10)) / D(1_000_000)


def test_unknown_cache_rate_gives_unknown_cost() -> None:
    price = Price(D(1), D(5), None, None)
    assert usage_cost(TokenUsage(model="m", input_tokens=1, cached_input_tokens=1), price) is None
    assert usage_cost(TokenUsage(model="m", input_tokens=1), price) == D(1) / D(1_000_000)


def test_max_cost_estimate_is_an_upper_bound_for_output() -> None:
    price = Price(D(4), D(20), None, None)
    assert estimate_max_cost(300, 1000, price) == (101 * D(4) + 1000 * D(20)) / D(1_000_000)


class Inner(BaseModel):
    note: str | None = None


class Outer(BaseModel):
    title: str
    items: list[Inner]


def test_strict_schema_requires_everything_and_forbids_extras() -> None:
    schema = strict_json_schema(Outer)
    assert schema["required"] == ["title", "items"] and schema["additionalProperties"] is False
    inner = schema["$defs"]["Inner"]
    assert inner["required"] == ["note"] and inner["additionalProperties"] is False
    assert "title" not in inner and "default" not in str(inner)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "https://user:pw@example.com",
        "http://example.com/v1",
        "https://127.0.0.1/v1",
        "https://169.254.169.254/latest",
        "https://10.0.0.5/v1",
        "https://[::1]/v1",
        "https://localhost:11434/v1",
    ],
)
def test_ssrf_guard_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(UnsafeURLError):
        validate_base_url(url, allow_private=False)


def test_ssrf_guard_allows_private_only_when_enabled() -> None:
    assert validate_base_url("http://localhost:11434/v1", allow_private=True)
    with pytest.raises(UnsafeURLError):
        validate_base_url("ftp://localhost", allow_private=True)


def test_secret_round_trip_and_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryptography.fernet import Fernet

    from creatoros.config import get_settings

    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv("CREATOROS_DATA_ENCRYPTION_KEYS", old)
    get_settings.cache_clear()
    token = encrypt_secret("sk-123")
    assert b"sk-123" not in token
    monkeypatch.setenv("CREATOROS_DATA_ENCRYPTION_KEYS", f"{new},{old}")
    get_settings.cache_clear()
    assert decrypt_secret(token) == "sk-123"  # old key still decrypts after rotation
    monkeypatch.setenv("CREATOROS_DATA_ENCRYPTION_KEYS", new)
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="cannot be decrypted"):
        decrypt_secret(token)
    monkeypatch.undo()
    get_settings.cache_clear()


def test_status_classification() -> None:
    assert isinstance(from_status("X", 402, None), ProviderBillingError)
    assert isinstance(from_status("X", 529, "overloaded_error"), ProviderUnavailableError)


def test_prompt_loader() -> None:
    prompt = load_prompt("provider_check", "v1")
    assert prompt.ref.startswith("provider_check@v1:") and len(prompt.sha256) == 64
    assert '"abc"' in prompt.render(word="abc")
    with pytest.raises(ValueError):
        load_prompt("../secrets", "v1")


class Constrained(BaseModel):
    score: int = Field(ge=0, le=10, description="Quality")
    tags: list[str] = Field(min_length=2, max_length=5)
    slug: str = Field(pattern=r"^[a-z]+$")


def test_constraints_move_to_descriptions_and_are_enforced_locally() -> None:
    schema = strict_json_schema(Constrained)
    score = schema["properties"]["score"]
    assert "minimum" not in score and "maximum" not in score
    assert score["description"] == "Quality Constraints: minimum=0, maximum=10."
    tags = schema["properties"]["tags"]
    assert tags["minItems"] == 1 and "maxItems" not in tags
    assert "minItems=2" in tags["description"] and "maxItems=5" in tags["description"]
    assert "pattern" not in schema["properties"]["slug"]
    with pytest.raises(ValidationError):
        Constrained.model_validate({"score": 11, "tags": ["a", "b"], "slug": "ok"})
