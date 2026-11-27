import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Story 026-generic-client-errors, criteria 4 and 6: the profile and admin users pages must never render a caught
// error's `message` in a toast or form error. A thrown error's text can carry internal details, so these pages show
// fixed messages instead. The check reads each page's source, since a caught error's message could reach the DOM
// through any toast or `$state` assignment.

const PAGES = {
	"profile/+page.svelte": new URL("profile/+page.svelte", import.meta.url),
	"admin/users/+page.svelte": new URL(
		"admin/users/+page.svelte",
		import.meta.url,
	),
};

const IDENT = String.raw`[A-Za-z_$][\w$]*`;

/**
 * Names bound to a caught error: `catch (err)`, `.catch((err) => ...)`, `.catch(err => ...)` and
 * `.catch(function (err) { ... })` (optionally `async`, optionally named).
 */
function caughtErrorNames(source: string): string[] {
	const names = new Set<string>();
	const patterns = [
		new RegExp(String.raw`\bcatch\s*\(\s*(${IDENT})`, "g"),
		new RegExp(
			String.raw`\.catch\(\s*(?:async\s+)?\(?\s*(${IDENT})\s*\)?\s*=>`,
			"g",
		),
		new RegExp(
			String.raw`\.catch\(\s*(?:async\s+)?function\b\s*(?:${IDENT}\s*)?\(\s*(${IDENT})`,
			"g",
		),
	];
	for (const pattern of patterns) {
		for (const match of source.matchAll(pattern)) names.add(match[1]);
	}
	return [...names];
}

/**
 * Every way the source could turn a caught error (or a usual error variable name) into text: `<name>.message`,
 * `<name>?.message`, `<name>["message"]`, `<name>['message']`, `String(<name>)`, `${<name>}`, and destructuring
 * the error in a `catch ({ ... })` clause or a `.catch(({ ... }) => ...)` / `.catch(function ({ ... }) ...)` handler.
 */
function errorTextLeaks(source: string): string[] {
	const names = new Set([
		"err",
		"error",
		"e",
		"ex",
		"exc",
		"exception",
		"reason",
		...caughtErrorNames(source),
	]);
	const found: string[] = [];
	const collect = (pattern: RegExp) => {
		for (const match of source.matchAll(pattern)) found.push(match[0]);
	};
	for (const name of names) {
		const n = name.replace(/[$]/g, "\\$");
		const start = String.raw`(?<![\w$.])${n}`;
		collect(new RegExp(String.raw`${start}\s*\??\.\s*message\b`, "g"));
		collect(
			new RegExp(
				String.raw`${start}\s*(?:\?\.)?\s*\[\s*(["'\x60])message\1\s*\]`,
				"g",
			),
		);
		collect(new RegExp(String.raw`\bString\(\s*${n}\s*\)`, "g"));
		collect(new RegExp(String.raw`\$\{\s*${n}\s*\}`, "g"));
	}
	collect(/\bcatch\s*\(\s*\{[^}]*\}/g);
	collect(/\.catch\(\s*(?:async\s+)?\(\s*\{[^}]*\}/g);
	collect(
		new RegExp(
			String.raw`\.catch\(\s*(?:async\s+)?function\b\s*(?:${IDENT}\s*)?\(\s*\{[^}]*\}`,
			"g",
		),
	);
	return found;
}

describe("caught error text is never rendered (story 026, criterion 4)", () => {
	it.each(Object.entries(PAGES))(
		"%s does not turn a caught error into text",
		(_name, url) => {
			const source = readFileSync(url, "utf8");
			expect(errorTextLeaks(source)).toEqual([]);
		},
	);

	it.each(Object.entries(PAGES))(
		"%s does not choose between a caught error's text and a fallback with instanceof Error",
		(_name, url) => {
			const source = readFileSync(url, "utf8");
			expect(source).not.toMatch(/instanceof\s+Error\s*\?/);
		},
	);

	// Guards the detector itself, so a passing page check means something.
	it.each([
		[
			"} catch (problem) { toast.error(problem.message); }",
			"problem.message",
		],
		[
			"promise.catch((oops) => toast.error(oops?.message));",
			"oops?.message",
		],
		["promise.catch(oops => toast.error(oops.message));", "oops.message"],
		[
			"submitError = err instanceof Error ? err.message : 'x';",
			"err.message",
		],
		[
			"} catch (problem) { toast.error(String(problem)); }",
			"String(problem)",
		],
		[
			"} catch (problem) { toast.error(String( problem )); }",
			"String( problem )",
		],
		["toast.error(String(err));", "String(err)"],
		["} catch (problem) { msg = `Failed: ${problem}`; }", "${problem}"],
		["toast.error(`Failed: ${ err }`);", "${ err }"],
		["toast.error(`Failed: ${err.message}`);", "err.message"],
		[
			'} catch (problem) { toast.error(problem["message"]); }',
			'problem["message"]',
		],
		[
			"} catch (problem) { toast.error(problem['message']); }",
			"problem['message']",
		],
		["toast.error(error?.['message']);", "error?.['message']"],
		[
			"} catch ({ message }) { toast.error(message); }",
			"catch ({ message }",
		],
		[
			"} catch ({ cause, ...rest }) { toast.error(rest); }",
			"catch ({ cause, ...rest }",
		],
		[
			"p.catch(({ message }) => toast.error(message));",
			".catch(({ message }",
		],
		[
			"p.catch(function (oops) { toast.error(oops.message); });",
			"oops.message",
		],
		[
			"p.catch(async function onFail(oops) { toast.error(String(oops)); });",
			"String(oops)",
		],
		[
			"p.catch(function ({ message }) { toast.error(message); });",
			".catch(function ({ message }",
		],
	])("detects %s", (sample, expected) => {
		expect(errorTextLeaks(sample)).toContain(expected);
	});

	it.each([
		"{issue.message} {result.message}",
		"toast.error(result['message']);",
		"label = String(count);",
		"title = `Hello ${user.name}`;",
		"title = `Signed in as ${username}`;",
		"} catch { toast.error('Could not save'); }",
		"p.catch(() => toast.error('Could not save'));",
		"const { message } = result;",
		"errors = String(errorCount);",
		"text = `${errorCount} errors`;",
		"text = myerr.message + other.err.message;",
	])("does not flag %s", (sample) => {
		expect(errorTextLeaks(sample)).toEqual([]);
	});
});
