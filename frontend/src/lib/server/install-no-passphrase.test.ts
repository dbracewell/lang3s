import { installAdmin } from "#lib/server/install.ts";
import { afterEach, describe, expect, it, vi } from "vitest";

// `installAdmin` when the operator has not set ADMIN_PASSPHRASE: install must stay locked, even for an empty
// input passphrase (an empty buffer compares equal to an empty buffer).

const mocks = vi.hoisted(() => ({
	createUser: vi.fn(),
	signInEmail: vi.fn(),
	hasUsers: vi.fn(() => false),
}));

vi.mock("$app/env/private", () => ({
	ORIGIN: "http://localhost:5173",
	ADMIN_PASSPHRASE: "",
}));

vi.mock("#lib/server/auth.ts", () => ({
	auth: {
		api: { createUser: mocks.createUser, signInEmail: mocks.signInEmail },
	},
	hasUsers: mocks.hasUsers,
}));

const PASSPHRASE_ERROR = {
	ok: false,
	field: "passphrase",
	message: "Invalid admin passphrase",
};

afterEach(() => {
	vi.clearAllMocks();
});

describe("install with no ADMIN_PASSPHRASE configured", () => {
	it.each([
		["an empty passphrase", ""],
		["a non-empty passphrase", "anything"],
	])(
		"returns the passphrase field error for %s and creates no user",
		async (_label, passphrase) => {
			const result = await installAdmin({
				name: "Admin",
				email: "admin@example.com",
				password: "admin-password-123",
				passphrase,
			});

			expect(result).toEqual(PASSPHRASE_ERROR);
			expect(mocks.createUser).not.toHaveBeenCalled();
			expect(mocks.signInEmail).not.toHaveBeenCalled();
			expect(mocks.hasUsers).not.toHaveBeenCalled();
		},
	);
});
