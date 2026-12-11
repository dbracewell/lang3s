import {
	type Permission,
	Permissions,
	type UserRole,
	UserRoles,
} from "#lib/features/auth/permissions.ts";
import {
	permissionsForRole,
	RolePermissions,
	roleHasPermissions,
} from "#lib/server/role-permissions.ts";
import { afterEach, describe, expect, it } from "vitest";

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
// `auth.ts` both read it, so every entry is pinned. Story 024-single-role-permissions: the table is the flattened
// better-auth role statements, so it uses the JWT names (`job:list`, not `jobs:view`) and has no UI-only names.
// Order is not pinned, only the set.

const PROJECT_ALL: string[] = [
	"project:create",
	"project:share",
	"project:update",
	"project:delete",
];
const API_KEY_ALL: string[] = [
	"apiKey:create",
	"apiKey:update",
	"apiKey:delete",
];
const JOB_ALL: string[] = ["job:list", "job:get", "job:delete", "job:create"];
const ADMIN_USER_AND_SESSION: string[] = [
	"user:create",
	"user:list",
	"user:set-role",
	"user:ban",
	"user:impersonate",
	"user:delete",
	"user:set-password",
	"user:set-email",
	"user:set-phone",
	"user:get",
	"user:update",
	"session:list",
	"session:revoke",
	"session:delete",
];

function sorted(values: readonly string[]): string[] {
	return [...values].sort();
}

describe("RolePermissions", () => {
	it("has exactly one entry per role", () => {
		expect(Object.keys(RolePermissions).sort()).toEqual(
			[...UserRoles].sort(),
		);
	});

	it("grants admin every lang3s permission plus better-auth's admin user and session permissions", () => {
		expect(sorted(RolePermissions.admin)).toEqual(
			sorted([
				...PROJECT_ALL,
				...API_KEY_ALL,
				...JOB_ALL,
				"metadata:edit",
				"ontology:edit",
				"analytics:rebuild",
				"document:reannotate",
				"document:delete-all",
				...ADMIN_USER_AND_SESSION,
			]),
		);
		expect(RolePermissions.admin).not.toBe(Permissions);
	});

	it("does not grant admin user:impersonate-admins, which better-auth's admin role lacks", () => {
		expect(RolePermissions.admin as readonly string[]).not.toContain(
			"user:impersonate-admins",
		);
	});

	it("grants user no permissions", () => {
		expect(RolePermissions.user).toEqual([]);
	});

	it("grants analyst exactly the project permissions", () => {
		expect(sorted(RolePermissions.analyst)).toEqual(sorted(PROJECT_ALL));
	});

	it("grants modeller exactly its permissions", () => {
		expect(sorted(RolePermissions.modeller)).toEqual(
			sorted([
				...PROJECT_ALL,
				...API_KEY_ALL,
				...JOB_ALL,
				"metadata:edit",
				"ontology:edit",
				"document:reannotate",
			]),
		);
	});

	it("grants dataLoader exactly its permissions, without metadata:edit or ontology:edit", () => {
		expect(sorted(RolePermissions.dataLoader)).toEqual(
			sorted([
				...PROJECT_ALL,
				...API_KEY_ALL,
				...JOB_ALL,
				"document:reannotate",
			]),
		);
	});
});

