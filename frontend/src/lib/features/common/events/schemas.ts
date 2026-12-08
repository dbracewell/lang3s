import { zJobStatus, zJobType } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";
import type { EventType } from "./types.ts";

export const EventMessageSchema = z.object({
	type: z.string(),
	userId: z.string().optional(),
	payload: z.unknown(),
});

export type EventMessage = z.infer<typeof EventMessageSchema>;

export const EventPayloadSchemas = {
	"chat-session:update": z.object({
		session_id: z.string(),
		title: z.string().nullable(),
		project_id: z.string().nullable(),
	}),
	"connection:status": z.object({ status: z.boolean() }),
	"chat-session:scroll": z.object({
		session_id: z.string(),
		canScroll: z.boolean(),
		scrollToBottom: z.boolean(),
	}),
	"job:update": z.object({
		id: z.number().int(),
		name: z.string(),
		status: zJobStatus,
		type_: zJobType,
		user_id: z.string(),
		total: z.number().int(),
		completed: z.number().int(),
		failed: z.number().int(),
		created_at: z.string(),
		started_at: z.string().nullish(),
		completed_at: z.string().nullish(),
		metadata_json: z.record(z.string(), z.unknown()).optional(),
		deleting: z.boolean().optional(),
	}),
	"agent:update": z.unknown(),
	"analytics:update": z.unknown(),
} as const;

export type EventPayloadMap = {
	[K in EventType]: z.infer<(typeof EventPayloadSchemas)[K]>;
};
