import { describe, expect, it, vi } from "vitest";
import { EventBus } from "./lib/event-bus.ts";
import { eventRouter } from "./lib/event-router.ts";
import { EventPayloadSchemas } from "./schemas.ts";
import { EventTypeValues } from "./types.ts";

describe("common event types and schemas", () => {
	it("includes backend pub/sub event types in EventTypeValues", () => {
		expect(EventTypeValues).toContain("job:update");
		expect(EventTypeValues).toContain("agent:update");
		expect(EventTypeValues).toContain("analytics:update");
	});

	it("validates backend Job.model_dump(mode='json') payloads for job:update", () => {
		const valid = EventPayloadSchemas["job:update"].safeParse({
			id: 1,
			name: "Annotate docs",
			status: "running",
			type_: "annotation",
			user_id: "user-1",
			total: 10,
			completed: 4,
			failed: 0,
			created_at: "2026-12-08T12:00:00Z",
			started_at: "2026-12-08T12:00:01+00:00",
			completed_at: null,
			metadata_json: {},
			deleting: false,
		});
		expect(valid.success).toBe(true);

		const invalidStatus = EventPayloadSchemas["job:update"].safeParse({
			id: 1,
			name: "Annotate docs",
			status: "bogus",
			type_: "annotation",
			user_id: "user-1",
			total: 10,
			completed: 4,
			failed: 0,
			created_at: "2026-12-08T12:00:00Z",
		});
		expect(invalidStatus.success).toBe(false);
	});

	it("routes job:update, agent:update, and analytics:update messages through eventRouter", () => {
		const bus = new EventBus();
		const jobSpy = vi.fn();
		const agentSpy = vi.fn();
		const analyticsSpy = vi.fn();
		bus.on("job:update", jobSpy);
		bus.on("agent:update", agentSpy);
		bus.on("analytics:update", analyticsSpy);

		const jobPayload = {
			id: 5,
			name: "Analytics Rebuild",
			status: "completed",
			type_: "analyticsupdate",
			user_id: "user-1",
			total: 3,
			completed: 3,
			failed: 0,
			created_at: "2026-12-08T12:00:00",
			started_at: null,
			completed_at: "2026-12-08T12:01:00",
		};
		eventRouter(
			JSON.stringify({
				type: "job:update",
				userId: "user-1",
				payload: jobPayload,
			}),
			bus,
		);
		eventRouter(
			JSON.stringify({
				type: "agent:update",
				userId: "user-1",
				payload: { step: "thinking" },
			}),
			bus,
		);
		eventRouter(
			JSON.stringify({
				type: "analytics:update",
				userId: "user-1",
				payload: { generation: "gen-0002" },
			}),
			bus,
		);

		expect(jobSpy).toHaveBeenCalledWith(jobPayload);
		expect(agentSpy).toHaveBeenCalledWith({ step: "thinking" });
		expect(analyticsSpy).toHaveBeenCalledWith({ generation: "gen-0002" });
	});
});
