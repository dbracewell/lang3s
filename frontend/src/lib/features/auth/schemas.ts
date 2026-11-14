import z from "zod";

export const UserSchema = z.object({
	id: z.string(),
	name: z.string(),
	email: z.email(),
	role: z.enum(["admin", "user", "analyst", "modeller", "dataLoader"]),
	createdAt: z.date(),
	updatedAt: z.date(),
});
