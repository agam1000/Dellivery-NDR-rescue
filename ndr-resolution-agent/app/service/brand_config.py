from typing import Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


ALLOWED_ACTIONS = {"reattempt", "address_update", "prepaid", "rto", "opt_out"}


class BrandPolicy(BaseModel):
    brand_name: str = Field(..., min_length=1, max_length=128)
    tone: str = Field(default="polite", pattern="^(polite|formal|friendly)$")
    supported_languages: List[str] = Field(default_factory=lambda: ["en", "hi"])
    initial_templates: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    clarification_templates: Dict[str, str] = Field(default_factory=dict)
    permitted_actions: List[str] = Field(
        default_factory=lambda: ["reattempt", "address_update", "prepaid", "rto", "opt_out"]
    )
    max_reattempt_days: int = Field(default=3, ge=0, le=3)
    allow_sunday_delivery: bool = False
    allow_cod_to_prepaid: bool = True
    allow_address_update: bool = True
    max_reminders: int = Field(default=1, ge=0, le=3)
    escalate_on_abuse: bool = True
    escalate_on_uncertain_write: bool = True

    @field_validator("permitted_actions")
    @classmethod
    def _validate_actions(cls, actions: List[str]) -> List[str]:
        invalid = set(actions) - ALLOWED_ACTIONS
        if invalid:
            raise ValueError(f"Unsupported permitted_actions: {sorted(invalid)}")
        return actions

    def is_action_permitted(self, action: str) -> bool:
        if action not in self.permitted_actions:
            return False
        if action == "prepaid" and not self.allow_cod_to_prepaid:
            return False
        if action == "address_update" and not self.allow_address_update:
            return False
        return True


class BrandConfigStore:
    """Isolated per-brand policy registry with safe defaults."""

    def __init__(self):
        self._policies: Dict[str, BrandPolicy] = {
            "default": BrandPolicy(brand_name="default")
        }

    def set_policy(self, policy: BrandPolicy) -> BrandPolicy:
        key = policy.brand_name.strip().lower()
        self._policies[key] = policy.model_copy(deep=True)
        return self._policies[key]

    def get_policy(self, brand_name: Optional[str]) -> BrandPolicy:
        if not brand_name:
            return self._policies["default"].model_copy(deep=True)
        key = brand_name.strip().lower()
        policy = self._policies.get(key)
        if policy is None:
            return BrandPolicy(brand_name=brand_name)
        return policy.model_copy(deep=True)

    def list_policies(self) -> List[BrandPolicy]:
        return [p.model_copy(deep=True) for p in self._policies.values()]
