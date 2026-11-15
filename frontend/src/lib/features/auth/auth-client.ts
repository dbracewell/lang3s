import {
	ac,
	admin,
	analyst,
	dataLoader,
	modeller,
	user,
} from "#lib/features/auth/permissions.ts";
import { apiKeyClient } from "@better-auth/api-key/client";
import {
	adminClient,
	inferAdditionalFields,
	jwtClient,
	usernameClient,
} from "better-auth/client/plugins";
import { createAuthClient } from "better-auth/svelte"; // make sure to import from better-auth/svelte
export const authClient = createAuthClient({
	plugins: [
		inferAdditionalFields(),
		jwtClient(),
		usernameClient(),
		apiKeyClient(),
		adminClient({
			ac: ac,
			roles: {
				admin: admin,
				user: user,
				analyst: analyst,
				modeller: modeller,
				dataLoader: dataLoader,
			},
		}),
	],
});
