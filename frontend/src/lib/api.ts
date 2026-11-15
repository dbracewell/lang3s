import { client } from "#lib/clients/core/client.gen.ts";
import { ApiClient } from "#lib/clients/core/sdk.gen.ts";
import { authClient } from "#lib/features/auth/auth-client.ts";
import { PUBLIC_BACKEND_URL } from "$app/env/public";

client.setConfig({
	baseUrl: PUBLIC_BACKEND_URL,
	throwOnError: true,
});

new ApiClient({ client });

client.interceptors.request.use(async (request) => {
	const { data } = await authClient.token();
	if (!data?.token) {
		console.warn(
			"No JWT token found. Request will be sent without Authorization header.",
		);
		return request;
	}
	request.headers.set("Authorization", `Bearer ${data.token}`);
	return request;
});

export { client };
