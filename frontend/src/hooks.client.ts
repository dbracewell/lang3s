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
	return {
		message: error instanceof Error ? error.message : "Unexpected Error",
	};
};
