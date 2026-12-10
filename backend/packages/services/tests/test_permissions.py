"""Backend permission actions must match the claims the frontend's better-auth roles grant."""

import pytest

from lang3s.services.common.permissions import PermissionAction, Permissions
from lang3s.services.common.security import AuthedUser


def test_ontology_edit_checks_the_ontology_category():
    assert Permissions.ontology.edit == PermissionAction("ontology", "edit")


def test_ontology_editor_without_metadata_rights_can_edit_ontology():
    user = AuthedUser(user_id="u1", role="ontologist", permissions={"ontology": ["edit"]})
    assert user.has_permission(Permissions.ontology.edit)


def test_metadata_edit_rights_do_not_grant_ontology_edit():
    user = AuthedUser(user_id="u2", role="curator", permissions={"metadata": ["edit"]})
    assert not user.has_permission(Permissions.ontology.edit)
    assert user.has_permission(Permissions.metadata.edit)


def test_api_key_update_checks_the_api_key_category():
    assert Permissions.apiKey.update == PermissionAction("apiKey", "update")


def test_api_key_manager_with_update_claim_can_update_api_keys():
    user = AuthedUser(user_id="u3", role="modeller", permissions={"apiKey": ["create", "update", "delete"]})
    assert user.has_permission(Permissions.apiKey.update)


def test_api_key_create_and_delete_claims_do_not_grant_update():
    user = AuthedUser(user_id="u4", role="legacy", permissions={"apiKey": ["create", "delete"]})
    assert not user.has_permission(Permissions.apiKey.update)
    assert user.has_permission(Permissions.apiKey.create)


# Story 024-single-role-permissions: backend action names match better-auth's statement names.
def test_impersonate_admin_uses_better_auths_impersonate_admins_action():
    assert Permissions.user.impersonate_admin.value == "impersonate-admins"
    assert Permissions.user.impersonate_admin == PermissionAction("user", "impersonate-admins")


def test_impersonate_admins_claim_grants_impersonate_admin():
    user = AuthedUser(user_id="u5", role="admin", permissions={"user": ["impersonate-admins"]})
    assert user.has_permission(Permissions.user.impersonate_admin)


# Story 059-analytics-rebuild-from-postgres AC7: a new `analytics:rebuild` permission, granted only to the admin role
# on the frontend. The backend checks the JWT claim, never the role name.
ADMIN_CLAIMS: dict[str, list[str]] = {
    "project": ["create", "share", "update", "delete"],
    "apiKey": ["create", "update", "delete"],
    "job": ["list", "get", "delete", "create"],
    "metadata": ["edit"],
    "ontology": ["edit"],
    "analytics": ["rebuild"],
}
NON_ADMIN_CLAIMS: dict[str, dict[str, list[str]]] = {
    "user": {},
    "analyst": {"project": ["create", "share", "update", "delete"]},
    "modeller": {
        "project": ["create", "share", "update", "delete"],
        "apiKey": ["create", "update", "delete"],
        "job": ["list", "get", "delete", "create"],
        "metadata": ["edit"],
        "ontology": ["edit"],
    },
    "dataLoader": {
        "project": ["create", "share", "update", "delete"],
        "apiKey": ["create", "update", "delete"],
        "job": ["list", "get", "delete", "create"],
    },
}


def test_ac7_analytics_rebuild_checks_the_analytics_category():
    assert Permissions.analytics.rebuild == PermissionAction("analytics", "rebuild")


def test_ac7_admin_claims_grant_analytics_rebuild():
    user = AuthedUser(user_id="a1", role="admin", permissions=ADMIN_CLAIMS)
    assert user.has_permission(Permissions.analytics.rebuild)


@pytest.mark.parametrize("role", sorted(NON_ADMIN_CLAIMS))
def test_ac7_non_admin_role_claims_do_not_grant_analytics_rebuild(role: str):
    user = AuthedUser(user_id=f"u-{role}", role=role, permissions=NON_ADMIN_CLAIMS[role])
    assert not user.has_permission(Permissions.analytics.rebuild)


def test_ac7_admin_role_name_without_the_claim_does_not_grant_analytics_rebuild():
    claims = {k: v for k, v in ADMIN_CLAIMS.items() if k != "analytics"}
    user = AuthedUser(user_id="a2", role="admin", permissions=claims)
    assert not user.has_permission(Permissions.analytics.rebuild)


