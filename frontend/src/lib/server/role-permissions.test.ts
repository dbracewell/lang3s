import { Permissions, UserRoles } from "#lib/features/auth/permissions.ts";
import {
	permissionsForRole,
	RolePermissions,
	roleHasPermissions,
} from "#lib/server/role-permissions.ts";
import { describe, expect, it } from "vitest";

// Story 021-api-key-permission-enforcement (human-approved scope extension): a new `apiKey:update` permission,
// held by the roles that already have apiKey create and delete (admin, modeller and dataLoader).

describe("apiKey:update permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("apiKey:update");
	});

	it.each(["admin", "modeller", "dataLoader"] as const)(
		"is granted to %s",
		(role) => {
			expect(RolePermissions[role]).toContain("apiKey:update");
			expect(
				roleHasPermissions({ role, permissions: ["apiKey:update"] }),
			).toBe(true);
		},
	);

	it.each(["user", "analyst"] as const)("is not granted to %s", (role) => {
		expect(RolePermissions[role]).not.toContain("apiKey:update");
		expect(
			roleHasPermissions({ role, permissions: ["apiKey:update"] }),
		).toBe(false);
	});
});

describe("apiKey permissions per role", () => {
	it.each(UserRoles)(
		"%s holds apiKey:update exactly when it holds apiKey:create and apiKey:delete",
		(role) => {
			const granted = RolePermissions[role];
			const canManage =
				granted.includes("apiKey:create") &&
				granted.includes("apiKey:delete");
			expect(granted.includes("apiKey:update")).toBe(canManage);
		},
	);

	it.each(["user", "analyst"] as const)(
		"%s holds no apiKey permission",
		(role) => {
			expect(
				RolePermissions[role].filter((p) => p.startsWith("apiKey:")),
			).toEqual([]);
		},
	);
});

// Exact role-to-permission table. `requirePermission` in `auth.remote.ts` and the api-key enforcement hook in
// `auth.ts` both read it, so every entry is pinned.

const PROJECT_ALL: string[] = [
	"project:create",
	"project:share",
	"project:update",
	"project:delete",
	"project:view",
];

describe("RolePermissions", () => {
	it("has exactly one entry per role", () => {
		expect(Object.keys(RolePermissions).sort()).toEqual(
			[...UserRoles].sort(),
		);
	});

	it("grants admin every permission", () => {
		expect(RolePermissions.admin).toEqual([...Permissions]);
		expect(RolePermissions.admin).not.toBe(Permissions);
	});

	it("grants user only project:view", () => {
		expect(RolePermissions.user).toEqual(["project:view"]);
	});

	it("grants analyst exactly the project permissions", () => {
		expect(RolePermissions.analyst).toEqual(PROJECT_ALL);
	});

	it("grants modeller exactly its permissions", () => {
		expect(RolePermissions.modeller).toEqual([
			...PROJECT_ALL,
			"model:create",
			"model:delete",
			"model:export",
			"apiKey:create",
			"apiKey:update",
			"apiKey:delete",
			"jobs:view",
			"jobs:create",
			"jobs:delete",
			"ontology:edit",
			"metadata:edit",
		]);
	});

	it("grants dataLoader exactly its permissions", () => {
		expect(RolePermissions.dataLoader).toEqual([
			...PROJECT_ALL,
			"data:load",
			"data:update",
			"jobs:view",
			"jobs:create",
			"jobs:delete",
			"ontology:edit",
			"metadata:edit",
			"apiKey:create",
			"apiKey:update",
			"apiKey:delete",
		]);
	});
});

