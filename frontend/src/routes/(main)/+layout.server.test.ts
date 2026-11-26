import {
	type Permission,
	Permissions,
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
// "__proto__" or "constructor" yields no permissions instead of an Object.prototype value or a function.
//
// This file must not import src/lib/server at runtime (dependency-cruiser `no-server-code-in-client`), so the
// expected values are written out here. role-permissions.test.ts pins the same table.

type LoadEvent = Parameters<typeof load>[0];
type LayoutData = {
	user: unknown;
	permissions: unknown;
	navigation: unknown;
};

const EXPECTED_PERMISSIONS: Record<UserRole, Permission[]> = {
	admin: [...Permissions],
	user: ["project:view"],
	analyst: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
	],
	modeller: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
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
	],
	dataLoader: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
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
			expect(data.permissions).toEqual(EXPECTED_PERMISSIONS[role]);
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
		expect(data?.permissions).toEqual([]);
		expect(data?.permissions).not.toBe(Object.prototype);
		expect(typeof data?.permissions).not.toBe("function");
		return data as LayoutData;
	}

	it.each([null, "", undefined])(
		"returns no permissions and no navigation for the stored role %j",
		async (role) => {
			const data = await loadWithoutThrowing(role);
			expect(data.navigation).toEqual([]);
		},
	);

	// A non-empty unknown role still sees the navigation groups that need no permission; a prototype-key role must
	// get exactly what an ordinary unknown role such as "superuser" gets.
	it.each(["constructor", "__proto__", "toString", "superuser"])(
		"returns no permissions and unknown-role navigation for the stored role %s",
		async (role) => {
			const data = await loadWithoutThrowing(role);
			const unknown = await runLoad({ user: userWithRole("superuser") });
			expect(Array.isArray(data.navigation)).toBe(true);
			expect(data.navigation).toEqual(unknown.navigation);
			expect(groupTitles(data.navigation)).toEqual(
				NAVIGATION_LINKS.filter(
					(group) => group.permissions == null,
				).map((group) => group.title),
			);
		},
	);
});
