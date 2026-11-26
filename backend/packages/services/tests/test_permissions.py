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
