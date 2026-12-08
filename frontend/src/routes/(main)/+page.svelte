<script lang="ts">
	import { getUserContext } from "#lib/features/auth/user-context.ts";

	const user = getUserContext(); // access user.current
</script>

<div class="flex items-center justify-between gap-4 pb-4">
	<h1>Hello {user.current.name} ({user.current.role})</h1>
</div>
