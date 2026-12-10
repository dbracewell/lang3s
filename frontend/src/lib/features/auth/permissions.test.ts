import {
	ac,
	admin,
	analyst,
	dataLoader,
	modeller,
	Permissions,
	user,
	UserRoles,
} from "#lib/features/auth/permissions.ts";
import {
	adminAc,
	defaultStatements,
	userAc,
} from "better-auth/plugins/admin/access";
import { describe, expect, it } from "vitest";

// Story 021-api-key-permission-enforcement (human-approved scope extension): better-auth access-control roles
// gain `apiKey:update` alongside create and delete. These statements become the `permissions` claim in the JWT
// that the backend checks.

describe("apiKey access-control statements", () => {
	it("lists apiKey:update as a permission", () => {
		expect(Permissions).toContain("apiKey:update");
	});

	it.each([
		["admin", admin],
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)("%s can create, update and delete api keys", (_role, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.apiKey).toEqual(["create", "update", "delete"]);
		expect(
			role.authorize({ apiKey: ["create", "update", "delete"] }).success,
		).toBe(true);
	});

	it.each([
		["user", user],
		["analyst", analyst],
	] as const)("%s has no apiKey statements", (_role, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.apiKey).toBeUndefined();
		expect(role.authorize({ apiKey: ["update"] }).success).toBe(false);
	});
});

// Exact shapes of the exported constants and access-control roles. These pin every statement literal so that a
// changed or dropped action is caught (the JWT `permissions` claim is built from `role.statements`).

const PROJECT = ["create", "share", "update", "delete"];
const API_KEY = ["create", "update", "delete"];
const JOB = ["list", "get", "delete", "create"];
const METADATA = ["edit"];
const ONTOLOGY = ["edit"];
const ANALYTICS = ["rebuild"];
// Story 100-delete-all-documents-endpoint: `document:delete-all` joins the document asset, granted to admin only.
const DOCUMENT = ["reannotate", "delete-all"];
const DOCUMENT_REANNOTATE = ["reannotate"];

describe("UserRoles", () => {
	it("lists exactly the five roles in order", () => {
		expect(UserRoles).toEqual([
			"admin",
			"user",
			"analyst",
			"modeller",
			"dataLoader",
		]);
	});
});

// Story 024-single-role-permissions: `Permissions` is derived from the access-control statements as
// `${asset}:${action}`, so it uses the JWT names and has no UI-only names (`jobs:view`, `data:*`, `model:*`,
// `project:view`).
describe("Permissions", () => {
	it("lists exactly the known permissions in order", () => {
		expect(Permissions).toEqual([
			"user:create",
			"user:list",
			"user:set-role",
			"user:ban",
			"user:impersonate",
			"user:impersonate-admins",
			"user:delete",
			"user:set-password",
			"user:set-email",
			"user:set-phone",
			"user:get",
			"user:update",
			"session:list",
			"session:revoke",
			"session:delete",
			"project:create",
			"project:share",
			"project:update",
			"project:delete",
			"apiKey:create",
			"apiKey:update",
			"apiKey:delete",
			"job:list",
			"job:get",
			"job:delete",
			"job:create",
			"metadata:edit",
			"ontology:edit",
			"analytics:rebuild",
			"document:reannotate",
			"document:delete-all",
		]);
	});
});

describe("access control statements by asset", () => {
	it("ac.statements is exactly the default statements plus the lang3s assets", () => {
		expect(ac.statements).toEqual({
			...defaultStatements,
			project: PROJECT,
			apiKey: API_KEY,
			job: JOB,
			metadata: METADATA,
			ontology: ONTOLOGY,
			analytics: ANALYTICS,
			document: DOCUMENT,
		});
	});

	it("keeps better-auth's default user and session statements", () => {
		const statements = ac.statements as Record<string, readonly string[]>;
		expect(statements.user).toEqual(defaultStatements.user);
		expect(statements.session).toEqual(defaultStatements.session);
		expect(statements.user.length).toBeGreaterThan(0);
		expect(statements.session).toEqual(["list", "revoke", "delete"]);
	});
});

