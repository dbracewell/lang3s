import { describe, expect, it } from "vitest";
import { isConflictError } from "#lib/features/common/errors.ts";

// Story 063-reannotate-ui-action moved `isConflictError` to `features/common` so the documents feature can share it.
// Story 028-ontology-add-delete-concept, criterion 5 (a failed save shows an error toast, not a success toast).
// The generated client throws whatever the server sent: a parsed `ErrorDetail` object for JSON bodies, the raw
// text for non-JSON bodies (for example a proxy's "Internal Server Error"), or a `TypeError` for network failures.
// `isConflictError` must tell a 409 `ErrorDetail` apart from all of these without ever throwing, so the error
// toast handlers cannot crash on a string error (`"code" in "text"` throws a TypeError).

describe("isConflictError", () => {
	it.each([[{ code: 409 }], [{ code: 409, message: "x" }]])(
		"returns true for the 409 error detail %j",
		(error) => {
			expect(isConflictError(error)).toBe(true);
		},
	);

	const nonConflicts: [string, unknown][] = [
		["a 500 error detail", { code: 500 }],
		["a string code", { code: "409" }],
		["an empty object", {}],
		["null", null],
		["undefined", undefined],
		["a plain-text body", "Internal Server Error"],
		["the bare number 409", 409],
		["a network TypeError", new TypeError("Failed to fetch")],
	];

	it.each(nonConflicts)("returns false for %s", (_label, error) => {
		expect(isConflictError(error)).toBe(false);
	});

	it.each([
		[{ code: 409 }],
		[{ code: 409, message: "x" }],
		...nonConflicts.map(([, error]) => [error] as [unknown]),
	])("never throws for %j", (error) => {
		expect(() => isConflictError(error)).not.toThrow();
	});
});
