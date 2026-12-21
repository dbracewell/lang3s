import { describe, expect, it } from "vitest";
import { variables } from "./env.ts";

describe("src/env.ts runtime schema validation", () => {
	it("validates REDIS_HOST and EVENTS_CHANNEL default fallbacks and explicit values", () => {
		const validate = (
			name: "REDIS_HOST" | "EVENTS_CHANNEL",
			input: string | undefined,
		) => {
			const schema = variables[name].schema;
			expect(schema).toBeDefined();
			return schema!["~standard"].validate(input);
		};

		expect(validate("REDIS_HOST", undefined)).toEqual({
			value: "localhost",
		});
		expect(validate("REDIS_HOST", "")).toEqual({ value: "localhost" });
		expect(validate("REDIS_HOST", "redis.prod")).toEqual({
			value: "redis.prod",
		});

		expect(validate("EVENTS_CHANNEL", undefined)).toEqual({
			value: "lang3s-events",
		});
		expect(validate("EVENTS_CHANNEL", "")).toEqual({
			value: "lang3s-events",
		});
		expect(validate("EVENTS_CHANNEL", "custom-events")).toEqual({
			value: "custom-events",
		});
	});
});
