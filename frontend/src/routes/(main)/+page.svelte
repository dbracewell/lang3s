<script>
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	const user = getUserContext(); // access user.current
</script>

<h1>Hello {user.current.name} ({user.current.role})</h1>
