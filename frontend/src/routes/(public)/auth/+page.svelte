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
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import { login } from "#lib/features/auth/auth.remote.ts";
	import { onMount } from "svelte";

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
			{...login.enhance(async ({ element, fields, submit }) => {
				if (await submit()) {
					fields.set(EMPTY);
					element.reset();
				}
			})}
			class="space-y-5"
		>
			<div class="space-y-2">
				<Label
					for="email"
					class="text-sm font-medium">Email</Label
				>
				<Input
					id="email"
					autocomplete="email"
					{...login.fields.email.as("email")}
					class="border"
				/>
				<FieldIssues issues={login.fields.email.issues()} />
			</div>

			<div class="space-y-2">
				<Label
					for="password"
					class="text-sm font-medium">Password</Label
				>
				<Input
					id="password"
					autocomplete="current-password"
					{...login.fields.password.as("password")}
					class="border"
				/>
				<FieldIssues issues={login.fields.password.issues()} />
			</div>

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