@pytest.mark.parametrize("claims", [{"analytics": []}, {"analytics": ["read"]}, {"analytic": ["rebuild"]}])
def test_ac7_other_analytics_claims_do_not_grant_rebuild(claims: dict[str, list[str]]):
    user = AuthedUser(user_id="u9", role="user", permissions=claims)
    assert not user.has_permission(Permissions.analytics.rebuild)


# Story 062-reannotate-api: a new `document:reannotate` permission, granted on the frontend to the admin, modeller and
# dataLoader roles. The backend checks the JWT claim, never the role name.
REANNOTATE_CLAIMS: dict[str, dict[str, list[str]]] = {
    "admin": {**ADMIN_CLAIMS, "document": ["reannotate"]},
    "modeller": {**NON_ADMIN_CLAIMS["modeller"], "document": ["reannotate"]},
    "dataLoader": {**NON_ADMIN_CLAIMS["dataLoader"], "document": ["reannotate"]},
}
NO_REANNOTATE_CLAIMS: dict[str, dict[str, list[str]]] = {
    "user": NON_ADMIN_CLAIMS["user"],
    "analyst": NON_ADMIN_CLAIMS["analyst"],
}


def test_story_062_document_reannotate_checks_the_document_category():
    assert Permissions.document.reannotate == PermissionAction("document", "reannotate")


@pytest.mark.parametrize("role", sorted(REANNOTATE_CLAIMS))
def test_story_062_reannotate_roles_claims_grant_document_reannotate(role: str):
    user = AuthedUser(user_id=f"u-{role}", role=role, permissions=REANNOTATE_CLAIMS[role])
    assert user.has_permission(Permissions.document.reannotate)


@pytest.mark.parametrize("role", sorted(NO_REANNOTATE_CLAIMS))
def test_story_062_user_and_analyst_claims_do_not_grant_document_reannotate(role: str):
    user = AuthedUser(user_id=f"u-{role}", role=role, permissions=NO_REANNOTATE_CLAIMS[role])
    assert not user.has_permission(Permissions.document.reannotate)


@pytest.mark.parametrize("claims", [{"document": []}, {"document": ["read"]}, {"documents": ["reannotate"]}])
def test_story_062_other_document_claims_do_not_grant_reannotate(claims: dict[str, list[str]]):
    user = AuthedUser(user_id="u10", role="admin", permissions=claims)
    assert not user.has_permission(Permissions.document.reannotate)


# Story 100-delete-all-documents-endpoint AC1: a new `document:delete-all` permission, granted on the frontend to the
# admin role only. The other roles keep their current permissions. The backend checks the JWT claim, never the role.
DELETE_ALL_ADMIN_CLAIMS: dict[str, list[str]] = {**ADMIN_CLAIMS, "document": ["reannotate", "delete-all"]}
NO_DELETE_ALL_CLAIMS: dict[str, dict[str, list[str]]] = {
    "user": NON_ADMIN_CLAIMS["user"],
    "analyst": NON_ADMIN_CLAIMS["analyst"],
    "modeller": REANNOTATE_CLAIMS["modeller"],
    "dataLoader": REANNOTATE_CLAIMS["dataLoader"],
}


def test_story_100_document_delete_all_checks_the_document_category():
    assert Permissions.document.delete_all == PermissionAction("document", "delete-all")


def test_story_100_document_reannotate_is_unchanged():
    assert Permissions.document.reannotate == PermissionAction("document", "reannotate")


def test_story_100_admin_claims_grant_document_delete_all_and_still_reannotate():
    user = AuthedUser(user_id="a100", role="admin", permissions=DELETE_ALL_ADMIN_CLAIMS)
    assert user.has_permission(Permissions.document.delete_all)
    assert user.has_permission(Permissions.document.reannotate)


@pytest.mark.parametrize("role", sorted(NO_DELETE_ALL_CLAIMS))
def test_story_100_non_admin_role_claims_do_not_grant_document_delete_all(role: str):
    user = AuthedUser(user_id=f"u-{role}", role=role, permissions=NO_DELETE_ALL_CLAIMS[role])
    assert not user.has_permission(Permissions.document.delete_all)


@pytest.mark.parametrize(
    "claims",
    [
        {"document": ["reannotate"]},
        {"document": []},
        {"document": ["delete"]},
        {"documents": ["delete-all"]},
        {"document": ["delete_all"]},
    ],
    ids=["reannotate-only", "empty", "delete", "wrong-category", "underscore-name"],
)
def test_story_100_other_document_claims_do_not_grant_delete_all(claims: dict[str, list[str]]):
    user = AuthedUser(user_id="u100", role="admin", permissions=claims)
    assert not user.has_permission(Permissions.document.delete_all)
