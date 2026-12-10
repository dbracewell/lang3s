import { UserRoles } from "#lib/features/auth/permissions.ts";
import z from "zod";

export const UserSchema = z.object({
	id: z.string(),
	name: z.string(),
	email: z.email(),
	role: z.enum(["admin", "user", "analyst", "modeller", "dataLoader"]),
	createdAt: z.date(),
	updatedAt: z.date(),
});

// Keep in sync with `emailAndPassword` limits in #lib/server/auth.ts.
const passwordSchema = z.string().min(8).max(128);

export const userLoginSchema = z.object({
	email: z.email(),
	password: passwordSchema,
});

export const installSchema = z.object({
	email: z.email(),
	password: passwordSchema,
	name: z.string().min(1),
	passphrase: z.string().min(1),
});

export const createUserSchema = z.object({
	email: z.email(),
	password: passwordSchema,
	name: z.string().min(1),
	role: z.enum(UserRoles),
});

export const userSortBySchema = z.enum(["name", "email", "role", "createdAt"]);
export type UserSortBy = z.infer<typeof userSortBySchema>;

export const sortDirectionSchema = z.enum(["asc", "desc"]);
export type SortDirection = z.infer<typeof sortDirectionSchema>;

/** Reads the users-table sort from the `sort` and `dir` search params; each falls back on its own to createdAt / desc. */
export function parseUserSort(searchParams: Pick<URLSearchParams, "get">): {
	sortBy: UserSortBy;
	sortDirection: SortDirection;
} {
	return {
		sortBy:
			userSortBySchema.safeParse(searchParams.get("sort")).data ??
			"createdAt",
		sortDirection:
			sortDirectionSchema.safeParse(searchParams.get("dir")).data ??
			"desc",
	};
}