describe("role statements", () => {
	it("admin has every lang3s asset plus better-auth's admin statements", () => {
		expect(admin.statements).toEqual({
			project: PROJECT,
			apiKey: API_KEY,
			job: JOB,
			metadata: METADATA,
			ontology: ONTOLOGY,
			analytics: ANALYTICS,
			document: DOCUMENT,
			...adminAc.statements,
		});
		expect(Object.keys(admin.statements).sort()).toEqual(
			[
				"analytics",
				"apiKey",
				"document",
				"job",
				"metadata",
				"ontology",
				"project",
				"session",
				"user",
			].sort(),
		);
	});

	it("user has only better-auth's user statements", () => {
		expect(user.statements).toEqual({ ...userAc.statements });
		expect(user.statements).toEqual({ user: [], session: [] });
	});

	it("analyst has project plus better-auth's user statements", () => {
		expect(analyst.statements).toEqual({
			project: PROJECT,
			...userAc.statements,
		});
	});

	it("modeller has project, apiKey, job, metadata, ontology and document plus user statements", () => {
		expect(modeller.statements).toEqual({
			project: PROJECT,
			apiKey: API_KEY,
			job: JOB,
			metadata: METADATA,
			ontology: ONTOLOGY,
			document: DOCUMENT_REANNOTATE,
			...userAc.statements,
		});
	});

	it("dataLoader has project, apiKey, job and document plus user statements", () => {
		expect(dataLoader.statements).toEqual({
			project: PROJECT,
			apiKey: API_KEY,
			job: JOB,
			document: DOCUMENT_REANNOTATE,
			...userAc.statements,
		});
	});
});

// Each role's `authorize` is typed against its own statements; widen it so roles can be checked generically.
type Role = { authorize: (request: never) => { success: boolean } };

function authorized(role: Role, asset: string, actions: readonly string[]) {
	return role.authorize({ [asset]: actions } as never).success;
}

const ROLES: Record<string, Role> = {
	admin,
	user,
	analyst,
	modeller,
	dataLoader,
};

// [asset, actions, roles that are authorized for every listed action]
const ASSET_GRANTS: [string, readonly string[], string[]][] = [
	["project", PROJECT, ["admin", "analyst", "modeller", "dataLoader"]],
	["apiKey", API_KEY, ["admin", "modeller", "dataLoader"]],
	["job", JOB, ["admin", "modeller", "dataLoader"]],
	["metadata", METADATA, ["admin", "modeller"]],
	["ontology", ONTOLOGY, ["admin", "modeller"]],
	// Story 059-analytics-rebuild-from-postgres AC7: only admin may rebuild the analytics snapshot.
	["analytics", ANALYTICS, ["admin"]],
	// Story 062-reannotate-api: admin, modeller and dataLoader may start a reannotation.
	["document", DOCUMENT_REANNOTATE, ["admin", "modeller", "dataLoader"]],
	// Story 100-delete-all-documents-endpoint: only admin may delete every document.
	["document", ["delete-all"], ["admin"]],
	["user", adminAc.statements.user, ["admin"]],
	["session", ["list", "revoke", "delete"], ["admin"]],
];

describe("authorize per asset", () => {
	for (const [asset, actions, granted] of ASSET_GRANTS) {
		for (const [name, role] of Object.entries(ROLES)) {
			const allowed = granted.includes(name);
			it(`${name} ${allowed ? "is" : "is not"} authorized for ${asset}:${actions.join(",")}`, () => {
				expect(authorized(role, asset, actions)).toBe(allowed);
			});

			if (allowed) {
				it.each(actions)(
					`${name} is authorized for ${asset}:%s on its own`,
					(action) => {
						expect(authorized(role, asset, [action])).toBe(true);
					},
				);
			} else {
				it.each(actions)(
					`${name} is not authorized for ${asset}:%s on its own`,
					(action) => {
						expect(authorized(role, asset, [action])).toBe(false);
					},
				);
			}
		}
	}

	it.each(Object.entries(ROLES))(
		"%s is not authorized for an unknown action on a known asset",
		(_name, role) => {
			expect(authorized(role, "project", ["view"])).toBe(false);
			expect(authorized(role, "job", ["view"])).toBe(false);
		},
	);

	it("admin is not authorized for impersonate-admins, which adminAc does not grant", () => {
		expect(admin.authorize({ user: ["impersonate-admins"] }).success).toBe(
			false,
		);
	});
});