describe("roleHasPermissions", () => {
	describe("any-of by default", () => {
		it("is true when one of several permissions is granted", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["job:list", "project:create"],
				}),
			).toBe(true);
		});

		it("is true when the granted permission comes first", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["project:create", "job:list"],
				}),
			).toBe(true);
		});

		it("is false when none of several permissions is granted", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["job:list", "apiKey:create"],
				}),
			).toBe(false);
		});

		it("is the same as requireAll: false", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["project:create", "job:list"],
					requireAll: false,
				}),
			).toBe(true);
		});
	});

	describe("all-of with requireAll: true", () => {
		it("is false when only some permissions are granted", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["project:create", "job:list"],
					requireAll: true,
				}),
			).toBe(false);
		});

		it("is true when every permission is granted", () => {
			expect(
				roleHasPermissions({
					role: "dataLoader",
					permissions: ["job:list", "job:create", "project:create"],
					requireAll: true,
				}),
			).toBe(true);
		});

		it("is false when no permission is granted", () => {
			expect(
				roleHasPermissions({
					role: "analyst",
					permissions: ["job:list", "apiKey:create"],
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

	// Story 024 review T1 (human-approved): an unknown or prototype-key stored role resolves to "user", the same
	// fallback the JWT uses, so it gets exactly user's permissions (today none).
	describe("unknown roles", () => {
		it("gets user's permissions for a role that is not in RolePermissions", () => {
			expect(
				roleHasPermissions({
					role: "superuser",
					permissions: ["project:create"],
				}),
			).toBe(
				roleHasPermissions({
					role: "user",
					permissions: ["project:create"],
				}),
			);
			expect(
				roleHasPermissions({
					role: "superuser",
					permissions: ["project:create"],
				}),
			).toBe(false);
		});

		it("is false for an unknown role under all-of with an empty list, as for user with no permissions", () => {
			expect(
				roleHasPermissions({
					role: "superuser",
					permissions: [],
					requireAll: true,
				}),
			).toBe(false);
		});

		it("grants an unknown role what user holds", () => {
			const original = RolePermissions.user;
			RolePermissions.user = ["job:list"];
			try {
				expect(
					roleHasPermissions({
						role: "superuser",
						permissions: ["job:list"],
					}),
				).toBe(true);
			} finally {
				RolePermissions.user = original;
			}
		});

		// Hardening (human-approved): roles come from the database, so an inherited Object.prototype key must not be
		// treated as a role table entry. It resolves to user and never throws.
		it.each(["constructor", "__proto__", "toString", "hasOwnProperty"])(
			"is user's answer and does not throw for the prototype key %s",
			(role) => {
				for (const requireAll of [false, true]) {
					let result: boolean | undefined;
					expect(() => {
						result = roleHasPermissions({
							role: role,
							permissions: ["project:create"],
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

		it.each(["constructor", "__proto__", "toString", "hasOwnProperty"])(
			"grants the prototype key %s what user holds",
			(role) => {
				const original = RolePermissions.user;
				RolePermissions.user = ["job:list"];
				try {
					expect(
						roleHasPermissions({ role, permissions: ["job:list"] }),
					).toBe(true);
				} finally {
					RolePermissions.user = original;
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
		RolePermissions.user = ["job:list"];
		try {
			expect(permissionsForRole("user")).toEqual(["job:list"]);
		} finally {
			RolePermissions.user = original;
		}
	});

	// Story 024 review T1: a missing or unknown role resolves to "user".
	it.each([null, undefined, "", "superuser", "Admin", " admin"])(
		"returns RolePermissions.user for the role %j",
		(role) => {
			const result = permissionsForRole(role);
			expect(Array.isArray(result)).toBe(true);
			expect(result).toEqual(RolePermissions.user);
		},
	);

	it.each([null, undefined, "", "superuser", "Admin", " admin"])(
		"returns what user holds, not [], for the role %j",
		(role) => {
			const original = RolePermissions.user;
			RolePermissions.user = ["job:list"];
			try {
				expect(permissionsForRole(role)).toEqual(["job:list"]);
			} finally {
				RolePermissions.user = original;
			}
		},
	);

	it.each(PROTOTYPE_KEYS)(
		"returns a plain array of user's permissions for the prototype key %s",
		(role) => {
			let result: unknown;
			expect(() => {
				result = permissionsForRole(role);
			}).not.toThrow();
			expect(Array.isArray(result)).toBe(true);
			expect(result).toEqual(RolePermissions.user);
			expect(result).not.toBe(Object.prototype);
			expect(typeof result).not.toBe("function");
		},
	);

	it.each(PROTOTYPE_KEYS)(
		"returns what user holds for the prototype key %s",
		(role) => {
			const original = RolePermissions.user;
			RolePermissions.user = ["job:list"];
			try {
				expect(permissionsForRole(role)).toEqual(["job:list"]);
			} finally {
				RolePermissions.user = original;
			}
		},
	);
});

// Story 024 review D1: `permissionsForRole` returns a copy, so a caller cannot change the role table.
describe("permissionsForRole returns a copy", () => {
	// Until permissionsForRole copies, these tests mutate the live table. Snapshot it and restore it in place after
	// each test, so a failure here cannot leak into later tests.
	const snapshot = Object.fromEntries(
		UserRoles.map((role) => [role, [...RolePermissions[role]]]),
	) as Record<UserRole, Permission[]>;
	afterEach(() => {
		for (const role of UserRoles) {
			const live = RolePermissions[role];
			live.splice(0, live.length, ...snapshot[role]);
		}
	});

	it.each(UserRoles)(
		"two calls for %s return equal but distinct arrays",
		(role) => {
			const first = permissionsForRole(role);
			const second = permissionsForRole(role);
			expect(first).toEqual(second);
			expect(first).not.toBe(second);
			expect(first).not.toBe(RolePermissions[role]);
		},
	);

	it.each([null, "superuser", "__proto__"])(
		"the fallback for %j is not the live RolePermissions.user array",
		(role) => {
			expect(permissionsForRole(role)).not.toBe(RolePermissions.user);
		},
	);

	it.each(["admin", "modeller", "dataLoader", "analyst"] as const)(
		"pushing onto the result for %s does not change RolePermissions or a later call",
		(role) => {
			const before = [...RolePermissions[role]];
			const result = permissionsForRole(role);
			result.push("metadata:edit", "user:impersonate-admins");
			expect(RolePermissions[role]).toEqual(before);
			expect(permissionsForRole(role)).toEqual(before);
		},
	);

	it.each(["admin", "modeller", "dataLoader", "analyst"] as const)(
		"sorting the result for %s does not reorder RolePermissions or a later call",
		(role) => {
			const before = [...RolePermissions[role]];
			permissionsForRole(role).sort().reverse();
			expect(RolePermissions[role]).toEqual(before);
			expect(permissionsForRole(role)).toEqual(before);
		},
	);

	it.each(["admin", "modeller", "dataLoader", "analyst"] as const)(
		"splicing the result for %s does not remove from RolePermissions or a later call",
		(role) => {
			const before = [...RolePermissions[role]];
			permissionsForRole(role).splice(0);
			expect(RolePermissions[role]).toEqual(before);
			expect(permissionsForRole(role)).toEqual(before);
		},
	);

	it("pushing onto the fallback result does not grant user anything", () => {
		permissionsForRole("superuser").push("job:list");
		expect(RolePermissions.user).toEqual([]);
		expect(permissionsForRole("user")).toEqual([]);
	});
});

// Story 024 review T1: a missing role resolves to "user", which today holds no permissions.
describe("roleHasPermissions with a missing role", () => {
	it.each([null, undefined, ""])(
		"is user's answer (false) for the role %j under any-of and all-of",
		(role) => {
			for (const requireAll of [false, true]) {
				expect(
					roleHasPermissions({
						role,
						permissions: ["project:create"],
						requireAll,
					}),
				).toBe(false);
				expect(
					roleHasPermissions({ role, permissions: [], requireAll }),
				).toBe(false);
			}
		},
	);

	it.each([null, undefined, ""])(
		"grants the role %j what user holds",
		(role) => {
			const original = RolePermissions.user;
			RolePermissions.user = ["job:list"];
			try {
				expect(
					roleHasPermissions({ role, permissions: ["job:list"] }),
				).toBe(true);
			} finally {
				RolePermissions.user = original;
			}
		},
	);
});

// Story 059-analytics-rebuild-from-postgres AC7: `analytics:rebuild` is held by admin only.
describe("analytics:rebuild permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("analytics:rebuild");
	});

	it("is granted to admin", () => {
		expect(RolePermissions.admin).toContain("analytics:rebuild");
		expect(
			roleHasPermissions({
				role: "admin",
				permissions: ["analytics:rebuild"],
			}),
		).toBe(true);
	});

	it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
		"is not granted to %s",
		(role) => {
			expect(RolePermissions[role] as readonly string[]).not.toContain(
				"analytics:rebuild",
			);
			expect(
				roleHasPermissions({
					role,
					permissions: ["analytics:rebuild"],
				}),
			).toBe(false);
		},
	);

	it.each(UserRoles.filter((role): role is UserRole => role !== "admin"))(
		"%s holds no analytics permission",
		(role) => {
			expect(
				RolePermissions[role].filter((p) => p.startsWith("analytics:")),
			).toEqual([]);
		},
	);
});

// Story 062-reannotate-api: `document:reannotate` is held by admin, modeller and dataLoader.
describe("document:reannotate permission", () => {
	it("is a known permission", () => {
		expect(Permissions).toContain("document:reannotate");
	});

	it.each(["admin", "modeller", "dataLoader"] as const)(
		"is granted to %s",
		(role) => {
			expect(RolePermissions[role]).toContain("document:reannotate");
			expect(
				roleHasPermissions({
					role,
					permissions: ["document:reannotate"],
				}),
			).toBe(true);
		},
	);

	it.each(["user", "analyst"] as const)("is not granted to %s", (role) => {
		expect(RolePermissions[role] as readonly string[]).not.toContain(
			"document:reannotate",
		);
		expect(
			roleHasPermissions({
				role,
				permissions: ["document:reannotate"],
			}),
		).toBe(false);
	});

	it("an unknown role falls back to user and does not get it", () => {
		expect(
			roleHasPermissions({
				role: "superuser",
				permissions: ["document:reannotate"],
			}),
		).toBe(false);
	});
});
