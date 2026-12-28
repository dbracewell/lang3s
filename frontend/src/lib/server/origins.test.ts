import {
	checkOriginSettings,
	parseAllowedOrigins,
} from "#lib/server/origins.ts";
import { describe, expect, it } from "vitest";

// Story 181-multi-host-auth: the settings that name the addresses Lang3s is reached at.

const FALLBACK = "http://localhost:5173";

describe("parseAllowedOrigins (criteria 1, 8)", () => {
	it.each([undefined, "", "   "])("falls back to ORIGIN for %j", (value) => {
		expect(parseAllowedOrigins(value, FALLBACK)).toEqual([FALLBACK]);
	});

	it.each([
		[
			"several origins, in order and without surrounding whitespace",
			" http://localhost , http://192.168.1.20:8080,https://lang3s.example.com ",
			[
				"http://localhost",
				"http://192.168.1.20:8080",
				"https://lang3s.example.com",
			],
		],
		[
			"the form browsers send: lowercase, without a default port",
			"HTTPS://Lang3s.Example.com:443,http://localhost:80",
			["https://lang3s.example.com", "http://localhost"],
		],
		[
			"each origin once",
			"http://b.example,http://a.example,http://b.example:80",
			["http://b.example", "http://a.example"],
		],
		[
			"an origin without its trailing slash",
			"http://localhost/",
			["http://localhost"],
		],
		[
			"no origin for an empty entry",
			"http://localhost,",
			["http://localhost"],
		],
	])("returns %s", (_label, value, expected) => {
		expect(parseAllowedOrigins(value, FALLBACK)).toEqual(expected);
	});

	it.each([
		"lang3s.example.com",
		"localhost:3000",
		"ftp://lang3s.example.com",
		"https://lang3s.example.com/app",
		"https://lang3s.example.com?a=b",
		"https://lang3s.example.com#a",
		"https://user:pass@lang3s.example.com",
		"https://*.example.com",
		"*",
	])("rejects %s, naming ALLOWED_ORIGINS", (entry) => {
		expect(() =>
			parseAllowedOrigins(`http://localhost,${entry}`, FALLBACK),
		).toThrow(/ALLOWED_ORIGINS/);
	});
});

describe("checkOriginSettings (criteria 6, 8)", () => {
	const allowedOrigins = "http://localhost,https://lang3s.example.com";
	const protocolHeader = "x-forwarded-proto";

	it.each([
		["only ORIGIN", { origin: FALLBACK }],
		["an empty ALLOWED_ORIGINS", { origin: FALLBACK, allowedOrigins: "" }],
		["a proxy", { allowedOrigins, protocolHeader }],
		[
			"a proxy and an empty ORIGIN",
			{ allowedOrigins, protocolHeader, origin: "" },
		],
	])("accepts %s", (_label, settings) => {
		expect(() => checkOriginSettings(settings)).not.toThrow();
	});

	it.each([
		[
			"ORIGIN",
			"is also set",
			{ allowedOrigins, protocolHeader, origin: FALLBACK },
		],
		["ORIGIN", "and ALLOWED_ORIGINS are missing", {}],
		["PROTOCOL_HEADER", "is missing", { allowedOrigins }],
		["PROTOCOL_HEADER", "is empty", { allowedOrigins, protocolHeader: "" }],
	])("names %s when it %s", (name, _label, settings) => {
		expect(() => checkOriginSettings(settings)).toThrow(
			new RegExp(`\\b${name}\\b`),
		);
	});
});
