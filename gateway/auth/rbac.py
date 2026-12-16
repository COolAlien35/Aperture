from enum import Enum
from typing import Set


class Role(str, Enum):
    ADMIN = "Admin"
    TEAM_LEAD = "Team Lead"
    DEVELOPER = "Developer"

    @classmethod
    def from_storage(cls, value):
        for role in cls:
            if value in (role.value, role.name.lower()):
                return role
        return None


# Define the models each role is permitted to call.
# Admin has access to everything, Team Lead gets expensive reasoning models,
# Developer gets standard/fast models.
ROLE_MODEL_PERMISSIONS = {
    Role.ADMIN: {"*"},  # Wildcard for all models
    Role.TEAM_LEAD: {
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4-turbo",
        "gpt-4",
        "gpt-3.5-turbo",
        "claude-3-opus-20240229",
        "claude-3-sonnet-20240229",
        "claude-3-haiku-20240307",
        "claude-sonnet-4-6",
        "claude-haiku-4",
    },
    Role.DEVELOPER: {
        "gpt-4o-mini",
        "gpt-3.5-turbo",
        "claude-haiku-4",
        "claude-3-haiku-20240307",
        "claude-3-sonnet-20240229",
    },
}


def can_access_model(role_str: str, requested_model: str) -> bool:
    """
    Checks if the given role is allowed to invoke the requested model.
    """
    role = Role.from_storage(role_str)
    if role is None:
        # If the role is unknown, default to safest restrictions (or deny completely)
        return False

    allowed_models: Set[str] = ROLE_MODEL_PERMISSIONS.get(role, set())

    if "*" in allowed_models:
        return True

    return requested_model in allowed_models
