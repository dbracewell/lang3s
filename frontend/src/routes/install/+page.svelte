<script lang="ts">
	import { onMount } from "svelte";
	import logo from "#lib/assets/image.png";
	import { Button } from "#lib/components/ui/button/index.js";
	import {
		Card,
		CardContent,
		CardDescription,
		CardHeader,
		CardTitle,
	} from "#lib/components/ui/card/index.js";
	import { Input } from "#lib/components/ui/input/index.js";
	import { Label } from "#lib/components/ui/label/index.js";
	import { install } from "#lib/features/auth/auth.remote.ts";

	onMount(() => {
		install.fields.set({
			name: "",
			email: "",
			password: "",
			passphrase: "",
		});
	});
</script>

<svelte:head>
	<title>Install | Lang3s</title>
</svelte:head>
<div class="grid min-h-dvh grid-cols-1 md:grid-cols-[37.5%_62.5%]">
	<aside
		class="brand-panel flex flex-col items-center justify-center px-8 py-12"
	>
		<div class="flex flex-col items-center gap-4">
			<img
				src={logo}
				alt="Lang3s logo"
				class="h-28 w-auto brightness-0 invert select-none"
			/>
			<span class="text-4xl font-bold tracking-tight text-white"
				>Lang3s</span
			>
		</div>
	</aside>

	<main class="flex items-center justify-center px-6 py-12">
		<Card class="w-full max-w-107.5 rounded-xl border  py-6  shadow-2xl">
			<CardHeader class="space-y-1 px-6">
				<CardTitle>
					<h1 class="text-base font-semibold tracking-tight">
						Install your Lang3s instance
					</h1>
				</CardTitle>
				<CardDescription class="text-sm">
					Enter your admin account details below to install your
					Lang3s instance.
				</CardDescription>
			</CardHeader>

			<CardContent class="px-6">
				<form
					{...install.enhance(async ({ element, fields, submit }) => {
						if (await submit()) {
							fields.set({
								name: "",
								email: "",
								password: "",
								passphrase: "",
							});
							element.reset();
						}
					})}
					class="space-y-5"
				>
					<div class="space-y-2">
						<Label
							for="name"
							class="text-sm font-medium ">Name</Label
						>
						<Input
							{...install.fields.name.as("text")}
							class="border"
						/>
						{#each install.fields.name.issues() as issue, i (i)}
							<p class="text-sm text-destructive">
								{issue.message}
							</p>
						{/each}
					</div>
					<div class="space-y-2">
						<Label
							for="email"
							class="text-sm font-medium ">Email</Label
						>
						<Input
							{...install.fields.email.as("email")}
							class="border"
						/>
						{#each install.fields.email.issues() as issue, i (i)}
							<p class="text-sm text-destructive">
								{issue.message}
							</p>
						{/each}
					</div>

					<div class="space-y-2">
						<Label
							for="password"
							class="text-sm font-medium ">Password</Label
						>
						<Input
							{...install.fields.password.as("password")}
							class="border"
						/>
						{#each install.fields.password.issues() as issue, i (i)}
							<p class="text-sm text-destructive">
								{issue.message}
							</p>
						{/each}
					</div>

					<div class="space-y-2">
						<Label
							for="passphrase"
							class="text-sm font-medium ">Admin passphrase</Label
						>
						<Input
							{...install.fields.passphrase.as("password")}
							class="border"
						/>
						{#each install.fields.passphrase.issues() as issue, i (i)}
							<p class="text-sm text-destructive">
								{issue.message}
							</p>
						{/each}
					</div>

					{#each install.fields.issues() as issue, i (i)}
						<p class="text-sm text-destructive">{issue.message}</p>
					{/each}

					<Button
						type="submit"
						class="w-full"
						size="lg">Install</Button
					>
				</form>
			</CardContent>
		</Card>
	</main>
</div>

<style>
	.brand-panel {
		background: radial-gradient(circle at 50% 50%, #1a2744 0%, #11192c 75%);
	}
</style>
