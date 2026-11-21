<script lang="ts">
	import { client } from "#lib/api.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { useSubscribeEvent } from "#lib/features/common/events/index.ts";
	import { toast } from "svelte-sonner";

	const user = getUserContext(); // access user.current

	useSubscribeEvent({
		type: "chat-session:update",
		handler: (event) => {
			toast.success(
				`Received SSE event: ${event.title ?? event.session_id}`,
				{
					description: `session_id: ${event.session_id}`,
				},
			);
		},
	});

	async function publishTestMessage() {
		const response = await fetch("/api/stream", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({
				type: "chat-session:update",
				payload: {
					session_id: crypto.randomUUID(),
					title: `Hello from ${user.current.name} at ${new Date().toLocaleTimeString()}`,
					project_id: null,
				},
			}),
		});

		if (!response.ok) {
			toast.error("Failed to publish SSE event");
		}
	}
	async function triggerBackendStream() {
		const response = await client.get({ url: "/ontology/stream" });
		if (response.error) {
			toast.error("Failed to trigger backend SSE event");
		}
	}
</script>

<div class="flex items-center justify-between gap-4 pb-4">
	<h1>Hello {user.current.name} ({user.current.role})</h1>
	<div class="flex items-center gap-2">
		<Button onclick={publishTestMessage}>Publish Test SSE Message</Button>
		<Button
			variant="secondary"
			onclick={triggerBackendStream}
		>
			Trigger Backend SSE
		</Button>
	</div>
</div>
