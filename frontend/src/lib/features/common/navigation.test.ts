import { describe, expect, it } from "vitest";
import { NAVIGATION_LINKS } from "#lib/features/common/navigation.ts";

describe("NAVIGATION_LINKS", () => {
	it("defines the expected navigation groups, links, icons, and permissions", () => {
		expect(NAVIGATION_LINKS).toEqual([
			{
				title: "Explore",
				icon: "BinocularsIcon",
				links: [
					{
						href: "/documents",
						title: "Documents",
						icon: "FileIcon",
						exact: false,
					},
					{
						href: "/analytics/explorer",
						title: "Corpus Explorer",
						icon: "BinocularsIcon",
						exact: false,
					},
					{ separator: true },
					{
						href: "/analytics/entities",
						title: "Entities",
						icon: "HatGlassesIcon",
						exact: false,
					},
					{
						href: "/analytics/cohorts",
						title: "Cohorts",
						icon: "UsersRoundIcon",
						exact: false,
					},
					{ separator: true },
					{
						href: "/kb",
						title: "Knowledge Base",
						icon: "DatabaseIcon",
						exact: false,
					},
					{
						href: "/system/ontology/viewer",
						title: "Ontology",
						icon: "NetworkIcon",
						exact: false,
					},
				],
			},
			{
				title: "Build",
				icon: "HammerIcon",
				permissions: ["job:list", "metadata:edit", "ontology:edit"],
				links: [
					{
						href: "/system/jobs",
						title: "Jobs",
						exact: false,
						icon: "HardHatIcon",
						permissions: ["job:list"],
					},
					{ separator: true },
					{
						href: "/system/metadata",
						title: "Metadata Editor",
						exact: false,
						icon: "FileBracesCornerIcon",
						permissions: ["metadata:edit"],
					},
					{
						href: "/system/ontology/editor",
						title: "Ontology Editor",
						exact: false,
						icon: "NetworkIcon",
						permissions: ["ontology:edit"],
					},
				],
			},
			{
				title: "Report",
				icon: "NotebookPenIcon",
				links: [
					{
						href: "/reports/charts",
						title: "Charts",
						icon: "ChartAreaIcon",
					},
				],
			},
			{
				title: "Admin",
				permissions: ["user:list"],
				icon: "ShieldIcon",
				links: [
					{
						href: "/admin",
						exact: true,
						title: "Admin Console",
						icon: "CogIcon",
					},
					{
						href: "/admin/users",
						exact: false,
						title: "User Management",
						icon: "UserCircleIcon",
					},
				],
			},
		]);
	});
});
