import { describe, expect, it } from "vitest";
import {
	isBadRequestError,
	isConflictError,
	isNotFoundError,
	isPayloadTooLargeError,
	isTooManyRequestsError,
} from "#lib/features/common/errors.ts";

// Story 063-reannotate-ui-action moved `isConflictError` to `features/common` so the documents feature can share it.
// Story 028-ontology-add-delete-concept, criterion 5 (a failed save shows an error toast, not a success toast).
// The generated client throws whatever the server sent: a parsed `ErrorDetail` object for JSON bodies, the raw
// text for non-JSON bodies (for example a proxy's "Internal Server Error"), or a `TypeError` for network failures.
// `isConflictError` must tell a 409 `ErrorDetail` apart from all of these without ever throwing, so the error
// toast handlers cannot crash on a string error (`"code" in "text"` throws a TypeError).
// Story 067-analytics-counts-page-ontology, criterion 5 (a 404 shows "No ontology node has that path.").
// Review-driven edge cases (Phase 5): D1 a shared `isNotFoundError` tells a 404 `ErrorDetail` apart from other
// codes, string codes, plain-text bodies, network `TypeError`s, null and undefined without ever throwing.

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

describe("isNotFoundError (story 067, review D1)", () => {
	it.each([
		[{ code: 404, detail: "Not Found" }],
		[{ code: 404, detail: "Ontology node not found" }],
		[{ code: 404 }],
	])("returns true for the 404 error detail %j", (error) => {
		expect(isNotFoundError(error)).toBe(true);
	});

	const nonNotFounds: [string, unknown][] = [
		["a 409 error detail", { code: 409 }],
		["a 500 error detail", { code: 500, detail: "Not Found" }],
		["a string code", { code: "404" }],
		["an empty object", {}],
		["null", null],
		["undefined", undefined],
		["a plain-text body", "Not Found"],
		["the bare number 404", 404],
		["a network TypeError", new TypeError("Failed to fetch")],
	];

	it.each(nonNotFounds)("returns false for %s", (_label, error) => {
		expect(isNotFoundError(error)).toBe(false);
	});

	it.each([
		[{ code: 404, detail: "Not Found" }],
		...nonNotFounds.map(([, error]) => [error] as [unknown]),
	])("never throws for %j", (error) => {
		expect(() => isNotFoundError(error)).not.toThrow();
	});
});

// Story 152-annotate-upload-ui, criterion 8: a 400, 413 or 429 from POST /job/annotate/upload shows a
// status-specific message. The same never-throw contract as `isConflictError` applies to each status check.
describe.each([
	["isBadRequestError", isBadRequestError, 400],
	["isPayloadTooLargeError", isPayloadTooLargeError, 413],
	["isTooManyRequestsError", isTooManyRequestsError, 429],
] as const)("%s (story 152, criterion 8)", (_name, check, code) => {
	it.each([
		[{ code }],
		[{ code, detail: "x" }],
		[{ code, detail: "<b>x</b>", reason: null }],
	])("returns true for the error detail %j", (error) => {
		expect(check(error)).toBe(true);
	});

	const others: [string, unknown][] = [
		...[400, 413, 429]
			.filter((other) => other !== code)
			.map((other): [string, unknown] => [
				`a ${other} error detail`,
				{ code: other },
			]),
		["a 409 error detail", { code: 409 }],
		["a 500 error detail", { code: 500, detail: String(code) }],
		["a neighbouring code", { code: code + 1 }],
		["a string code", { code: String(code) }],
		["an empty object", {}],
		["null", null],
		["undefined", undefined],
		["a plain-text body", "Request Entity Too Large"],
		["the bare number", code],
		["a network TypeError", new TypeError("Failed to fetch")],
	];

	it.each(others)("returns false for %s", (_label, error) => {
		expect(check(error)).toBe(false);
	});

	it.each([[{ code }], ...others.map(([, error]) => [error] as [unknown])])(
		"never throws for %j",
		(error) => {
			expect(() => check(error)).not.toThrow();
		},
	);
});
