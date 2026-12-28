import type { Auth } from "#lib/server/auth.ts";

// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
	namespace App {
		interface Locals {
			user?: Auth["$Infer"]["Session"]["user"];
			session?: Auth["$Infer"]["Session"]["session"];
		}

		interface Error {
			message: string;
			stack?: string;
		}
		// interface PageData {}
		// interface PageState {}
		// interface Platform {}
	}
}

export {};
