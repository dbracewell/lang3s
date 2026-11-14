from lang3s.services.domain.ontology.repository import db_ontology_provider


def init_worker_ontology() -> None:
    from lang3s.services.common.db import sync_session_manager

    from lang3s.nlp.ontology import get_ontology, register_ontology_provider

    # On Linux (fork), dispose any inherited parent pool before opening a new one
    if sync_session_manager.is_initialized:
        sync_session_manager.close()

    register_ontology_provider(db_ontology_provider)
    get_ontology(refresh=True)
