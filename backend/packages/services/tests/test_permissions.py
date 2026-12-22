"""Backend permission actions and AuthedUser.has_permission behavior."""

import pytest

from lang3s.services.common.permissions import PermissionAction, Permissions
from lang3s.services.common.security import AuthedUser


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (Permissions.ontology.edit, PermissionAction("ontology", "edit")),
        (Permissions.apiKey.update, PermissionAction("apiKey", "update")),
        (Permissions.user.impersonate_admin, PermissionAction("user", "impersonate-admins")),
        (Permissions.analytics.rebuild, PermissionAction("analytics", "rebuild")),
        (Permissions.kb.rebuild, PermissionAction("kb", "rebuild")),
        (Permissions.document.reannotate, PermissionAction("document", "reannotate")),
        (Permissions.document.delete_all, PermissionAction("document", "delete-all")),
    ],
)
def test_permission_action_names_match_better_auth_claims(action: PermissionAction, expected: PermissionAction):
    assert action == expected


@pytest.mark.parametrize(
    ("claims", "action", "expected"),
    [
        ({"ontology": ["edit"]}, Permissions.ontology.edit, True),
        ({"metadata": ["edit"]}, Permissions.ontology.edit, False),
        ({"apiKey": ["create", "update", "delete"]}, Permissions.apiKey.update, True),
        ({"apiKey": ["create", "delete"]}, Permissions.apiKey.update, False),
        ({"user": ["impersonate-admins"]}, Permissions.user.impersonate_admin, True),
        ({"analytics": ["rebuild"]}, Permissions.analytics.rebuild, True),
        ({"kb": ["rebuild"]}, Permissions.kb.rebuild, True),
        ({"kb": []}, Permissions.kb.rebuild, False),
        ({"analytics": ["rebuild"]}, Permissions.kb.rebuild, False),
        ({"analytics": []}, Permissions.analytics.rebuild, False),
        ({"analytics": ["read"]}, Permissions.analytics.rebuild, False),
        ({"analytic": ["rebuild"]}, Permissions.analytics.rebuild, False),
        ({"document": ["reannotate"]}, Permissions.document.reannotate, True),
        ({"document": ["reannotate"]}, Permissions.document.delete_all, False),
        ({"document": ["reannotate", "delete-all"]}, Permissions.document.delete_all, True),
        ({"documents": ["delete-all"]}, Permissions.document.delete_all, False),
        ({"document": ["delete_all"]}, Permissions.document.delete_all, False),
        ({}, Permissions.analytics.rebuild, False),
    ],
)
def test_has_permission_checks_claims_not_role_name(
    claims: dict[str, list[str]], action: PermissionAction, expected: bool
):
    user = AuthedUser(user_id="u1", role="admin", permissions=claims)
    assert user.has_permission(action) is expected
