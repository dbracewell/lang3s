export function isSameOrDescendant(path: string, ancestor: string): boolean {
	return path === ancestor || path.startsWith(`${ancestor}.`);
}

export function isStrictDescendant(path: string, ancestor: string): boolean {
	return path.startsWith(`${ancestor}.`);
}

export function isPathHighlighted(
	path: string,
	checkedNodes: readonly string[],
): boolean {
	return checkedNodes.some(
		(p) => isSameOrDescendant(path, p) || isSameOrDescendant(p, path),
	);
}

export function isPathChecked(
	path: string,
	checkedNodes: readonly string[],
): boolean {
	return checkedNodes.some((p) => isSameOrDescendant(path, p));
}

export function isPathDisabled(
	path: string,
	checkedNodes: readonly string[],
	sectionIndex: number,
): boolean {
	if (sectionIndex === 0) {
		return false;
	}
	return checkedNodes.some((p) => isStrictDescendant(path, p));
}

export function isSectionParentChecked(
	section: readonly { path: string }[],
	checkedNodes: readonly string[],
	sectionIndex: number,
): boolean {
	if (sectionIndex === 0) {
		return false;
	}
	return section.some((o) =>
		checkedNodes.some((p) => isStrictDescendant(o.path, p)),
	);
}

export function areAllSectionChecked(
	section: readonly { path: string }[],
	checkedNodes: readonly string[],
): boolean {
	return (
		section.length > 0 &&
		section.every((o) => isPathChecked(o.path, checkedNodes))
	);
}

export function toggleSectionChecked(
	prev: readonly string[],
	section: readonly { path: string }[],
	checked: boolean,
): string[] {
	if (checked) {
		if (areAllSectionChecked(section, prev)) {
			return [...prev];
		}
		const toKeep = prev.filter(
			(p) => !section.some((o) => isSameOrDescendant(p, o.path)),
		);
		return [...toKeep, ...section.map((o) => o.path)];
	}
	return prev.filter(
		(p) => !section.some((o) => isSameOrDescendant(o.path, p)),
	);
}

export function toggleEntryChecked(
	prev: readonly string[],
	path: string,
	section: readonly { path: string }[],
	checked: boolean,
): string[] {
	if (checked) {
		if (prev.some((p) => isSameOrDescendant(path, p))) {
			return [...prev];
		}
		return [...prev.filter((p) => !isSameOrDescendant(p, path)), path];
	}

	if (!prev.some((p) => isStrictDescendant(path, p))) {
		return prev.filter((p) => p !== path);
	}

	const siblings = section
		.map((s) => s.path)
		.filter((siblingPath) => siblingPath !== path);
	const remaining = prev.filter(
		(p) =>
			!isSameOrDescendant(path, p) &&
			!siblings.some((sibling) => isSameOrDescendant(p, sibling)),
	);
	return [...remaining, ...siblings];
}
