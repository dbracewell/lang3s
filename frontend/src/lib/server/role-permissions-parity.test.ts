import {
	ac,
	admin,
	analyst,
	dataLoader,
	modeller,
	Permissions,
	RoleObjects,
	user,
	type UserRole,
	UserRoles,
} from "#lib/features/auth/permissions.ts";
import { authClient } from "#lib/features/auth/auth-client.ts";
import {
	NAVIGATION_LINKS,
	type NavigationGroup,
	type NavigationLink,
} from "#lib/features/common/navigation.ts";
import { auth, db, getPermissionsForRole } from "#lib/server/auth.ts";
import { getNavigationLinks } from "#lib/server/navigation.ts";
import {
	permissionsForRole,
	RolePermissions,
	roleHasPermissions,
} from "#lib/server/role-permissions.ts";
import { AUTH_DATABASE_URL } from "$app/env/private";
import { existsSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, describe, expect, it, vi } from "vitest";

// Story 024-single-role-permissions: the UI (`RolePermissions` / `roleHasPermissions`) and the JWT
// (`getPermissionsForRole`, the role's better-auth statements) must grant exactly the same permissions, named the
// same way, and every permission the backend checks must exist in the frontend definition. The better-auth
// statements in `features/auth/permissions.ts` are the single source of truth.

// `auth.ts` opens SQLite and reads env at import, so give it a throwaway database (same setup as auth.test.ts).
vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-role-parity-"));
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		ADDRESS_HEADER: undefined,
	};
});

vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

// Review T4: close the SQLite handle `auth.ts` opened before removing its directory (same as auth.test.ts).
afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

function flatten(statements: Record<string, readonly string[]>): string[] {
	return Object.entries(statements).flatMap(([asset, actions]) =>
		actions.map((action) => `${asset}:${action}`),
	);
}

function sorted(values: Iterable<string>): string[] {
	return [...values].sort();
}

const ALL_PERMISSIONS = Permissions as readonly string[];

/**
 * Review T3: the permissions the UI check is asked about. Not only `Permissions`, but also every name any role holds
 * in `RolePermissions` and every name any role's JWT claim carries, so a name outside `Permissions` that one side
 * grants is still compared.
 */
function permissionUniverse(): string[] {
	const universe = new Set<string>(ALL_PERMISSIONS);
	for (const role of UserRoles) {
		for (const p of RolePermissions[role]) universe.add(p);
		for (const p of flatten(getPermissionsForRole(role))) universe.add(p);
	}
	return [...universe];
}

/** The permissions in the permission universe that the UI check grants to `role`. */
function uiGranted(role: string | null | undefined): string[] {
	return permissionUniverse().filter((p) =>
		roleHasPermissions({ role, permissions: [p as never] }),
	);
}

/** The permissions the JWT `permissions` claim carries for `role`. */
function jwtGranted(role: string | null | undefined): string[] {
	return flatten(getPermissionsForRole(role));
}

const ROLE_OBJECTS = { admin, user, analyst, modeller, dataLoader } as const;

const REMOVED_NAMES = [
	"jobs:view",
	"jobs:create",
	"jobs:delete",
	"data:load",
	"data:update",
	"model:create",
	"model:delete",
	"model:export",
	"project:view",
];

describe("AC4: roleHasPermissions grants exactly what the JWT carries", () => {
	it.each(UserRoles)(
		"%s: every permission roleHasPermissions grants is in the JWT",
		(role) => {
			const jwt = new Set(jwtGranted(role));
			const missing = uiGranted(role).filter((p) => !jwt.has(p));
			expect(missing).toEqual([]);
		},
	);

	it.each(UserRoles)(
		"%s: every permission in the JWT is granted by roleHasPermissions",
		(role) => {
			const ui = new Set(uiGranted(role));
			const missing = jwtGranted(role).filter((p) => !ui.has(p));
			expect(missing).toEqual([]);
		},
	);

	it.each(UserRoles)(
		"%s: the UI and JWT permission sets are equal",
		(role) => {
			expect(sorted(uiGranted(role))).toEqual(sorted(jwtGranted(role)));
		},
	);

	it.each(UserRoles)(
		"%s: RolePermissions equals the JWT permission set",
		(role) => {
			expect(sorted(RolePermissions[role])).toEqual(
				sorted(jwtGranted(role)),
			);
		},
	);

	it.each(UserRoles)(
		"%s: RolePermissions has no duplicate entries",
		(role) => {
			expect(new Set(RolePermissions[role]).size).toBe(
				RolePermissions[role].length,
			);
		},
	);
});

