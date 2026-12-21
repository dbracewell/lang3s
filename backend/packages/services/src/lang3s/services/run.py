from lang3s.core import config, get_logger
from lang3s.services.common.db import async_db_session
from lang3s.services.domain.analytics import queries, sources
from lang3s.services.domain.analytics.runner import DuckDBBackend, DuckDBRunner

logger = get_logger(__name__)


async def main():
    async with async_db_session() as session:
        from lang3s.services.domain.ontology.repository import OntologyRepository

        ontology = OntologyRepository(session=session)
        nodes = await ontology.nodes_with_mappings(["ALL.Entity"])

        def fn(con: DuckDBBackend):
            table = sources.annotations(con, config.analytics_data_dir)
            if table is None:
                return 0, []
            series = queries.entity_cooccurrence(table, nodes)
            return series.limit(100, offset=0).to_pyarrow().to_pylist()

    records = await DuckDBRunner(logger=logger).run(fn)
    for r in records:
        print(r)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
