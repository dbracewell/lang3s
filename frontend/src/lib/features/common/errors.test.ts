import { describe, expect, it } from "vitest";
import {
	isBadRequestError,
	isConflictError,
	isNotFoundError,
	isPayloadTooLargeError,
	isServiceUnavailableError,
	isTooManyRequestsError,
	isUnprocessableError,
} from "#lib/features/common/errors.ts";

const STATUS_CHECKS = [
	["isBadRequestError", isBadRequestError, 400],
	["isNotFoundError", isNotFoundError, 404],
	["isConflictError", isConflictError, 409],
	["isPayloadTooLargeError", isPayloadTooLargeError, 413],
	["isUnprocessableError", isUnprocessableError, 422],
	["isTooManyRequestsError", isTooManyRequestsError, 429],
	["isServiceUnavailableError", isServiceUnavailableError, 503],
] as const;

describe.each(STATUS_CHECKS)("%s", (_name, check, code) => {
	it.each([
		[{ code }],
		[{ code, detail: "x" }],
		[{ code, detail: "<b>x</b>", reason: null }],
	])("returns true for the error detail %j", (error) => {
		expect(check(error)).toBe(true);
	});

	const others: [string, unknown][] = [
		...[400, 404, 409, 413, 422, 429, 503]
			.filter((other) => other !== code)
			.map((other): [string, unknown] => [
				`a ${other} error detail`,
				{ code: other },
			]),
		["a 500 error detail", { code: 500, detail: String(code) }],
		["a neighbouring code", { code: code + 1 }],
		["a string code", { code: String(code) }],
		["an empty object", {}],
		["null", null],
		["undefined", undefined],
		["a plain-text body", "Internal Server Error"],
		["the bare number", code],
		["a network TypeError", new TypeError("Failed to fetch")],
	];

	it.each(others)(
		"returns false without throwing for %s",
		(_label, error) => {
			expect(check(error)).toBe(false);
		},
	);
});
