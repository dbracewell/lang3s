export function capitalize(value: string) {
	return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
}

export function formatURLSearchParams(
	params: Record<string, string | number | boolean | null | undefined>,
): string {
	if (!params) return "";
	const searchParams = new URLSearchParams();
	for (const [key, value] of Object.entries(params)) {
		if (value !== undefined && value !== null && value !== "") {
			searchParams.set(key, String(value));
		}
	}
	const queryString = searchParams.toString();
	return queryString ? `${queryString}` : "";
}
