"""Backend permission actions must match the claims the frontend's better-auth roles grant."""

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
