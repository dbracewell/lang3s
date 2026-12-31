"""``build-sample`` downloads and samples MIRACL, and ``score`` measures search on that sample."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from lang3s.core import config, get_logger
from lang3s.core.config import ConfigValidationError

from .database import describe_error
from .errors import EvaluationError
from .sample import build_sample

logger = get_logger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lang3s.services.evaluation")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build-sample", help="download MIRACL and write a sample of it to a new directory")
    build.add_argument("--output-dir", type=Path, required=True, help="directory to create")
    build.add_argument("--other-passages", type=int, default=20_000, help="random passages to add per language")
    build.add_argument("--seed", type=int, default=0, help="the same seed gives the same sample")
    score = commands.add_parser("score", help="score search on a sample, in temporary databases")
    score.add_argument("sample_dir", type=Path, help="output directory of build-sample")
    args = parser.parse_args(argv)
    try:
        if args.command == "build-sample":
            build_sample(args.output_dir, args.other_passages, args.seed)
            logger.info("Wrote the sample to %s", args.output_dir)
        else:
            _score(args.sample_dir)
    except (EvaluationError, ConfigValidationError, OSError) as error:
        logger.error("%s", error)
        return 1
    except SQLAlchemyError as error:
        logger.error("The database reported an error: %s", describe_error(error))
        return 1
    return 0


def _score(sample_dir: Path) -> None:
    # Imported here because it loads torch, which building a sample does not need.
    from .score import score

    score(sample_dir, config.require_database_url())


if __name__ == "__main__":
    sys.exit(main())
