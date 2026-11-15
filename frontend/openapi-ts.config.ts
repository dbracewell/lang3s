const config = [
	{
		input: "http://localhost:23000/api/py/openapi.json",
		output: "src/lib/clients/core",
		plugins: [
			"@hey-api/typescript",
			"@hey-api/client-fetch",
			"@tanstack/svelte-query",
			{
				name: "zod",
				dates: {
					local: true,
				},
			},
			{
				name: "@hey-api/sdk",
				validator: true,
				operations: {
					strategy: "single",
					containerName: "ApiClient",
				},
			},
		],
		parser: {
			hooks: {
				operations: {
					// eslint-disable-next-line @typescript-eslint/no-explicit-any
					getKind: (op: any) => {
						if (
							op.method === "post" &&
							op.path.includes("/search")
						) {
							return ["query"];
						}
					},
				},
			},
		},
	},
	// {
	// 	input: "http://localhost:8003/analytics/openapi.json",
	// 	output: "src/clients/analytics",
	// 	plugins: [
	// 		"@hey-api/typescript",
	// 		"@hey-api/client-fetch",
	// 		"@tanstack/react-query",
	// 		{
	// 			name: "zod",
	// 			dates: {
	// 				local: true,
	// 			},
	// 		},
	// 		{
	// 			name: "@hey-api/sdk",
	// 			validator: true,

	// 			operations: {
	// 				strategy: "single",
	// 				containerName: "ApiClient",
	// 			},
	// 		},
	// 	],
	// 	parser: {
	// 		hooks: {
	// 			operations: {
	// 				// eslint-disable-next-line @typescript-eslint/no-explicit-any
	// 				getKind: (op: any) => {
	// 					if (op.method === "post") {
	// 						return ["query"];
	// 					}
	// 				},
	// 			},
	// 		},
	// 	},
	// },
];

export default config;
