import { installSchema } from "#lib/features/auth/schemas.ts";
import { auth, currentOrigin, hasUsers } from "#lib/server/auth.ts";
import { ADMIN_PASSPHRASE } from "$app/env/private";
import { createHash, timingSafeEqual } from "node:crypto";

export type InstallResult =
	{ ok: true } | { ok: false; field?: "passphrase"; message: string };

const INSTALL_FAILED = "Install failed. Check the details and try again.";

let installLock: Promise<void> = Promise.resolve();

async function withInstallLock<T>(fn: () => Promise<T>): Promise<T> {
	const previous = installLock;
	let release!: () => void;
	installLock = new Promise<void>((resolve) => {
		release = resolve;
	});
	await previous;
	try {
		return await fn();
	} finally {
		release();
	}
}

function verifyPassphrase(
	input: string,
	expected: string | undefined,
): boolean {
	if (!expected) return false;
	// Compare fixed-length digests so the comparison does not leak the passphrase length.
	const a = createHash("sha256").update(input).digest();
	const b = createHash("sha256").update(expected).digest();
	return timingSafeEqual(a, b);
}

/**
 * Removes the user install created, with its accounts and sessions. Only called inside the install lock after
 * `hasUsers()` was false, so the user with this email can only be the one this install created. Deletes by id
 * when `createUser` returned one; otherwise looks the user up by email, in case `createUser` wrote a row and
 * then threw.
 */
async function removeInstalledUser(
	email: string,
	userId: string | undefined,
): Promise<void> {
	const { internalAdapter } = await auth.$context;
	if (userId) {
		await internalAdapter.deleteUser(userId);
		return;
	}
	const found = await internalAdapter.findUserByEmail(email);
	if (found) await internalAdapter.deleteUser(found.user.id);
}

/** Creates the first admin account and signs it in. Safe to retry after a failure. */
export async function installAdmin(input: {
	email: string;
	password: string;
	name: string;
	passphrase: string;
}): Promise<InstallResult> {
	if (!verifyPassphrase(input.passphrase, ADMIN_PASSPHRASE)) {
		return {
			ok: false,
			field: "passphrase",
			message: "Invalid admin passphrase",
		};
	}

	return withInstallLock(async (): Promise<InstallResult> => {
		if (hasUsers()) {
			return { ok: false, message: "Already installed" };
		}

		const parsed = installSchema.safeParse(input);
		if (!parsed.success) {
			return { ok: false, message: INSTALL_FAILED };
		}
		const { email, password, name } = parsed.data;

		let userId: string | undefined;
		try {
			const created = await auth.api.createUser({
				body: { email, password, name, role: "admin" },
			});
			userId = created.user.id;
			// sveltekitCookies sets the session cookie on the current request event.
			await auth.api.signInEmail({
				body: { email, password, callbackURL: currentOrigin() },
			});
			return { ok: true };
		} catch (err) {
			console.error("Install failed", err);
			try {
				await removeInstalledUser(email, userId);
			} catch (cleanupErr) {
				console.error("Install cleanup failed", cleanupErr);
			}
			return { ok: false, message: INSTALL_FAILED };
		}
	});
}
