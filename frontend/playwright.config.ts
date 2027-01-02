import { defineConfig } from "@playwright/test";

export default defineConfig({
	globalSetup: "./e2e-build.setup.ts",
	testMatch: "**/*.e2e.{ts,js}",
});