describe("AC1: role permissions are derived from the better-auth statements", () => {
	it("Permissions is the flattened access-control statements, in order", () => {
		expect([...ALL_PERMISSIONS]).toEqual(
			flatten(ac.statements as Record<string, readonly string[]>),
		);
	});

	it("Permissions has no duplicate entries", () => {
		expect(new Set(ALL_PERMISSIONS).size).toBe(ALL_PERMISSIONS.length);
	});

	it.each(UserRoles)(
		"RolePermissions.%s is the flattened statements of its better-auth role",
		(role) => {
			const statements = ROLE_OBJECTS[role].statements as Record<
				string,
				readonly string[]
			>;
			expect(sorted(RolePermissions[role])).toEqual(
				sorted(flatten(statements)),
			);
		},
	);

	it.each(UserRoles)(
		"getPermissionsForRole(%s) returns its better-auth role's statements",
		(role) => {
			expect(getPermissionsForRole(role)).toBe(
				ROLE_OBJECTS[role].statements,
			);
		},
	);

	it("RolePermissions has exactly one entry per role", () => {
		expect(sorted(Object.keys(RolePermissions))).toEqual(sorted(UserRoles));
	});

	it("role-permissions.ts contains no hand-written asset:action permission literals", () => {
		const source = readFileSync(
			fileURLToPath(new URL("./role-permissions.ts", import.meta.url)),
			"utf8",
		);
		const literals = source.match(/["'`][A-Za-z]+:[A-Za-z-]+["'`]/g) ?? [];
		expect(literals).toEqual([]);
	});
});

describe("AC2: permission names match between the UI and the JWT", () => {
	it.each(REMOVED_NAMES)("%s is not a frontend permission", (name) => {
		expect(ALL_PERMISSIONS).not.toContain(name);
	});

	it.each(UserRoles)("%s holds none of the removed UI-only names", (role) => {
		const granted = RolePermissions[role] as readonly string[];
		expect(granted.filter((p) => REMOVED_NAMES.includes(p))).toEqual([]);
	});

	it.each(["job:list", "job:create", "job:delete", "job:get"])(
		"%s is a frontend permission",
		(name) => {
			expect(ALL_PERMISSIONS).toContain(name);
		},
	);

	it.each(UserRoles)(
		"every permission RolePermissions.%s holds is a frontend permission",
		(role) => {
			const unknown = (RolePermissions[role] as readonly string[]).filter(
				(p) => !ALL_PERMISSIONS.includes(p),
			);
			expect(unknown).toEqual([]);
		},
	);

	function navigationPermissions(): string[] {
		const found: string[] = [];
		for (const group of NAVIGATION_LINKS) {
			found.push(...(group.permissions ?? []));
			for (const link of group.links) {
				if (!link.separator) found.push(...(link.permissions ?? []));
			}
		}
		return found;
	}

	it("navigation references some permissions", () => {
		expect(navigationPermissions().length).toBeGreaterThan(0);
	});

	it("every permission referenced in the navigation is a frontend permission", () => {
		const unknown = navigationPermissions().filter(
			(p) => !ALL_PERMISSIONS.includes(p),
		);
		expect(unknown).toEqual([]);
	});

	function group(title: string): NavigationGroup {
		const found = NAVIGATION_LINKS.find((g) => g.title === title);
		expect(found).toBeDefined();
		return found as NavigationGroup;
	}

	function link(groupTitle: string, title: string): NavigationLink {
		const found = group(groupTitle).links.find(
			(l) => !l.separator && l.title === title,
		);
		expect(found).toBeDefined();
		return found as NavigationLink;
	}

	it("the Jobs link needs job:list", () => {
		expect(link("Build", "Jobs").permissions).toEqual(["job:list"]);
	});

	it("the Build section is gated by job:list, metadata:edit or ontology:edit", () => {
		expect(sorted(group("Build").permissions ?? [])).toEqual(
			sorted(["job:list", "metadata:edit", "ontology:edit"]),
		);
	});

	it("the Metadata and Ontology Editor links keep their edit permissions", () => {
		expect(link("Build", "Metadata Editor").permissions).toEqual([
			"metadata:edit",
		]);
		expect(link("Build", "Ontology Editor").permissions).toEqual([
			"ontology:edit",
		]);
	});

	function buildLinks(role: UserRole): string[] | undefined {
		const build = getNavigationLinks(role).find((g) => g.title === "Build");
		return build?.links.map((l) => (l.separator ? "---" : l.title));
	}

	it.each(["admin", "modeller"] as const)(
		"%s sees Build with Jobs, Metadata Editor and Ontology Editor",
		(role) => {
			expect(buildLinks(role)).toEqual([
				"Jobs",
				"---",
				"Metadata Editor",
				"Ontology Editor",
			]);
		},
	);

	it("dataLoader sees Build with only the Jobs link", () => {
		expect(buildLinks("dataLoader")).toEqual(["Jobs"]);
	});

	it.each(["analyst", "user"] as const)("%s does not see Build", (role) => {
		expect(buildLinks(role)).toBeUndefined();
	});
});

describe("AC3: dataLoader has neither metadata:edit nor ontology:edit, in the UI or the JWT", () => {
	it.each(["metadata:edit", "ontology:edit"])(
		"dataLoader lacks %s in RolePermissions and roleHasPermissions",
		(permission) => {
			expect(
				RolePermissions.dataLoader as readonly string[],
			).not.toContain(permission);
			expect(
				roleHasPermissions({
					role: "dataLoader",
					permissions: [permission as never],
				}),
			).toBe(false);
		},
	);

	it.each(["metadata:edit", "ontology:edit"])(
		"dataLoader lacks %s in the JWT permissions claim",
		(permission) => {
			expect(jwtGranted("dataLoader")).not.toContain(permission);
		},
	);

	it("dataLoader still has job:list in the UI and the JWT", () => {
		expect(
			roleHasPermissions({
				role: "dataLoader",
				permissions: ["job:list" as never],
			}),
		).toBe(true);
		expect(jwtGranted("dataLoader")).toContain("job:list");
	});

	it.each(["admin", "modeller"] as const)(
		"%s has metadata:edit and ontology:edit in the UI and the JWT",
		(role) => {
			expect(
				roleHasPermissions({
					role,
					permissions: [
						"metadata:edit" as never,
						"ontology:edit" as never,
					],
					requireAll: true,
				}),
			).toBe(true);
			expect(jwtGranted(role)).toEqual(
				expect.arrayContaining(["metadata:edit", "ontology:edit"]),
			);
		},
	);
});

// Walk up from this test file to the repo root, so the backend file is found from the working tree and from
// Stryker's sandbox under frontend/.stryker-tmp/.
const BACKEND_PERMISSIONS = path.join(
	"backend",
	"packages",
	"services",
	"src",
	"lang3s",
	"services",
	"common",
	"permissions.py",
);

function backendPermissionsFile(): string {
	let dir = path.dirname(fileURLToPath(import.meta.url));
	for (;;) {
		const candidate = path.join(dir, BACKEND_PERMISSIONS);
		if (existsSync(candidate)) return candidate;
		const parent = path.dirname(dir);
		if (parent === dir) {
			throw new Error(`could not find ${BACKEND_PERMISSIONS}`);
		}
		dir = parent;
	}
}

/** Removes `#` comments from Python source, leaving `#` inside single- or double-quoted strings alone. */
function stripPythonComments(source: string): string {
	return source.replace(
		/("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|#[^\n]*/g,
		(match, quoted: string | undefined) => quoted ?? "",
	);
}

function backendSource(): string {
	return stripPythonComments(readFileSync(backendPermissionsFile(), "utf8"));
}

// Review T2: either quote style, optional whitespace and an optional trailing comma.
const PERMISSION_ACTION_CALL =
	/PermissionAction\(\s*(["'])([^"'\n]+)\1\s*,\s*(["'])([^"'\n]+)\3\s*,?\s*\)/g;

/** Parses `PermissionAction("category", "action")` calls from Python source into `category:action` names. */
function parsePermissionActions(source: string): string[] {
	return [
		...stripPythonComments(source).matchAll(PERMISSION_ACTION_CALL),
	].map((m) => `${m[2]}:${m[4]}`);
}

/** Counts `PermissionAction(` call sites assigned with `=`, which excludes the class definition and annotations. */
function countPermissionActionCalls(source: string): number {
	return (stripPythonComments(source).match(/=\s*PermissionAction\(/g) ?? [])
		.length;
}

function backendPermissions(): string[] {
	return parsePermissionActions(backendSource());
}

describe("AC5: every permission the backend checks exists in the frontend definition", () => {
	it("finds the backend permission actions", () => {
		expect(backendPermissions().length).toBeGreaterThanOrEqual(20);
	});

	// Review T2: every `= PermissionAction(` call site must parse, so syntax the parser does not understand fails
	// loudly instead of silently dropping a permission from the comparison.
	it("parses exactly one action per PermissionAction call site", () => {
		const source = backendSource();
		expect(countPermissionActionCalls(source)).toBeGreaterThanOrEqual(20);
		expect(backendPermissions().length).toBe(
			countPermissionActionCalls(source),
		);
	});

	it("ignores PermissionAction calls inside # comments", () => {
		const source = [
			"class JobPermissions(PermissionCategory):",
			'    list = PermissionAction("job", "list")',
			'    # old = PermissionAction("jobs", "view")',
			'    get = PermissionAction("job", "get")  # was PermissionAction("jobs", "get")',
		].join("\n");
		expect(parsePermissionActions(source)).toEqual(["job:list", "job:get"]);
		expect(countPermissionActionCalls(source)).toBe(2);
	});

	it("keeps a # inside a quoted string", () => {
		expect(stripPythonComments('x = "a#b"  # note')).toBe('x = "a#b"  ');
		expect(stripPythonComments("y = 'c#d' # note")).toBe("y = 'c#d' ");
	});

	it("accepts single quotes, double quotes, mixed quotes and a trailing comma", () => {
		const source = [
			"    a = PermissionAction('job', 'list')",
			'    b = PermissionAction("job", "get",)',
			"    c = PermissionAction(\"apiKey\", 'update' , )",
			"    d = PermissionAction(",
			'        "user",',
			'        "set-role",',
			"    )",
		].join("\n");
		expect(parsePermissionActions(source)).toEqual([
			"job:list",
			"job:get",
			"apiKey:update",
			"user:set-role",
		]);
		expect(countPermissionActionCalls(source)).toBe(4);
	});

	it("does not count the class definition or type annotations as call sites", () => {
		const source = [
			"class PermissionAction:",
			"    category: str",
			"def check(action: PermissionAction) -> PermissionAction: ...",
			'    a = PermissionAction("job", "list")',
		].join("\n");
		expect(countPermissionActionCalls(source)).toBe(1);
		expect(parsePermissionActions(source)).toEqual(["job:list"]);
	});

	it("a call site the parser cannot read makes the counts differ", () => {
		const source = [
			'    a = PermissionAction("job", "list")',
			"    b = PermissionAction(category=JOB, value=LIST)",
		].join("\n");
		expect(parsePermissionActions(source).length).not.toBe(
			countPermissionActionCalls(source),
		);
	});

	it("every backend PermissionAction is a frontend permission", () => {
		const missing = backendPermissions().filter(
			(p) => !ALL_PERMISSIONS.includes(p),
		);
		expect(missing).toEqual([]);
	});

	// Story 059-analytics-rebuild-from-postgres AC7: the backend checks analytics:rebuild.
	// Story 062-reannotate-api: the backend checks document:reannotate.
	it.each([
		"user:impersonate-admins",
		"job:list",
		"job:get",
		"analytics:rebuild",
		"document:reannotate",
	])("the backend checks %s", (permission) => {
		expect(backendPermissions()).toContain(permission);
	});
});

describe("AC4 (review T3): the UI check is compared over every permission name either side uses", () => {
	it("the permission universe includes every RolePermissions entry and every JWT permission", () => {
		const universe = new Set(permissionUniverse());
		for (const role of UserRoles) {
			expect(
				RolePermissions[role].filter((p) => !universe.has(p)),
			).toEqual([]);
			expect(jwtGranted(role).filter((p) => !universe.has(p))).toEqual(
				[],
			);
		}
	});

	it("a name outside Permissions held by a role is compared", () => {
		const original = RolePermissions.analyst;
		RolePermissions.analyst = [...original, "report:export" as never];
		try {
			expect(permissionUniverse()).toContain("report:export");
			expect(uiGranted("analyst")).toContain("report:export");
			expect(sorted(uiGranted("analyst"))).not.toEqual(
				sorted(jwtGranted("analyst")),
			);
		} finally {
			RolePermissions.analyst = original;
		}
	});
});

// Review T1: a missing, unknown or prototype-key stored role resolves to "user" on both sides, the UI
// (`permissionsForRole` / `roleHasPermissions`) and the JWT (`getPermissionsForRole`).
const FALLBACK_ROLES = [
	null,
	undefined,
	"",
	"superuser",
	"constructor",
	"__proto__",
	"toString",
	"hasOwnProperty",
	"valueOf",
] as const;

describe("T1: a missing, unknown or prototype-key role falls back to user in the UI and the JWT", () => {
	it.each(FALLBACK_ROLES)(
		"permissionsForRole(%j) equals RolePermissions.user",
		(role) => {
			expect(permissionsForRole(role)).toEqual(RolePermissions.user);
		},
	);

	it.each(FALLBACK_ROLES)(
		"getPermissionsForRole(%j) is user.statements",
		(role) => {
			expect(getPermissionsForRole(role)).toBe(user.statements);
		},
	);

	it.each(FALLBACK_ROLES)(
		"%j: the UI grants exactly the flattened JWT permissions",
		(role) => {
			expect(sorted(uiGranted(role))).toEqual(sorted(jwtGranted(role)));
		},
	);

	it.each(FALLBACK_ROLES)(
		"%j: the UI fallback grants what user holds, not nothing",
		(role) => {
			const original = RolePermissions.user;
			RolePermissions.user = ["job:list"];
			try {
				expect(permissionsForRole(role)).toEqual(["job:list"]);
				expect(
					roleHasPermissions({ role, permissions: ["job:list"] }),
				).toBe(true);
				expect(
					roleHasPermissions({
						role,
						permissions: ["job:list"],
						requireAll: true,
					}),
				).toBe(true);
				expect(
					roleHasPermissions({ role, permissions: ["job:create"] }),
				).toBe(false);
			} finally {
				RolePermissions.user = original;
			}
		},
	);
});

// Review D2a: the better-auth admin plugin on the server and the admin client both take their roles from the one
// registry, `RoleObjects`, instead of each repeating a hand-written role map.
function readSource(relative: string): string {
	return readFileSync(
		fileURLToPath(new URL(relative, import.meta.url)),
		"utf8",
	);
}

const ROLE_CONFIG_SOURCES = [
	["auth.ts", "./auth.ts"],
	["auth-client.ts", "../features/auth/auth-client.ts"],
] as const;

describe("D2a: the server admin plugin and the admin client use RoleObjects as their roles", () => {
	it("the server admin plugin's roles are exactly the RoleObjects entries", () => {
		const plugins = (auth.options.plugins ?? []) as {
			id: string;
			options?: { roles?: Record<string, unknown> };
		}[];
		const adminPlugin = plugins.find((p) => p.id === "admin");
		expect(adminPlugin).toBeDefined();
		const roles = adminPlugin?.options?.roles ?? {};
		expect(sorted(Object.keys(roles))).toEqual(
			sorted(Object.keys(RoleObjects)),
		);
		for (const role of UserRoles) {
			expect(roles[role]).toBe(RoleObjects[role]);
		}
	});

	it.each(UserRoles)(
		"the admin client's checkRolePermission agrees with roleHasPermissions for %s",
		(role) => {
			for (const p of permissionUniverse()) {
				const [asset, action] = p.split(":");
				const clientGrants = authClient.admin.checkRolePermission({
					role,
					permissions: { [asset]: [action] } as never,
				});
				expect([p, clientGrants]).toEqual([
					p,
					roleHasPermissions({ role, permissions: [p as never] }),
				]);
			}
		},
	);

	it.each(ROLE_CONFIG_SOURCES)(
		"%s has no hand-written roles object literal",
		(_name, file) => {
			const source = readSource(file);
			expect(source).not.toMatch(
				/roles\s*:\s*\{[^}]*\b(?:admin|user|analyst|modeller|dataLoader)\s*[:,}]/,
			);
		},
	);

	it.each(ROLE_CONFIG_SOURCES)(
		"%s passes RoleObjects as roles",
		(_name, file) => {
			const source = readSource(file);
			expect(source).toMatch(/roles\s*:\s*(?:\{\s*\.\.\.)?RoleObjects\b/);
		},
	);
});

// Review T1 (human-approved): navigation is UI, so it uses the same fallback to "user".
describe("T1: getNavigationLinks falls back to user", () => {
	it.each(FALLBACK_ROLES)(
		"getNavigationLinks(%j) equals the user navigation and is not empty",
		(role) => {
			const asUser = getNavigationLinks("user");
			const result = getNavigationLinks(role as UserRole | undefined);
			expect(result).toEqual(asUser);
			expect(result).not.toEqual([]);
		},
	);
});
