import { createAccessControl } from "better-auth/plugins/access";
import {
	adminAc,
	defaultStatements,
	userAc,
} from "better-auth/plugins/admin/access";

export const UserRoles = [
	"admin",
	"user",
	"analyst",
	"modeller",
	"dataLoader",
] as const;

export type UserRole = (typeof UserRoles)[number];

const permissionsByAsset = {
	...defaultStatements,
	project: ["create", "share", "update", "delete"],
	apiKey: ["create", "update", "delete"],
	job: ["list", "get", "delete", "create"],
	metadata: ["edit"],
	ontology: ["edit"],
	analytics: ["rebuild"],
	kb: ["rebuild"],
	document: ["reannotate", "delete-all"],
} as const;

type Statements = typeof permissionsByAsset;

/** Every permission, as `${asset}:${action}`, the same names better-auth puts in the JWT `permissions` claim. */
export type Permission = {
	[Asset in keyof Statements]: `${Asset}:${Statements[Asset][number]}`;
}[keyof Statements];

/** Flattens access-control statements to `${asset}:${action}` permissions, in statement order. */
export function flattenStatements(
	statements: Record<string, readonly string[]>,
): Permission[] {
	return Object.entries(statements).flatMap(([asset, actions]) =>
		actions.map((action) => `${asset}:${action}` as Permission),
	);
}

export const Permissions: readonly Permission[] =
	flattenStatements(permissionsByAsset);

export const ac = createAccessControl(permissionsByAsset);

export const user = ac.newRole({
	...userAc.statements,
});

export const admin = ac.newRole({
	project: ["create", "share", "update", "delete"],
	apiKey: ["create", "update", "delete"],
	job: ["list", "get", "delete", "create"],
	metadata: ["edit"],
	ontology: ["edit"],
	analytics: ["rebuild"],
	kb: ["rebuild"],
	document: ["reannotate", "delete-all"],
	...adminAc.statements,
});

export const analyst = ac.newRole({
	project: ["create", "share", "update", "delete"],
	...userAc.statements,
});

export const modeller = ac.newRole({
	project: ["create", "share", "update", "delete"],
	apiKey: ["create", "update", "delete"],
	job: ["list", "get", "delete", "create"],
	metadata: ["edit"],
	ontology: ["edit"],
	document: ["reannotate"],
	...userAc.statements,
});

export const dataLoader = ac.newRole({
	project: ["create", "share", "update", "delete"],
	apiKey: ["create", "update", "delete"],
	job: ["list", "get", "delete", "create"],
	document: ["reannotate"],
	...userAc.statements,
});

/** The better-auth role object for each role name. */
export const RoleObjects = {
	admin,
	user,
	analyst,
	modeller,
	dataLoader,
} as const satisfies Record<UserRole, unknown>;

/** Resolves a stored role to a known role: a missing, unknown or prototype-key role falls back to `"user"`. */
export function resolveRole(role: string | null | undefined): UserRole {
	// `String` turns a missing role into "null" or "undefined", neither of which is a role.
	return Object.hasOwn(RoleObjects, String(role))
		? (role as UserRole)
		: "user";
}