// Story 059-analytics-rebuild-from-postgres AC7: a new `analytics:rebuild` permission, granted to admin only.
describe("analytics:rebuild permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("analytics:rebuild");
	});

	it("is the only analytics action", () => {
		expect(Permissions.filter((p) => p.startsWith("analytics:"))).toEqual([
			"analytics:rebuild",
		]);
	});

	it("admin holds it", () => {
		expect(
			(admin.statements as Record<string, readonly string[]>).analytics,
		).toEqual(["rebuild"]);
		expect(admin.authorize({ analytics: ["rebuild"] }).success).toBe(true);
	});

	it.each([
		["user", user],
		["analyst", analyst],
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)("%s does not hold it", (_name, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.analytics).toBeUndefined();
		expect(authorized(role, "analytics", ["rebuild"])).toBe(false);
	});
});

// Story 062-reannotate-api: a new `document:reannotate` permission, granted to admin, modeller and dataLoader.
describe("document:reannotate permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("document:reannotate");
	});

	it("is the first of the document actions, followed by delete-all", () => {
		expect(Permissions.filter((p) => p.startsWith("document:"))).toEqual([
			"document:reannotate",
			"document:delete-all",
		]);
	});

	it.each([
		["admin", admin],
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)("%s holds it", (_name, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.document).toContain("reannotate");
		expect(authorized(role, "document", ["reannotate"])).toBe(true);
	});

	it.each([
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)("%s holds only reannotate on documents", (_name, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.document).toEqual(["reannotate"]);
	});

	it.each([
		["user", user],
		["analyst", analyst],
	] as const)("%s does not hold it", (_name, role) => {
		const statements = role.statements as Record<string, readonly string[]>;
		expect(statements.document).toBeUndefined();
		expect(authorized(role, "document", ["reannotate"])).toBe(false);
	});
});

// Story 100-delete-all-documents-endpoint AC1: a new `document:delete-all` permission, granted to admin only. The
// other roles keep their current permissions.
describe("document:delete-all permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("document:delete-all");
	});

	it("is declared on the document asset of the access-control statements", () => {
		const statements = ac.statements as Record<string, readonly string[]>;
		expect(statements.document).toEqual(["reannotate", "delete-all"]);
	});

	it("admin holds it alongside reannotate", () => {
		const statements = admin.statements as Record<
			string,
			readonly string[]
		>;
		expect(statements.document).toEqual(["reannotate", "delete-all"]);
		expect(admin.authorize({ document: ["delete-all"] }).success).toBe(
			true,
		);
		expect(
			admin.authorize({ document: ["reannotate", "delete-all"] }).success,
		).toBe(true);
	});

	it.each([
		["user", user],
		["analyst", analyst],
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)("%s does not hold it", (_name, role) => {
		const statements = (role.statements ?? {}) as Record<
			string,
			readonly string[] | undefined
		>;
		expect(statements.document ?? []).not.toContain("delete-all");
		expect(authorized(role, "document", ["delete-all"])).toBe(false);
	});

	it.each([
		["modeller", modeller],
		["dataLoader", dataLoader],
	] as const)(
		"%s is not authorized for reannotate and delete-all together",
		(_name, role) => {
			expect(
				authorized(role, "document", ["reannotate", "delete-all"]),
			).toBe(false);
		},
	);
});