describe("roleHasPermissions", () => {
	describe("any-of by default", () => {
		it("is true when one of several permissions is granted", () => {
			expect(
				roleHasPermissions({
					role: "user",
					permissions: ["data:load", "project:view"],
				}),
			).toBe(true);
		});

		it("is true when the granted permission comes first", () => {
			expect(
				roleHasPermissions({
					role: "user",
					permissions: ["project:view", "data:load"],
				}),
			).toBe(true);
		});

		it("is false when none of several permissions is granted", () => {
			expect(
				roleHasPermissions({
					role: "user",
					permissions: ["data:load", "model:create"],
				}),
			).toBe(false);
		});

		it("is the same as requireAll: false", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["project:view", "data:load"],
					requireAll: false,
				}),
			).toBe(true);
		});
	});

	describe("all-of with requireAll: true", () => {
		it("is false when only some permissions are granted", () => {
			expect(
				roleHasPermissions({
					role: "user",
					permissions: ["project:view", "data:load"],
					requireAll: true,
				}),
			).toBe(false);
		});

		it("is true when every permission is granted", () => {
			expect(
				roleHasPermissions({
					role: "dataLoader",
					permissions: ["data:load", "data:update", "project:view"],
					requireAll: true,
				}),
			).toBe(true);
		});

		it("is false when no permission is granted", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["data:load", "model:create"],
					requireAll: true,
				}),
			).toBe(false);
		});
	});

	describe("an empty permissions list", () => {
		it("is false under any-of", () => {
			expect(roleHasPermissions({ role: "admin", permissions: [] })).toBe(
				false,
			);
		});

		it("is vacuously true under all-of for a role with permissions", () => {
			expect(
				roleHasPermissions({
					role: "admin",
					permissions: [],
					requireAll: true,
				}),
			).toBe(true);
		});
	});

	describe("a role with no permissions", () => {
		it("is false under all-of even for an empty permissions list", () => {
			const original = RolePermissions.user;
			RolePermissions.user = [];
			try {
				expect(
					roleHasPermissions({
						role: "user",
						permissions: [],
						requireAll: true,
					}),
				).toBe(false);
			} finally {
				RolePermissions.user = original;
			}
		});
	});

	describe("unknown roles", () => {
		it("is false for a role that is not in RolePermissions", () => {
			expect(
				roleHasPermissions({
					role: "superuser",
					permissions: ["project:view"],
				}),
			).toBe(false);
		});

		it("is false for an unknown role under all-of with an empty list", () => {
			expect(
				roleHasPermissions({
					role: "superuser",
					permissions: [],
					requireAll: true,
				}),
			).toBe(false);
		});

		// Hardening (human-approved): roles come from the database, so an inherited Object.prototype key must not be
		// treated as a role table entry.
		it.each(["constructor", "__proto__", "toString", "hasOwnProperty"])(
			"is false and does not throw for the prototype key %s",
			(role) => {
				for (const requireAll of [false, true]) {
					let result: boolean | undefined;
					expect(() => {
						result = roleHasPermissions({
							role: role,
							permissions: ["project:view"],
							requireAll,
						});
					}).not.toThrow();
					expect(result).toBe(false);
					expect(
						roleHasPermissions({
							role: role,
							permissions: [],
							requireAll,
						}),
					).toBe(false);
				}
			},
		);
	});
});

// Review D2/D5 (human-approved): roles come from the database as `string | null | undefined`, so the safe lookup
// `permissionsForRole` is the single place that maps a stored role to its permissions.
const PROTOTYPE_KEYS = [
	"constructor",
	"__proto__",
	"toString",
	"hasOwnProperty",
	"valueOf",
] as const;

describe("permissionsForRole", () => {
	it.each(UserRoles)("returns exactly RolePermissions.%s", (role) => {
		expect(permissionsForRole(role)).toEqual(RolePermissions[role]);
	});

	it("reads the live RolePermissions table", () => {
		const original = RolePermissions.user;
		RolePermissions.user = ["data:load"];
		try {
			expect(permissionsForRole("user")).toEqual(["data:load"]);
		} finally {
			RolePermissions.user = original;
		}
	});

	it.each([null, undefined, "", "superuser", "Admin", " admin"])(
		"returns [] for the role %j",
		(role) => {
			const result = permissionsForRole(role);
			expect(Array.isArray(result)).toBe(true);
			expect(result).toEqual([]);
		},
	);

	it.each(PROTOTYPE_KEYS)(
		"returns a plain empty array for the prototype key %s",
		(role) => {
			let result: unknown;
			expect(() => {
				result = permissionsForRole(role);
			}).not.toThrow();
			expect(Array.isArray(result)).toBe(true);
			expect(result).toEqual([]);
			expect(result).not.toBe(Object.prototype);
			expect(typeof result).not.toBe("function");
		},
	);
});

describe("roleHasPermissions with a missing role", () => {
	it.each([null, undefined, ""])(
		"is false for the role %j under any-of and all-of",
		(role) => {
			for (const requireAll of [false, true]) {
				expect(
					roleHasPermissions({
						role,
						permissions: ["project:view"],
						requireAll,
					}),
				).toBe(false);
				expect(
					roleHasPermissions({ role, permissions: [], requireAll }),
				).toBe(false);
			}
		},
	);
});
