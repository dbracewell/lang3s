import { authClient } from "#lib/features/auth/auth-client.ts";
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
import { NAVIGATION_LINKS } from "#lib/features/common/navigation.ts";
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

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-role-parity-"));
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ALLOWED_ORIGINS: undefined,
		JWT_ISSUER: undefined,
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		ADDRESS_HEADER: undefined,
	};
});

vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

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
const ROLE_OBJECTS = { admin, user, analyst, modeller, dataLoader } as const;

function permissionUniverse(): string[] {
	const universe = new Set<string>(ALL_PERMISSIONS);
	for (const role of UserRoles) {
		for (const p of RolePermissions[role]) universe.add(p);
		for (const p of flatten(getPermissionsForRole(role))) universe.add(p);
	}
	return [...universe];
}

function uiGranted(role: string | null | undefined): string[] {
	return permissionUniverse().filter((p) =>
		roleHasPermissions({ role, permissions: [p as never] }),
	);
}

function jwtGranted(role: string | null | undefined): string[] {
	return flatten(getPermissionsForRole(role));
}

describe("UI and JWT permission parity", () => {
	it("Permissions is the flattened access-control statements without duplicates", () => {
		expect([...ALL_PERMISSIONS]).toEqual(
			flatten(ac.statements as Record<string, readonly string[]>),
		);
		expect(new Set(ALL_PERMISSIONS).size).toBe(ALL_PERMISSIONS.length);
	});

	it.each(UserRoles)(
		"%s: RolePermissions, roleHasPermissions, and JWT statements agree",
		(role) => {
			const statements = ROLE_OBJECTS[role].statements as Record<
				string,
				readonly string[]
			>;
			expect(getPermissionsForRole(role)).toBe(statements);
			expect(sorted(RolePermissions[role])).toEqual(
				sorted(jwtGranted(role)),
			);
			expect(sorted(uiGranted(role))).toEqual(sorted(jwtGranted(role)));
			expect(new Set(RolePermissions[role]).size).toBe(
				RolePermissions[role].length,
			);
		},
	);

	it("server admin plugin and admin client agree with RoleObjects and roleHasPermissions", () => {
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
		}
	});
});

describe("navigation permissions and role visibility", () => {
	it("every permission referenced in NAVIGATION_LINKS is a known permission", () => {
		const found: string[] = [];
		for (const group of NAVIGATION_LINKS) {
			found.push(...(group.permissions ?? []));
			for (const link of group.links) {
				if (!link.separator) found.push(...(link.permissions ?? []));
			}
		}
		expect(found.length).toBeGreaterThan(0);
		expect(found.filter((p) => !ALL_PERMISSIONS.includes(p))).toEqual([]);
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

function stripPythonComments(source: string): string {
	return source.replace(
		/("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|#[^\n]*/g,
		(match, quoted: string | undefined) => quoted ?? "",
	);
}

const PERMISSION_ACTION_CALL =
	/PermissionAction\(\s*(["'])([^"'\n]+)\1\s*,\s*(["'])([^"'\n]+)\3\s*,?\s*\)/g;

describe("backend/frontend permission parity", () => {
	it("every backend PermissionAction parses cleanly and exists in frontend Permissions", () => {
		const source = stripPythonComments(
			readFileSync(backendPermissionsFile(), "utf8"),
		);
		const actions = [...source.matchAll(PERMISSION_ACTION_CALL)].map(
			(m) => `${m[2]}:${m[4]}`,
		);
		const callSites = (source.match(/=\s*PermissionAction\(/g) ?? [])
			.length;
		expect(actions.length).toBeGreaterThanOrEqual(20);
		expect(actions.length).toBe(callSites);
		expect(actions.filter((p) => !ALL_PERMISSIONS.includes(p))).toEqual([]);
	});
});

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

describe("fallback role parity", () => {
	it.each(FALLBACK_ROLES)(
		"%j falls back to user across UI, JWT, and navigation",
		(role) => {
			expect(permissionsForRole(role)).toEqual(RolePermissions.user);
			expect(getPermissionsForRole(role)).toBe(user.statements);
			expect(sorted(uiGranted(role))).toEqual(sorted(jwtGranted(role)));
			expect(getNavigationLinks(role as UserRole | undefined)).toEqual(
				getNavigationLinks("user"),
			);
		},
	);
});
