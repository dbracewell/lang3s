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
	import { Label } from "#lib/components/ui/label/index.ts";
	import { install } from "#lib/features/auth/auth.remote.ts";
	import { installSchema } from "#lib/features/auth/schemas.ts";
	import { onMount } from "svelte";
	const EMPTY = { name: "", email: "", password: "", passphrase: "" };

	// Remote form state is module-level; clear anything left from a previous visit.
	onMount(() => install.fields.set(EMPTY));
</script>

<svelte:head>
	<title>Install | Lang3s</title>
</svelte:head>

<Card class="w-full max-w-107.5 rounded-xl border py-6 shadow-2xl">
	<CardHeader class="space-y-1 px-6">
		<CardTitle>
			<h1 class="text-base font-semibold tracking-tight">
				Install your Lang3s instance
			</h1>
		</CardTitle>
		<CardDescription class="text-sm">
			Enter your admin account details below to install your Lang3s
			instance.
		</CardDescription>
	</CardHeader>

	<CardContent class="px-6">
		<form
			{...install
				.preflight(installSchema)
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
					aria-invalid={!!install.fields.name.issues()?.length}
				>
					<Field.Label
						for="name"
						class="text-sm font-medium">Name</Field.Label
					>
					<Input
						id="name"
						autocomplete="name"
						{...install.fields.name.as("text")}
						class="border"
						onblur={() => install.validate({ all: false })}
						oninput={() => install.validate({ all: false })}
					/>
					<FieldIssues issues={install.fields.name.issues()} />
				</Field.Field>

				<div class="space-y-2">
					<Label
						for="email"
						class="text-sm font-medium">Email</Label
					>
					<Input
						id="email"
						autocomplete="email"
						{...install.fields.email.as("email")}
						class="border"
						onblur={() => install.validate({ all: false })}
						oninput={() => install.validate({ all: false })}
					/>
					<FieldIssues issues={install.fields.email.issues()} />
				</div>

				<div class="space-y-2">
					<Label
						for="password"
						class="text-sm font-medium">Password</Label
					>
					<Input
						id="password"
						autocomplete="new-password"
						{...install.fields.password.as("password")}
						class="border"
						onblur={() => install.validate({ all: false })}
						oninput={() => install.validate({ all: false })}
					/>
					<FieldIssues issues={install.fields.password.issues()} />
				</div>

				<div class="space-y-2">
					<Label
						for="passphrase"
						class="text-sm font-medium">Admin passphrase</Label
					>
					<Input
						id="passphrase"
						autocomplete="off"
						{...install.fields.passphrase.as("password")}
						class="border"
						onblur={() => install.validate({ all: false })}
						oninput={() => install.validate({ all: false })}
					/>
					<FieldIssues issues={install.fields.passphrase.issues()} />
				</div>

				<FieldIssues issues={install.fields.issues()} />
			</Field.Group>
			<Button
				type="submit"
				class="w-full"
				size="lg"
				disabled={install.pending > 0}>Install</Button
			>
		</form>
	</CardContent>
</Card>
