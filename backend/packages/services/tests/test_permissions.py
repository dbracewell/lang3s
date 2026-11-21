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
