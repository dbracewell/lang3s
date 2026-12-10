import {
	parseUserSort,
	sortDirectionSchema,
	userSortBySchema,
} from "#lib/features/auth/schemas.ts";
import { describe, expect, it } from "vitest";

// Story 097-users-table-sorting: the users table sorts by one of four columns, ascending or descending.
//   criterion 2: sortBy is name, email, role or createdAt; sortDirection is asc or desc.
//   criterion 3: any other value fails validation.
//   criterion 4: the page reads the sort from the `sort` and `dir` search params; a missing or invalid value
//                falls back (each one on its own) to createdAt and desc.

describe("userSortBySchema", () => {
	it.each(["name", "email", "role", "createdAt"])("accepts %s", (value) => {
		expect(userSortBySchema.safeParse(value).success).toBe(true);
	});

	it.each([
		"banned",
		"password",
		"id",
		"updatedAt",
		"",
		"Name",
		"created_at",
		1,
		null,
		undefined,
	])("rejects %j", (value) => {
		expect(userSortBySchema.safeParse(value).success).toBe(false);
	});
});

describe("sortDirectionSchema", () => {
	it.each(["asc", "desc"])("accepts %s", (value) => {
		expect(sortDirectionSchema.safeParse(value).success).toBe(true);
	});

	it.each(["ASC", "Desc", "up", "down", "ascending", "", 1, null, undefined])(
		"rejects %j",
		(value) => {
			expect(sortDirectionSchema.safeParse(value).success).toBe(false);
		},
	);
});

describe("parseUserSort (criterion 4)", () => {
	const parse = (search: string) =>
		parseUserSort(new URLSearchParams(search));

	it("defaults to createdAt desc without sort params", () => {
		expect(parse("")).toEqual({
			sortBy: "createdAt",
			sortDirection: "desc",
		});
		expect(parse("offset=20&keep=me")).toEqual({
			sortBy: "createdAt",
			sortDirection: "desc",
		});
	});

	it.each([
		["sort=name&dir=asc", "name", "asc"],
		["sort=email&dir=desc", "email", "desc"],
		["sort=role&dir=asc", "role", "asc"],
		["sort=createdAt&dir=asc", "createdAt", "asc"],
		["offset=40&sort=email&dir=asc", "email", "asc"],
	])("passes valid ?%s through", (search, sortBy, sortDirection) => {
		expect(parse(search)).toEqual({ sortBy, sortDirection });
	});

	it.each([
		["sort=password&dir=sideways", "createdAt", "desc"],
		["sort=banned", "createdAt", "desc"],
		["sort=&dir=", "createdAt", "desc"],
		["sort=Name&dir=asc", "createdAt", "asc"],
		["sort=password&dir=asc", "createdAt", "asc"],
		["dir=asc", "createdAt", "asc"],
		["sort=name&dir=sideways", "name", "desc"],
		["sort=name&dir=ASC", "name", "desc"],
		["sort=role", "role", "desc"],
	])("?%s falls back per param to %s %s", (search, sortBy, sortDirection) => {
		expect(parse(search)).toEqual({ sortBy, sortDirection });
	});
});
