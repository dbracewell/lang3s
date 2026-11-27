import type { OntologyProperty } from "#lib/clients/core/types.gen.ts";
import { queryOptions } from "@tanstack/svelte-query";

// TODO: Replace these stubs with generated SDK functions once the corresponding backend endpoints are added.

export type UpdateOntologyEntryInput = {
	body: {
		id: number;
		color?: string;
		properties?: Record<string, OntologyProperty>;
		mapping?: string[];
	};
};

export const updateOntologyEntryMutation = (options?: { client?: unknown }) => {
	void options;
	return {
		mutationFn: async (input: UpdateOntologyEntryInput) => {
			console.warn(
				"[stub] updateOntologyEntryMutation called with:",
				input,
			);
			return input.body;
		},
	};
};

export const jobsGetRunningCountQueryKey = (options: {
	path: { job_type: string };
}) => [{ _id: "jobsGetRunningCount", path: options.path }] as const;

export const jobsGetRunningCountOptions = (options: {
	client?: unknown;
	path: { job_type: string };
}) =>
	queryOptions({
		queryKey: jobsGetRunningCountQueryKey({ path: options.path }),
		queryFn: async () => 0,
	});

export const updateAnalytics = async () => {
	console.warn("[stub] updateAnalytics called");
	return { status: "started" };
};
