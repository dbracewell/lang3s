import {
	type Permission,
	type UserRole,
	UserRoles,
} from "#lib/features/auth/permissions.ts";
import {
	NAVIGATION_LINKS,
	type NavigationGroup,
} from "#lib/features/common/navigation.ts";
import { isRedirect } from "@sveltejs/kit";
import { describe, expect, it } from "vitest";
import { load } from "./+layout.server.ts";

// Story 021-api-key-permission-enforcement, review D5 (human-approved): the (main) layout maps the signed-in
// user's stored role to its permissions through the safe `permissionsForRole` lookup, so an untrusted role such as
// "__proto__" or "constructor" yields no permissions instead of an Object.prototype value or a function. Story 024
// review T1: such a role, and a missing or unknown one, falls back to "user" for permissions and navigation.
//
// This file must not import src/lib/server at runtime (dependency-cruiser `no-server-code-in-client`), so the
// expected values are written out here. role-permissions.test.ts pins the same table.

type LoadEvent = Parameters<typeof load>[0];
type LayoutData = {
	user: unknown;
	permissions: unknown;
	navigation: unknown;
};

// Story 024-single-role-permissions: the table is the flattened better-auth role statements (the JWT names), with
// no UI-only names, and dataLoader has neither metadata:edit nor ontology:edit. Order is not pinned, only the set.
const PROJECT_ALL: Permission[] = [
	"project:create",
	"project:share",
	"project:update",
	"project:delete",
];
const API_KEY_ALL: Permission[] = [
	"apiKey:create",
	"apiKey:update",
	"apiKey:delete",
];
const JOB_ALL: Permission[] = [
	"job:list",
	"job:get",
	"job:delete",
	"job:create",
];

const EXPECTED_PERMISSIONS: Record<UserRole, Permission[]> = {
	admin: [
		...PROJECT_ALL,
		...API_KEY_ALL,
		...JOB_ALL,
		"metadata:edit",
		"ontology:edit",
		"analytics:rebuild",
		"kb:rebuild",
		"document:reannotate",
		"document:delete-all",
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
	],
	user: [],
	analyst: [...PROJECT_ALL],
	modeller: [
		...PROJECT_ALL,
		...API_KEY_ALL,
		...JOB_ALL,
		"metadata:edit",
		"ontology:edit",
		"document:reannotate",
	],
	dataLoader: [
		...PROJECT_ALL,
		...API_KEY_ALL,
		...JOB_ALL,
		"document:reannotate",
	],
};

function userWithRole(role: unknown) {
	return {
		id: "u1",
		name: "Test",
		email: "test@example.com",
		role,
	};
}

async function runLoad(locals: Record<string, unknown>): Promise<LayoutData> {
	return (await load({ locals } as unknown as LoadEvent)) as LayoutData;
}

function groupTitles(navigation: unknown): string[] {
	return (navigation as NavigationGroup[]).map((group) => group.title);
}

describe("(main) layout load", () => {
	it("redirects to /auth with 302 when no user is signed in", async () => {
		let caught: unknown;
		try {
			await runLoad({ user: undefined });
		} catch (error) {
			caught = error;
		}
		expect(isRedirect(caught)).toBe(true);
		expect(caught).toMatchObject({ status: 302, location: "/auth" });
	});

	it.each(UserRoles)(
		"returns the permissions of the %s role",
		async (role) => {
			const data = await runLoad({ user: userWithRole(role) });
			expect(Array.isArray(data.permissions)).toBe(true);
			expect([...(data.permissions as string[])].sort()).toEqual(
				[...EXPECTED_PERMISSIONS[role]].sort(),
			);
		},
	);

	it("shows every navigation group to an admin", async () => {
		const data = await runLoad({ user: userWithRole("admin") });
		expect(groupTitles(data.navigation)).toEqual(
			NAVIGATION_LINKS.map((group) => group.title),
		);
	});

	it("hides permission-gated navigation groups from a plain user", async () => {
		const data = await runLoad({ user: userWithRole("user") });
		expect(groupTitles(data.navigation)).toEqual(
			NAVIGATION_LINKS.filter((group) => group.permissions == null).map(
				(group) => group.title,
			),
		);
	});

	it("passes the user through unchanged", async () => {
		const user = userWithRole("modeller");
		const data = await runLoad({ user });
		expect(data.user).toBe(user);
	});

	async function loadWithoutThrowing(role: unknown): Promise<LayoutData> {
		let data: LayoutData | undefined;
		let error: unknown;
		try {
			data = await runLoad({ user: userWithRole(role) });
		} catch (e) {
			error = e;
		}
		expect(error).toBeUndefined();
		expect(Array.isArray(data?.permissions)).toBe(true);
		expect(data?.permissions).toEqual(EXPECTED_PERMISSIONS.user);
		expect(data?.permissions).not.toBe(Object.prototype);
		expect(typeof data?.permissions).not.toBe("function");
		return data as LayoutData;
	}

	// Story 024 review T1 (human-approved): a missing, unknown or prototype-key stored role falls back to "user" on
	// the UI side, navigation included, so it gets exactly what a signed-in user with role "user" gets.
	it.each([
		null,
		undefined,
		"",
		"superuser",
		"constructor",
		"__proto__",
		"toString",
		"hasOwnProperty",
		"valueOf",
	])(
		"gives the stored role %j the same permissions and navigation as user",
		async (role) => {
			const data = await loadWithoutThrowing(role);
			const asUser = await runLoad({ user: userWithRole("user") });
			expect(data.permissions).toEqual(asUser.permissions);
			expect(Array.isArray(data.navigation)).toBe(true);
			expect(data.navigation).toEqual(asUser.navigation);
			expect(data.navigation).not.toEqual([]);
		},
	);
});
