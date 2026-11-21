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
