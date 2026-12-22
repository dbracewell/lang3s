<script lang="ts">
	import { Button } from "#lib/components/ui/button/index.ts";
	import {
		AnnotationColors,
		DEFAULT_MIN_SIMILARITY,
		ONTOLOGY_ENTITY_ROOT,
	} from "#lib/features/common/constants.ts";
	import type { Lang3sTextAnnotation } from "#lib/features/common/text-classes.ts";
	import { formatURLSearchParams } from "#lib/formatters.ts";
	import { cn } from "#lib/utils.ts";
	import DatabaseIcon from "@lucide/svelte/icons/database";
	import Search from "@lucide/svelte/icons/search";

	interface Props {
		annotation: Lang3sTextAnnotation;
	}

	let { annotation }: Props = $props();

	const OPACITY_CLASS = "opacity-60";
	const HIGHLIGHT_CLASSES = [
		"outline",
		"outline-dashed",
		"shadow",
		"border-dashed",
		"relative",
		"z-1",
		"scale-102",
	];

	const isEntity = (type: string) => type.startsWith(ONTOLOGY_ENTITY_ROOT);
	const isEventive = (type: string) => !isEntity(type);

	const getGroupName = (
		target: Lang3sTextAnnotation | null,
		isEvent: boolean = false,
	) => {
		if (target == null) {
			return "";
		}

		let groupName;
		if (isEntity(target.value)) {
			groupName = isEvent ? target.id : target.COREF().id;
		} else if (isEventive(target.value)) {
			groupName = target.id;
		} else {
			groupName = target.value;
		}
		return groupName.toUpperCase().replaceAll(" ", "_");
	};

	const blurSentence = () => {
		const divs = document.querySelectorAll<HTMLDivElement>(
			'div[data-annotation="true"]',
		);
		divs.forEach((div) => div.classList.add(OPACITY_CLASS));
	};

	const unblurSentence = () => {
		const divs = document.querySelectorAll<HTMLDivElement>(
			'div[data-annotation="true"]',
		);
		divs.forEach((div) => div.classList.remove(OPACITY_CLASS));
	};

	const highlightGroup = (
		attribute: string,
		groupName: string,
		role?: string,
	) => {
		if (!groupName) return;
		const divs = document.querySelectorAll<HTMLDivElement>(
			`div[data-${attribute}="${groupName}"]`,
		);
		divs.forEach((div) => {
			div.classList.add(...HIGHLIGHT_CLASSES);
			div.classList.remove(OPACITY_CLASS);
			if (role != null) {
				div.dataset.annotationType = role;
			}
		});
	};

	const unhighlightGroup = (attribute: string, groupName: string) => {
		if (!groupName) return;
		const divs = document.querySelectorAll<HTMLDivElement>(
			`div[data-${attribute}="${groupName}"]`,
		);
		divs.forEach((div) => {
			div.classList.remove(...HIGHLIGHT_CLASSES);
			div.dataset.annotationType = div.dataset.type ?? "";
		});
	};

	const attrName = $derived(
		isEventive(annotation.value) ? "event" : "entity",
	);
	const isEventAttr = $derived(isEventive(annotation.value));
	const shortType = $derived(annotation.value.split(".").slice(-1)[0]);
	const searchHref = $derived(
		"/search?" +
			formatURLSearchParams({
				aid: annotation.id,
				minSimilarity: DEFAULT_MIN_SIMILARITY,
				stype: "annotation",
				semantic: true,
				atype: annotation.type,
				q: `"${annotation.content}"`,
				isStrict: false,
			}),
	);

	const handleMouseEnter = () => {
		if (annotation.type === "token") return;

		const groupName = getGroupName(annotation, isEventAttr);
		blurSentence();
		highlightGroup(attrName, groupName);
		highlightGroup(
			attrName,
			getGroupName(annotation.agent(), true),
			"Agent",
		);
		highlightGroup(
			attrName,
			getGroupName(annotation.patient(), true),
			"Patient",
		);
		highlightGroup(
			attrName,
			getGroupName(annotation.complement(), true),
			"Complement",
		);
		highlightGroup(attrName, getGroupName(annotation.time(), true), "Time");
		highlightGroup(
			attrName,
			getGroupName(annotation.location(), true),
			"Location",
		);
	};

	const handleMouseLeave = () => {
		if (annotation.type === "token") return;

		const groupName = getGroupName(annotation, isEventAttr);
		unblurSentence();
		unhighlightGroup(attrName, groupName);
		unhighlightGroup(attrName, getGroupName(annotation.agent(), true));
		unhighlightGroup(attrName, getGroupName(annotation.patient(), true));
		unhighlightGroup(attrName, getGroupName(annotation.complement(), true));
		unhighlightGroup(attrName, getGroupName(annotation.time(), true));
		unhighlightGroup(attrName, getGroupName(annotation.location(), true));
	};
</script>

<div class={cn("relative", annotation.type !== "token" && "group")}>
	<div
		data-annotation-type={annotation.type !== "token" ? shortType : ""}
		data-type={shortType}
		data-annotation="true"
		data-entity={getGroupName(annotation)}
		data-event={getGroupName(annotation, true)}
		role="button"
		tabindex="0"
		onmouseenter={handleMouseEnter}
		onmouseleave={handleMouseLeave}
		class={cn(
			"text-black",
			annotation.type === "token"
				? "pt-0.5 text-foreground"
				: "entity cursor-pointer rounded-md border border-amber-500 bg-amber-100 after:bg-amber-500 after:p-px after:text-center after:text-[10px] after:text-white after:uppercase",
			annotation.type !== "token" && AnnotationColors[annotation.color],
		)}
	>
		<div class={cn(annotation.type !== "token" && "px-2")}>
			{annotation.content}
		</div>
	</div>

	<div class="absolute -top-2 -right-2 z-5 hidden gap-0.5 group-hover:flex">
		{#if annotation.kb_id != null}
			<Button
				size="icon-sm"
				href={`/kb/${annotation.kb_id}`}
				aria-label="View in Knowledge Base"
				title="View in Knowledge Base"
				class={cn(
					"flex size-5 items-center justify-center border p-0!",
				)}
			>
				<DatabaseIcon class="size-3" />
			</Button>
		{/if}
		<Button
			size="icon-sm"
			href={searchHref}
			aria-label="Search annotation"
			title="Search annotation"
			class={cn("flex size-5 items-center justify-center border p-0!")}
		>
			<Search class="size-3" />
		</Button>
	</div>
</div>
