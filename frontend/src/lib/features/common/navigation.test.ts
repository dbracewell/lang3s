import { describe, expect, it } from "vitest";

import { NAVIGATION_LINKS } from "#lib/features/common/navigation.ts";

// Story 054-analytics-counts-test-page.
//   criterion 2: the `/analytics/counts` test page is not added to `NAVIGATION_LINKS`.

describe("NAVIGATION_LINKS", () => {
	it("has no link to the /analytics/counts test page", () => {
		const hrefs = NAVIGATION_LINKS.flatMap((group) =>
			group.links.flatMap((link) => (link.separator ? [] : [link.href])),
		);
		expect(hrefs.length).toBeGreaterThan(0);
		expect(hrefs.some((href) => href.startsWith("/analytics/counts"))).toBe(
			false,
		);
	});
});
