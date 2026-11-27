import { afterEach, describe, expect, it, vi } from "vitest";
import * as stubs from "#lib/features/ontology/stubs.ts";

// Story 028-ontology-add-delete-concept, criterion 6: the add and delete stubs are removed from `stubs.ts`.
// The update stub stays until story 029-ontology-update-concept replaces it.

describe("ontology stubs (criterion 6)", () => {
	it("criterion 6: no longer exports the add concept stub", () => {
		expect(stubs).not.toHaveProperty("addOntologyEntryMutation");
	});

	it("criterion 6: no longer exports the delete concept stub", () => {
		expect(stubs).not.toHaveProperty("deleteOntologyEntryMutation");
	});

	it("criterion 6: still exports the update concept stub (removed by story 029)", () => {
		expect(typeof stubs.updateOntologyEntryMutation).toBe("function");
	});
});

describe("remaining ontology stubs", () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("updateOntologyEntryMutation().mutationFn resolves to the input body and warns", async () => {
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		const input = { body: { id: 7, color: "blue", mapping: ["x"] } };
		const result = await stubs
			.updateOntologyEntryMutation()
			.mutationFn(input);
		expect(result).toBe(input.body);
		expect(warn).toHaveBeenCalledWith(
			"[stub] updateOntologyEntryMutation called with:",
			input,
		);
	});

	it("jobsGetRunningCountQueryKey returns its exact shape", () => {
		expect(
			stubs.jobsGetRunningCountQueryKey({
				path: { job_type: "analytics" },
			}),
		).toEqual([
			{ _id: "jobsGetRunningCount", path: { job_type: "analytics" } },
		]);
	});

	it("jobsGetRunningCountOptions uses that key and its queryFn resolves to 0", async () => {
		const options = stubs.jobsGetRunningCountOptions({
			path: { job_type: "analytics" },
		});
		expect(options.queryKey).toEqual([
			{ _id: "jobsGetRunningCount", path: { job_type: "analytics" } },
		]);
		const queryFn = options.queryFn as () => Promise<number>;
		await expect(queryFn()).resolves.toBe(0);
	});

	it("updateAnalytics resolves to a started status and warns", async () => {
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		await expect(stubs.updateAnalytics()).resolves.toEqual({
			status: "started",
		});
		expect(warn).toHaveBeenCalledWith("[stub] updateAnalytics called");
	});
});
