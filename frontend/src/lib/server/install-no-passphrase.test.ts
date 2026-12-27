import { installAdmin } from "#lib/server/install.ts";
import { afterEach, describe, expect, it, vi } from "vitest";

// `installAdmin` when the operator has not set ADMIN_PASSPHRASE: install must stay locked, even for an empty
// input passphrase (an empty buffer compares equal to an empty buffer).

const mocks = vi.hoisted(() => ({
	configured: undefined as string | undefined,
	createUser: vi.fn(),
	signInEmail: vi.fn(),
	hasUsers: vi.fn(() => false),
}));

vi.mock("$app/env/private", () => ({
	ORIGIN: "http://localhost:5173",
	get ADMIN_PASSPHRASE() {
		return mocks.configured;
	},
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
		["unset", undefined, "an empty passphrase", ""],
		["unset", undefined, "a non-empty passphrase", "anything"],
		["empty", "", "an empty passphrase", ""],
		["empty", "", "a non-empty passphrase", "anything"],
	])(
		"when it is %s (%j), returns the passphrase field error for %s and creates no user",
		async (_state, configured, _label, passphrase) => {
			mocks.configured = configured;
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
