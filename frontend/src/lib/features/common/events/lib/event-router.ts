import { EventMessageSchema, EventPayloadSchemas } from "../schemas.ts";
import { type EventType, EventTypeValues } from "../types.ts";
import { eventBus, type EventBus } from "./event-bus.ts";

function isEventType(type: string): type is EventType {
	return (EventTypeValues as readonly string[]).includes(type);
}

export const eventRouter = (msg: unknown, targetBus: EventBus = eventBus) => {
	let raw: unknown;
	try {
		raw = typeof msg === "string" ? JSON.parse(msg) : msg;
	} catch {
		console.error("Unable to parse JSON", msg);
		return;
	}

	const env = EventMessageSchema.safeParse(raw);
	if (!env.success) {
		console.error("Unable to parse event", msg);
		return;
	}

	const { type, payload } = env.data;
	if (!isEventType(type)) {
		console.error("Unknown EventType", type);
		return;
	}

	const parsed = EventPayloadSchemas[type].safeParse(payload);
	if (!parsed.success) {
		console.error("Could not parse payload", type, payload, parsed.error);
		return;
	}

	targetBus.emit(type, parsed.data);
};

