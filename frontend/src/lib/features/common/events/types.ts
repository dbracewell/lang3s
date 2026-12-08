export const EventTypeValues = [
	"connection:status",
	"chat-session:update",
	"chat-session:scroll",
	"job:update",
	"agent:update",
	"analytics:update",
] as const;

export type EventType = (typeof EventTypeValues)[number];
