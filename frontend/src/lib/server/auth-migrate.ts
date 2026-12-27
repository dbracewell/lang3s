import { auth } from "#lib/server/auth.ts";
import { getMigrations } from "better-auth/db/migration";

/** Creates the tables and columns the auth database lacks. Existing rows are kept. */
export async function migrateAuthDatabase(): Promise<void> {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
}
