<script lang="ts">
	import FieldIssues from "#lib/components/field-issues.svelte";
	import { Button } from "#lib/components/ui/button/index.ts";
	import {
		Card,
		CardContent,
		CardDescription,
		CardHeader,
		CardTitle,
	} from "#lib/components/ui/card/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { login } from "#lib/features/auth/auth.remote.ts";
	import { onMount } from "svelte";
	import { z } from "zod";
	const EMPTY = { email: "", password: "" };

	// Remote form state is module-level, so clear anything left over from a
	// previous visit (e.g. a failed attempt before signing in and out again).
	onMount(() => login.fields.set(EMPTY));
</script>

<svelte:head>
	<title>Sign in | Lang3s</title>
</svelte:head>

<Card class="w-full max-w-107.5 rounded-xl border py-6 shadow-2xl">
	<CardHeader class="space-y-1 px-6">
		<CardTitle>
			<h1 class="text-base font-semibold tracking-tight">
				Login to your account
			</h1>
		</CardTitle>
		<CardDescription class="text-sm">
			Enter your email below to login to your account
		</CardDescription>
	</CardHeader>

	<CardContent class="px-6">
		<form
			{...login
				.preflight(
					z.object({
						email: z.email(),
						password: z.string().min(8).max(128),
					}),
				)
				.enhance(async ({ element, fields, submit }) => {
					if (await submit()) {
						fields.set(EMPTY);
						element.reset();
					}
				})}
			class="space-y-5"
		>
			<Field.Group>
				<Field.Field
					data-invalid={!!login.fields.email.issues()?.length}
				>
					<Field.Label
						for="email"
						class="text-sm font-medium">Email</Field.Label
					>
					<Input
						id="email"
						autocomplete="email"
						{...login.fields.email.as("email")}
						class="border"
						onblur={() => login.validate({ all: false })}
						oninput={() => login.validate({ all: false })}
					/>
					<FieldIssues issues={login.fields.email.issues()} />
				</Field.Field>

				<Field.Field
					data-invalid={!!login.fields.password.issues()?.length}
				>
					<Field.Label
						for="password"
						class="text-sm font-medium">Password</Field.Label
					>
					<Input
						id="password"
						autocomplete="current-password"
						{...login.fields.password.as("password")}
						class="border"
						onblur={() => login.validate({ all: false })}
						oninput={() => login.validate({ all: false })}
					/>
					<FieldIssues issues={login.fields.password.issues()} />
				</Field.Field>
			</Field.Group>
			<FieldIssues issues={login.fields.issues()} />

			<Button
				type="submit"
				class="w-full"
				size="lg"
				disabled={login.pending > 0}>Sign in</Button
			>
		</form>
	</CardContent>
</Card>
