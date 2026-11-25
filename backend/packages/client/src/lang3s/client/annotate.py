import argparse
import json
import os
from pathlib import Path

from lang3s.client.job import JobService
from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters


def main(
    input_path: str,
    file_format: FileFormat,
    parameters: str,
):
    print(input_path, file_format, parameters)
    api_host = os.getenv("LANG3S_API_HOST")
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

    jobs.annotate(file_format.reader()(input_path, parameters=schema))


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
    args = argument_parser.parse_args()
    main(
        input_path=args.input_path,
        file_format=args.file_format,
        parameters=args.parameters,
    )
