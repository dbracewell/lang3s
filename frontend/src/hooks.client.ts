import { dev } from "$app/env";
import type { HandleClientError } from "@sveltejs/kit/hooks";

export const handleError: HandleClientError = ({ error }) => {
	console.error("[Client Error]", error);
	if (dev && error instanceof Error) {
		return {
			message: error.message,
			stack: error.stack,
		};
	}
	// Never leak internal error details in production; match hooks.server.ts.
	return { message: "Unexpected Error" };
};
