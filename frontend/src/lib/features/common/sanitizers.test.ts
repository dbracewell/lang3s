import { describe, expect, it } from "vitest";
import {
	sanitizeOffsetParam,
	sanitizeText,
} from "#lib/features/common/sanitizers.ts";

describe("sanitizeOffsetParam", () => {
	it("returns 0 for null, negative, or non-numeric values", () => {
		expect(sanitizeOffsetParam(null)).toBe(0);
		expect(sanitizeOffsetParam("")).toBe(0);
		expect(sanitizeOffsetParam("-5")).toBe(0);
		expect(sanitizeOffsetParam("abc")).toBe(0);
	});

	it("returns parsed non-negative integer offsets", () => {
		expect(sanitizeOffsetParam("0")).toBe(0);
		expect(sanitizeOffsetParam("40")).toBe(40);
	});
});

describe("sanitizeText", () => {
	it("preserves normal sentence text, whitespace, and punctuation", () => {
		expect(sanitizeText("Alice met Bob in Paris.\nNext\tline.")).toBe(
			"Alice met Bob in Paris.\nNext\tline.",
		);
	});

	it("strips ASCII control characters except tab, newline, and carriage return", () => {
		expect(sanitizeText("Hello\u0000\u0007\u001bworld\u007f!")).toBe(
			"Helloworld!",
		);
	});

	it("strips bidirectional override characters that can spoof text", () => {
		expect(sanitizeText("safe\u202Eevil\u202Ctext")).toBe("safeeviltext");
	});

	it("keeps angle brackets as inert plain text (never HTML-interpreted)", () => {
		const raw = '<script>alert("xss")</script> & <b>bold</b>';
		expect(sanitizeText(raw)).toBe(raw);
	});
});
