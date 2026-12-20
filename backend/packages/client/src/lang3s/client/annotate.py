import argparse
import json
import os
from collections.abc import Iterable
from pathlib import Path

from lang3s.client.job import JobService
from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters
from lang3s.core.schema import File


def main(
    input_path: str,
    file_format: FileFormat,
    parameters: str,
    limit: int = -1,
):
    print(input_path, file_format, parameters)
    api_host = os.getenv("LANG3S_API_HOST", "http://localhost:8003")
    api_key = os.getenv("LANG3S_API_KEY")

    if not api_host:
        raise RuntimeError("Set LANG3S_API_HOST before running this script.")

    if not api_key:
        raise RuntimeError("Set LANG3S_API_KEY before running this script.")

    jobs = JobService(api_host=api_host, api_key=api_key)
    schema: FileParameters | None = None
    if parameters:
        with open(parameters) as fp:
            schema = FileParameters.model_validate(json.load(fp))

    files: Iterable[File] = file_format.reader()(input_path, parameters=schema)

    if limit > 0:
        files = list(files)[:limit]

    jobs.annotate(files)


if __name__ == "__main__":
    argument_parser = argparse.ArgumentParser(description="Annotate a file using the Lang3s API.")
    argument_parser.add_argument(
        "input_path",
        type=Path,
        help="Path to the input file to be annotated.",
    )
    argument_parser.add_argument(
        "--file-format",
        type=FileFormat,
        choices=list(FileFormat),
        help="Input file format",
        required=True,
    )
    argument_parser.add_argument(
        "--parameters",
        type=str,
        help="Path to a JSON file containing schema information for the input file.",
    )
    argument_parser.add_argument(
        "--limit",
        type=int,
        help="Maximum number of items to process.",
        default=-1,
    )
    args = argument_parser.parse_args()
    main(
        input_path=args.input_path,
        file_format=args.file_format,
        parameters=args.parameters,
        limit=args.limit,
    )
