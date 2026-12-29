-- A Lang3s database at revision 0009_add_kb_tables, the oldest one that `prepare` can upgrade, with invented rows.
-- docker/check_stack.py checks that `prepare` upgrades it and keeps the rows. It stands for an existing install, so do
-- not regenerate it when the schema changes.
-- Made with the code of commit 12915b1: `python -m lang3s.services.db push`, a few INSERTs, then
-- `pg_dump --no-owner --no-privileges --no-comments`, without the comment lines and empty lines.
SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;
CREATE EXTENSION IF NOT EXISTS ltree WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS pgroonga WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE TYPE public.datatype AS ENUM (
    'string',
    'string_array',
    'int',
    'float',
    'boolean',
    'date'
);
CREATE TYPE public.job_status_enum AS ENUM (
    'Waiting',
    'Running',
    'Completed',
    'Cancelled',
    'Failed'
);
CREATE TYPE public.job_type_enum AS ENUM (
    'Annotation',
    'Update',
    'AnalyticsUpdate',
    'Reannotation',
    'Other'
);
CREATE TYPE public.metadatasource AS ENUM (
    'document',
    'annotation',
    'sentence'
);
CREATE FUNCTION public.jsonb_array_to_text_array(_js jsonb) RETURNS text[]
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    AS $$
    SELECT ARRAY(SELECT jsonb_array_elements_text(_js));
    $$;
SET default_tablespace = '';
SET default_table_access_method = heap;
CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);
CREATE TABLE public.annotation_ontology_mappings (
    id integer NOT NULL,
    mapping character varying NOT NULL,
    ontology_id integer NOT NULL
);
CREATE SEQUENCE public.annotation_ontology_mappings_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.annotation_ontology_mappings_id_seq OWNED BY public.annotation_ontology_mappings.id;
CREATE TABLE public.documents (
    id character varying(255) NOT NULL,
    title character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.global_metadata (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    source public.metadatasource NOT NULL,
    name character varying NOT NULL,
    formatter character varying,
    data_type public.datatype NOT NULL,
    links_to_document_id boolean NOT NULL,
    links_to_metadata_id uuid
);
CREATE TABLE public.jobs (
    id integer NOT NULL,
    name character varying NOT NULL,
    status public.job_status_enum NOT NULL,
    type public.job_type_enum NOT NULL,
    user_id character varying NOT NULL,
    total integer NOT NULL,
    completed integer NOT NULL,
    failed integer NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.jobs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.jobs_id_seq OWNED BY public.jobs.id;
CREATE TABLE public.kb_entities (
    id integer NOT NULL,
    canonical_name text NOT NULL,
    normalized_name text NOT NULL,
    ontology_id integer,
    ontology_path character varying NOT NULL,
    type_counts jsonb DEFAULT '{}'::jsonb NOT NULL,
    aliases jsonb DEFAULT '[]'::jsonb NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    cluster_count integer DEFAULT 0 NOT NULL,
    mention_count integer DEFAULT 0 NOT NULL,
    document_count integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.kb_entities_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.kb_entities_id_seq OWNED BY public.kb_entities.id;
CREATE TABLE public.kb_entity_aliases (
    id integer NOT NULL,
    kb_entity_id integer NOT NULL,
    normalized_alias text NOT NULL,
    blocking_key text NOT NULL
);
CREATE SEQUENCE public.kb_entity_aliases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.kb_entity_aliases_id_seq OWNED BY public.kb_entity_aliases.id;
CREATE TABLE public.kb_entity_mentions (
    annotation_id character varying(22) NOT NULL,
    document_id character varying(255) NOT NULL,
    kb_entity_id integer NOT NULL,
    confidence double precision NOT NULL
);
CREATE TABLE public.ontology (
    id integer NOT NULL,
    name character varying NOT NULL,
    parent_id integer,
    description text,
    color character varying NOT NULL,
    path public.ltree NOT NULL,
    properties jsonb DEFAULT '{}'::jsonb NOT NULL
);
CREATE SEQUENCE public.ontology_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.ontology_id_seq OWNED BY public.ontology.id;
CREATE TABLE public.sentence_topics (
    document_id character varying(255) NOT NULL,
    sentence_id character varying(22) NOT NULL,
    topic_id integer NOT NULL,
    similarity double precision NOT NULL
);
CREATE TABLE public.text_annotations (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
)
PARTITION BY HASH (id);
CREATE TABLE public.text_annotations_part_0 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_1 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_2 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_3 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_4 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_5 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_6 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_7 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_8 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.text_annotations_part_9 (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    cleaned text NOT NULL,
    normalized text NOT NULL,
    start integer NOT NULL,
    "end" integer NOT NULL,
    type character varying NOT NULL,
    value character varying NOT NULL,
    source character varying NOT NULL,
    mapping character varying NOT NULL,
    sentence_index integer NOT NULL,
    sentence_id character varying(22) NOT NULL,
    is_stopword boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    agent_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_text'::text)) STORED,
    agent_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'agent_coref_text'::text)) STORED,
    patient_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_text'::text)) STORED,
    patient_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'patient_coref_text'::text)) STORED,
    complement_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_text'::text)) STORED,
    complement_coref_text character varying GENERATED ALWAYS AS ((metadata ->> 'complement_coref_text'::text)) STORED,
    time_text character varying GENERATED ALWAYS AS ((metadata ->> 'time_text'::text)) STORED,
    location_text character varying GENERATED ALWAYS AS ((metadata ->> 'location_text'::text)) STORED,
    agent_id character varying GENERATED ALWAYS AS ((metadata ->> 'agent'::text)) STORED,
    patient_id character varying GENERATED ALWAYS AS ((metadata ->> 'patient'::text)) STORED,
    complement_id character varying GENERATED ALWAYS AS ((metadata ->> 'complement'::text)) STORED,
    time_id character varying GENERATED ALWAYS AS ((metadata ->> 'time'::text)) STORED,
    location_id character varying GENERATED ALWAYS AS ((metadata ->> 'location'::text)) STORED,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL,
    owner_id character varying(22) NOT NULL
);
CREATE TABLE public.texts (
    id character varying(22) NOT NULL,
    content text NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    document_id character varying(255) NOT NULL
);
CREATE TABLE public.topics (
    id integer NOT NULL,
    name text NOT NULL,
    is_fixed boolean NOT NULL,
    embedding public.halfvec(384) NOT NULL,
    sentence_count integer NOT NULL,
    document_count integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.topics_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.topics_id_seq OWNED BY public.topics.id;
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_0 FOR VALUES WITH (modulus 10, remainder 0);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_1 FOR VALUES WITH (modulus 10, remainder 1);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_2 FOR VALUES WITH (modulus 10, remainder 2);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_3 FOR VALUES WITH (modulus 10, remainder 3);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_4 FOR VALUES WITH (modulus 10, remainder 4);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_5 FOR VALUES WITH (modulus 10, remainder 5);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_6 FOR VALUES WITH (modulus 10, remainder 6);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_7 FOR VALUES WITH (modulus 10, remainder 7);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_8 FOR VALUES WITH (modulus 10, remainder 8);
ALTER TABLE ONLY public.text_annotations ATTACH PARTITION public.text_annotations_part_9 FOR VALUES WITH (modulus 10, remainder 9);
ALTER TABLE ONLY public.annotation_ontology_mappings ALTER COLUMN id SET DEFAULT nextval('public.annotation_ontology_mappings_id_seq'::regclass);
ALTER TABLE ONLY public.jobs ALTER COLUMN id SET DEFAULT nextval('public.jobs_id_seq'::regclass);
ALTER TABLE ONLY public.kb_entities ALTER COLUMN id SET DEFAULT nextval('public.kb_entities_id_seq'::regclass);
ALTER TABLE ONLY public.kb_entity_aliases ALTER COLUMN id SET DEFAULT nextval('public.kb_entity_aliases_id_seq'::regclass);
ALTER TABLE ONLY public.ontology ALTER COLUMN id SET DEFAULT nextval('public.ontology_id_seq'::regclass);
ALTER TABLE ONLY public.topics ALTER COLUMN id SET DEFAULT nextval('public.topics_id_seq'::regclass);
COPY public.alembic_version (version_num) FROM stdin;
0009_add_kb_tables
\.
COPY public.annotation_ontology_mappings (id, mapping, ontology_id) FROM stdin;
1	entity:misc	2
2	entity:physical	3
3	entity:animate	4
4	entity:person	5
5	entity:inanimate	6
6	entity:spatial_geographic	7
7	entity:gpe	8
8	entity:geo_political_entity	8
9	entity:loc	9
10	entity:location	9
11	entity:fac	10
12	entity:facility	10
13	entity:artifact	11
14	entity:product	12
15	entity:abstract	13
16	entity:social_and_collective	14
17	entity:org	15
18	entity:organization	15
19	entity:norp	16
20	entity:nationality	17
21	entity:religious_group	18
22	entity:political_group	19
23	entity:temporal_and_occurrence	20
24	entity:date	21
25	entity:time	22
26	entity:value_and_quantification	23
27	entity:money	24
28	entity:quantity	25
29	entity:percent	26
30	entity:cardinal	27
31	entity:ordinal	28
32	entity:intellectual_and_systemic	29
33	entity:work_of_art	30
34	entity:law	31
35	entity:language	32
36	entity:digital_identifier	33
37	entity:mention	34
38	entity:handle	34
39	entity:hashtag	35
40	entity:tag	35
41	entity:url	36
42	entity:locator	36
43	process:change	38
44	event:change_of_state	39
45	event:absorb_heat	39
46	event:apply_heat	39
47	event:becoming	39
48	event:becoming_dry	39
49	event:becoming_separated	39
50	event:becoming_visible	39
51	event:cause_change	39
52	event:cause_change_of_consistency	39
53	event:cause_change_of_phase	39
54	event:cause_change_of_position_on_a_scale	39
55	event:cause_change_of_strength	39
56	event:cause_expansion	39
57	event:cause_temperature_change	39
58	event:cause_to_amalgamate	39
59	event:cause_to_be_dry	39
60	event:cause_to_be_included	39
61	event:cause_to_be_sharp	39
62	event:cause_to_be_wet	39
63	event:cause_to_fragment	39
64	event:cause_to_make_progress	39
65	event:cause_to_resume	39
66	event:cause_to_rot	39
67	event:cause_to_wake	39
68	event:change_accessibility	39
69	event:change_direction	39
70	event:change_of_consistency	39
71	event:change_of_phase	39
72	event:change_of_quantity_of_possession	39
73	event:change_of_temperature	39
74	event:change_operational_state	39
75	event:change_position_on_a_scale	39
76	event:change_posture	39
77	event:change_resistance	39
78	event:corroding	39
79	event:corroding_caused	39
80	event:dough_rising	39
81	event:eclipse	39
82	event:expansion	39
83	event:filling	39
84	event:fire_burning	39
85	event:fire_going_out	39
86	event:fluidic_motion	39
87	event:go_into_shape	39
88	event:grinding	39
89	event:manipulate_into_shape	39
90	event:nuclear_process	39
91	event:processing_materials	39
92	event:putting_out_fire	39
93	event:rejuvenation	39
94	event:removing	39
95	event:reshaping	39
96	event:rotting	39
97	event:soaking	39
98	event:transition_to_a_quality	39
99	event:transition_to_a_situation	39
100	event:transition_to_state	39
101	event:undergo_change	39
102	event:undergo_transformation	39
103	process:change_of_state	39
104	event:creation	40
105	event:building	40
106	event:coming_to_be	40
107	event:cooking_creation	40
108	event:create_physical_artwork	40
109	event:create_representation	40
110	event:creating	40
111	event:intentionally_create	40
112	event:knot_creation	40
113	event:manufacturing	40
114	event:planting	40
115	event:product_development	40
116	event:publishing	40
117	event:recording	40
118	event:text_creation	40
119	process:creation	40
120	event:destruction	41
121	event:abandonment	41
122	event:breaking_apart	41
123	event:breaking_off	41
124	event:destroying	41
125	event:detonate_explosive	41
126	event:endangering	41
127	event:erasing	41
128	event:render_nonfunctional	41
129	event:thwarting	41
130	process:destruction	41
131	event:collection	42
132	event:amalgamation	42
133	event:amassing	42
134	event:assemble	42
135	event:gathering_up	42
136	event:proliferating_in_number	42
137	process:collection	42
138	event:death	43
139	event:killing	43
140	event:sacrificing_for	43
141	process:killing	43
142	event:placement	44
143	event:arranging	44
144	event:locating	44
145	event:passing	44
146	event:placing	44
147	event:setting_out	44
148	event:storing	44
149	process:placement	44
150	event:replacement	45
151	event:replacing	45
152	event:take_place_of	45
153	process:replacement	45
154	event:initiation	46
155	event:activity_start	46
156	event:activity_ongoing	46
157	event:process_start	46
158	event:process_continue	46
159	process:initiation	46
160	process:interaction	47
161	event:body_movement	48
162	event:friction	48
163	event:manipulation	48
164	event:rope_manipulation	48
165	process:manipulation	48
166	event:attaching	49
167	event:becoming_attached	49
168	event:being_attached	49
169	process:attaching	49
170	process:biological	50
171	event:breathing	51
172	event:ingestion	51
173	event:ingest_substance	51
174	process:ingestion	51
175	event:body_care	52
176	event:dressing	52
177	event:undressing	52
178	process:body_care	52
179	event:grooming	53
180	process:grooming	53
181	event:birth	54
182	event:giving_birth	54
183	process:birth	54
184	process:motion	55
185	event:arriving	56
186	event:cotheme	56
187	event:departing	56
188	event:light_movement	56
189	event:motion	56
190	event:motion_directional	56
191	event:motion_noise	56
192	event:moving_in_place	56
193	event:ride_vehicle	56
194	event:self_motion	56
195	process:self_motion	56
196	event:caused_motion	57
197	event:bringing	57
198	event:cause_fluidic_motion	57
199	event:cause_motion	57
200	event:cause_to_land	57
201	event:importing	57
202	event:sending	57
203	process:caused_motion	57
204	event:social_judgment	58
205	event:judgment	58
206	event:judgment_communication	58
207	event:judgment_direct_address	58
208	process:social_judgment	58
209	process:competition	59
210	event:attack_and_defense	60
211	event:attack	60
212	event:besieging	60
213	event:cause_harm	60
214	event:defending	60
215	event:hostile_encounter	60
216	event:shoot_projectiles	60
217	process:attack_and_defense	60
218	event:contest	61
219	event:beat_opponent	61
220	event:competition	61
221	event:dominate_competitor	61
222	event:finish_competition	61
223	event:finish_game	61
224	process:contest	61
225	process:function	62
226	event:operate_vehicle	63
227	event:operating_a_system	63
228	event:using	63
229	event:using_resource	63
230	process:using	63
231	event:weather	64
232	event:precipitation	64
233	process:weather	64
234	event:persuasion	65
235	event:attempt_suasion	65
236	event:manipulate_into_doing	65
237	event:suasion	65
238	event:subjective_influence	65
239	event:talking_into	65
240	process:persuasion	65
241	event:termination	66
242	event:activity_finish	66
243	event:activity_pause	66
244	event:activity_stop	66
245	event:cause_to_end	66
246	event:ceasing_to_be	66
247	event:halt	66
248	event:interrupt_process	66
249	event:process_end	66
250	event:process_stop	66
251	event:quitting	66
252	process:termination	66
253	process:task	67
254	event:attempt	68
255	event:education_teaching	68
256	event:exercising	68
257	event:operational_testing	68
258	event:resolve_problem	68
259	event:work	68
260	event:working_a_post	68
261	process:work	68
262	event:communication	70
263	event:communication_conversational	71
264	event:affirm_or_deny	71
265	event:chatting	71
266	event:commitment	71
267	event:communication	71
268	event:discussion	71
269	event:meet_with_response	71
270	event:questioning	71
271	event:request	71
272	event:speak_on_topic	71
273	event:statement	71
274	event:telling	71
275	event:communication_negative	72
276	event:complaining	72
277	event:expressing_publicly	72
278	event:protest	72
279	event:revelation	73
280	event:explaining_the_facts	73
281	event:reporting	73
282	event:reveal_secret	73
283	event:highlighting	74
284	event:convey_importance	74
285	event:emphasizing	74
286	event:heralding	74
287	event:mention	74
288	event:referring_by_name	74
289	event:emotion	75
290	event:emotion_experience	76
291	event:emotion_active	76
292	event:emotion_directed	76
293	event:experiencer_focus	76
294	event:experiencer_obj	76
295	event:desire	77
296	event:desiring	77
297	event:needing	77
298	event:preference	77
299	event:social	78
300	event:social_interaction	79
301	event:attending	79
302	event:becoming_a_member	79
303	event:participation	79
304	event:visiting	79
305	event:assistance	80
306	event:protecting	80
307	event:supporting	80
308	event:dependence	81
309	event:reliance	81
310	event:trust	81
311	event:collaboration	82
312	event:compliance	82
313	event:make_agreement_on_action	82
314	event:sign_agreement	82
315	event:conflict	83
316	event:quarreling	83
317	event:rebellion	83
318	event:taking_sides	83
319	event:employment	84
320	event:being_employed	84
321	event:employing	84
322	event:hiring	84
323	event:occupy_rank	84
324	event:serving_in_capacity	84
325	event:legal_and_control	85
326	event:arrest	85
327	event:deny_or_grant_permission	85
328	event:preventing_or_letting	85
329	event:prohibiting_or_licensing	85
330	event:social_creation	86
331	event:forming_relationships	86
332	event:institutionalization	86
333	event:perception	87
334	event:give_impression	87
335	event:perception_active	87
336	event:perception_body	87
337	event:perception_experience	87
338	event:punctual_perception	87
339	event:tasting	87
340	event:cognition	88
341	event:suspicion	89
342	event:awareness	90
343	event:becoming_aware	90
344	event:certainty	90
345	event:familiarity	90
346	event:grasp	90
347	event:inspection	91
348	event:examination	91
349	event:inspecting	91
350	event:scrutiny	91
351	event:investigation	92
352	event:criminal_investigation	92
353	event:research	92
354	event:verification	92
355	event:categorization	93
356	event:communicate_categorization	93
357	event:labeling	93
358	event:mental_change	94
359	event:cogitation	94
360	event:coming_to_believe	94
361	event:coming_up_with	94
362	event:deciding	94
363	event:expectation	94
364	event:memorization	94
365	event:opinion	94
366	event:remembering_information	94
367	event:seeking	95
368	event:seeking_to_achieve	95
369	event:avoidance	96
370	event:avoiding	96
371	event:dodging	96
372	event:escaping	96
373	event:evading	96
374	event:accord	98
375	event:appointing	98
376	event:change_of_leadership	98
377	event:conferring_benefit	98
378	event:leadership	98
379	event:ratification	98
380	relation:accord	98
381	event:association	99
382	event:compatibility	99
383	event:containing	99
384	event:have_associated	99
385	event:inclusion	99
386	event:similarity	99
387	relation:association	99
388	event:dependency	100
389	event:causation	100
390	event:contingency	100
391	relation:dependency	100
392	event:comparison	101
393	event:differentiation	101
394	event:evaluative_comparison	101
395	event:surpassing	101
396	relation:comparison	101
397	event:borrowing	102
398	event:commerce_buy	102
399	event:commerce_sell	102
400	event:getting	102
401	event:giving	102
402	event:lending	102
403	event:possession	102
404	event:receiving	102
405	event:supply	102
406	relation:possession	102
407	relation:commerce	103
408	event:commerce_billing	104
409	event:billing	104
410	relation:commerce_billing	104
411	event:exchange	105
412	event:exchange_currency	105
413	relation:exchange	105
414	event:economic_value	106
415	event:earnings_and_losses	106
416	event:estimating	106
417	event:expensiveness	106
418	relation:economic_value	106
419	event:condition	108
420	event:being_operational	108
421	event:medical_conditions	108
422	state:condition	108
423	event:configuration	109
424	event:posture	109
425	state:configuration	109
426	event:status	110
427	event:being_in_category	110
428	event:fame	110
429	state:status	110
430	state:locativestate	111
431	event:residency	112
432	event:being_located	112
433	event:residence	112
434	event:temporary_stay	112
435	state:residency	112
\.
COPY public.documents (id, title, created_at, metadata, updated_at) FROM stdin;
old-1	First old document	2026-12-29 15:51:51.757088+00	{"lang": "en"}	2026-12-29 15:51:51.757088+00
old-2	Zweites altes Dokument: 東京	2026-12-29 15:51:51.757088+00	{}	2026-12-29 15:51:51.757088+00
\.
COPY public.global_metadata (id, source, name, formatter, data_type, links_to_document_id, links_to_metadata_id) FROM stdin;
\.
COPY public.jobs (id, name, status, type, user_id, total, completed, failed, metadata, started_at, completed_at, created_at, updated_at) FROM stdin;
1	Old job	Completed	Annotation	old-user	2	2	0	{}	\N	\N	2026-12-29 15:51:51.795957+00	2026-12-29 15:51:51.795957+00
\.
COPY public.kb_entities (id, canonical_name, normalized_name, ontology_id, ontology_path, type_counts, aliases, embedding, cluster_count, mention_count, document_count, created_at, updated_at) FROM stdin;
1	Ada Lovelace	ada lovelace	\N	Person	{}	["Ada Lovelace"]	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	1	1	1	2026-12-29 15:51:51.797469+00	2026-12-29 15:51:51.797469+00
\.
COPY public.kb_entity_aliases (id, kb_entity_id, normalized_alias, blocking_key) FROM stdin;
1	1	ada lovelace	ada
\.
COPY public.kb_entity_mentions (annotation_id, document_id, kb_entity_id, confidence) FROM stdin;
old-1-e	old-1	1	1
\.
COPY public.ontology (id, name, parent_id, description, color, path, properties) FROM stdin;
1	ALL	\N	ALL	RED	ALL	{}
2	Entity	1	Processes are dynamic, unfolding happenings that involve change, activity, or transformation over time.	ROSE	ALL.Entity	{"includeInKb": {"value": false, "display": true, "inherit": true, "dataType": "boolean"}}
3	Physical	2	An entity that is tangible, spatial, and has matter.	ROSE	ALL.Entity.Physical	{}
4	Animate	3	A physical entity that is living and sentient.	BLUE	ALL.Entity.Physical.Animate	{}
5	Person	4	A human being	STONE	ALL.Entity.Physical.Animate.Person	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
6	Inanimate	3	A physical entity that is a non-living object or location.	GREEN	ALL.Entity.Physical.Inanimate	{}
7	Spatial_Geographic	6	Am inanimate entity that is a location.	LIME	ALL.Entity.Physical.Inanimate.Spatial_Geographic	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
8	Geo_Political_Entity	7	A geographical area governed by a specific political structure and possesses the authority to make decisions affecting its population and territory.	RED	ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity	{"isAgentive": {"value": true, "display": false, "inherit": true, "dataType": "boolean"}}
9	Location	7	Physical places, such as cities, countries, or landmarks.	FUCHSIA	ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location	{}
10	Facility	7	A place, building, or piece of equipment established to serve a specific purpose or function.	PURPLE	ALL.Entity.Physical.Inanimate.Spatial_Geographic.Facility	{}
11	Artifact	6	Am inanimate entity that is made by humans.	INDIGO	ALL.Entity.Physical.Inanimate.Artifact	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
12	Product	11	Objects made by humans for sale or use.	TEAL	ALL.Entity.Physical.Inanimate.Artifact.Product	{}
13	Abstract	2	An entity that is intangible, conceptual, or social constructs	YELLOW	ALL.Entity.Abstract	{}
14	Social_And_Collective	13	An abstract entity that are groups or constructs of people.	FUCHSIA	ALL.Entity.Abstract.Social_And_Collective	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
15	Organization	14	Corporations, agencies, religious groups, political parties, academic institutions, and other formally organized bodies of people, excluding individual humans or physical buildings.	TEAL	ALL.Entity.Abstract.Social_And_Collective.Organization	{}
16	NORP	14	Identifies people or groups defined by their shared heritage, faith, or political affiliation, as well as the adjectival forms of these identities.	ORANGE	ALL.Entity.Abstract.Social_And_Collective.NORP	{}
17	Nationality	16	The legal status or formal,,membership a person holds in a specific nation-state or country, usually acquired through birth, descent, or naturalization, which identifies them as a citizen of that country	RED	ALL.Entity.Abstract.Social_And_Collective.NORP.Nationality	{}
18	Religious_Group	16	A collection of individuals united by shared beliefs, doctrines, practices, or rituals centered around a common faith or spiritual tradition.	GREEN	ALL.Entity.Abstract.Social_And_Collective.NORP.Religious_Group	{}
19	Political_Group	16	Organized association of individuals, such as a political party or coalition, that shares similar ideological views, promotes specific policies, and works to influence government or win public office.	CYAN	ALL.Entity.Abstract.Social_And_Collective.NORP.Political_Group	{}
20	Temporal_And_Occurrence	13	An abstract entity for time-bound concepts.	STONE	ALL.Entity.Abstract.Temporal_And_Occurrence	{}
21	Date	20	Absolute or relative points in time, as well as durations more than 24 hours.	YELLOW	ALL.Entity.Abstract.Temporal_And_Occurrence.Date	{}
22	Time	20	Specific points in time or durations that represent a period of less than 24 hours.	SKYBLUE	ALL.Entity.Abstract.Temporal_And_Occurrence.Time	{}
23	Value_And_Quantification	13	An abstract entity for measurements and numbers.	ROSE	ALL.Entity.Abstract.Value_And_Quantification	{}
24	Money	23	Monetary values, including both the numerical amount and the specific currency unit or symbol.	SLATE	ALL.Entity.Abstract.Value_And_Quantification.Money	{}
25	Quantity	23	Measurements of physical dimensions such as weight, distance, area, or volume, typically expressed as a number followed by a unit.	FUCHSIA	ALL.Entity.Abstract.Value_And_Quantification.Quantity	{}
26	Percent	23	Percentage values and ratios.	GRAY	ALL.Entity.Abstract.Value_And_Quantification.Percent	{}
27	Cardinal	23	Numerals, whole numbers, or fractions that represent a count of items but do not fall into other specific categories like dates, times, or money.	INDIGO	ALL.Entity.Abstract.Value_And_Quantification.Cardinal	{}
28	Ordinal	23	Numbers that indicate a position or rank within a defined sequence rather than a quantity.	EMERALD	ALL.Entity.Abstract.Value_And_Quantification.Ordinal	{}
29	Intellectual_And_Systemic	13	An abstract entity for ideas, laws, and creations.	LIME	ALL.Entity.Abstract.Intellectual_And_Systemic	{}
30	Work_Of_Art	29	Named titles of creative human productions, including books, movies, songs, television shows, paintings, and plays.	PURPLE	ALL.Entity.Abstract.Intellectual_And_Systemic.Work_Of_Art	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
31	Law	29	Named legal documents, treaties, acts, or amendments that have been formally codified into law.	SKYBLUE	ALL.Entity.Abstract.Intellectual_And_Systemic.Law	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
32	Language	29	Names of specific spoken or written languages and their dialects.	CYAN	ALL.Entity.Abstract.Intellectual_And_Systemic.Language	{}
77	Desire	75	Experiences of wanting or needing.	ROSE	ALL.Event.Emotion.Desire	{}
78	Social	69	Interactions, relationships, or roles.	STONE	ALL.Event.Social	{}
33	Digital_Identifier	29	A standardized sequence of characters or symbols used to uniquely reference, address, or categorize an entity, resource, or concept within a specific digital namespace or protocol.	CYAN	ALL.Entity.Abstract.Intellectual_And_Systemic.Digital_Identifier	{"ml_tagged": {"value": false, "display": false, "inherit": true, "dataType": "boolean"}}
34	Handle	33	A unique alphanumeric identifier, typically prefixed by a specific symbol (such as '@'), representing a specific user account, persona, or organization within a social platform or communication system.	ORANGE	ALL.Entity.Abstract.Intellectual_And_Systemic.Digital_Identifier.Handle	{"includeInKb": {"value": true, "display": true, "inherit": true, "dataType": "boolean"}}
35	Tag	33	A string of characters, typically prefixed by a symbol (such as '#'), acting as a non-hierarchical keyword or metadata label assigned to information to describe its topic, theme, or context.	PURPLE	ALL.Entity.Abstract.Intellectual_And_Systemic.Digital_Identifier.Tag	{}
36	Locator	33	A structured character string that functions as a reference to a web resource, specifying its location on a computer network and a mechanism for retrieving it.	PURPLE	ALL.Entity.Abstract.Intellectual_And_Systemic.Digital_Identifier.Locator	{}
37	Process	1	Processes are dynamic, unfolding happenings that involve change, activity, or transformation over time.	CYAN	ALL.Process	{}
38	Change	37	Represents transformations in state, structure, form, or function.	LIME	ALL.Process.Change	{}
39	Change_of_state	38	Changes that modify an entity's physical, functional, or abstract state.	LIME	ALL.Process.Change.Change_of_state	{}
40	Creation	38	Processes that bring new entities, structures, or configurations into existence.	GREEN	ALL.Process.Change.Creation	{}
41	Destruction	38	Processes that degrade, dismantle, or eliminate an entity or its functionality.	GREEN	ALL.Process.Change.Destruction	{}
42	Collection	38	Actions that gather items into a single location or group.	EMERALD	ALL.Process.Change.Collection	{}
43	Killing	38	A subtype of destruction involving termination of life.	ROSE	ALL.Process.Change.Killing	{}
44	Placement	38	Processes that relocate or position items.	STONE	ALL.Process.Change.Placement	{}
45	Replacement	38	Processes that remove one entity and substitute another.	YELLOW	ALL.Process.Change.Replacement	{}
46	Initiation	38	Processes that start, launch, or resume an activity or process.	LIME	ALL.Process.Change.Initiation	{}
47	Interaction	37	Physical or mechanical actions in which an agent manipulates objects.	RED	ALL.Process.Interaction	{}
48	Manipulation	47	Hands-on interaction altering object configuration.	ROSE	ALL.Process.Interaction.Manipulation	{}
49	Attaching	47	Processes that fasten or connect entities.	GREEN	ALL.Process.Interaction.Attaching	{}
50	Biological	37	Processes grounded in bodily function or physiological needs.	TEAL	ALL.Process.Biological	{}
51	Ingestion	50	Taking substances into the body.	ORANGE	ALL.Process.Biological.Ingestion	{}
52	Body_care	50	Actions maintaining bodily condition.	PINK	ALL.Process.Biological.Body_care	{}
53	Grooming	50	Maintenance of personal appearance.	YELLOW	ALL.Process.Biological.Grooming	{}
54	Birth	50	Biological reproduction and giving birth.	SKYBLUE	ALL.Process.Biological.Birth	{}
55	Motion	37	Processes involving movement or displacement.	PINK	ALL.Process.Motion	{}
56	Self_motion	55	Movement or travel of an entity from one place to another.	YELLOW	ALL.Process.Motion.Self_motion	{}
57	Caused_motion	55	Movement caused by an external agent.	LIME	ALL.Process.Motion.Caused_motion	{}
58	Social_judgment	37	Assigning social roles or evaluations.	ORANGE	ALL.Process.Social_judgment	{}
59	Competition	37	Adversarial struggles for advantage.	RED	ALL.Process.Competition	{}
60	Attack_and_Defense	59	Combative, violent, or defensive encounters.	CYAN	ALL.Process.Competition.Attack_and_Defense	{}
61	Contest	59	Structured competitive games or matches.	TEAL	ALL.Process.Competition.Contest	{}
62	Function	37	Operational use or functionality of tools.	SLATE	ALL.Process.Function	{}
63	Using	62	Employing a resource to achieve a goal.	STONE	ALL.Process.Function.Using	{}
64	Weather	37	Environmental atmospheric processes.	INDIGO	ALL.Process.Weather	{}
65	Persuasion	37	Influencing someone to perform an action.	BLUE	ALL.Process.Persuasion	{}
66	Termination	37	Processes ending or pausing states, activities, or relationships.	EMERALD	ALL.Process.Termination	{}
67	Task	37	Intentional structured activity.	BLUE	ALL.Process.Task	{}
68	Work	67	Sustained activity aimed at objectives.	PURPLE	ALL.Process.Task.Work	{}
69	Event	1	Temporally bounded occurrences.	INDIGO	ALL.Event	{}
70	Communication	69	Events transmitting information.	TEAL	ALL.Event.Communication	{}
71	Communication_conversational	70	Statements, requests, questions, and interactive communication.	AMBER	ALL.Event.Communication.Communication_conversational	{}
72	Communication_negative	70	Expressions of dissatisfaction or protest.	STONE	ALL.Event.Communication.Communication_negative	{}
73	Revelation	70	Revealing or reporting information.	ROSE	ALL.Event.Communication.Revelation	{}
74	Highlighting	70	Drawing attention to or referencing information.	INDIGO	ALL.Event.Communication.Highlighting	{}
75	Emotion	69	Affective states or reactions.	INDIGO	ALL.Event.Emotion	{}
76	Emotion_experience	75	Experiencing or expressing an emotional reaction.	CYAN	ALL.Event.Emotion.Emotion_experience	{}
79	Social_interaction	78	General interpersonal behavior and participation.	BLUE	ALL.Event.Social.Social_interaction	{}
80	Assistance	78	Helping, supporting, or protecting another entity.	SKYBLUE	ALL.Event.Social.Assistance	{}
81	Dependence	78	Events of reliance or trust.	PINK	ALL.Event.Social.Dependence	{}
82	Collaboration	78	Joint cooperative activity or compliance.	BLUE	ALL.Event.Social.Collaboration	{}
83	Conflict	78	Non-military oppositional encounters or disputes.	INDIGO	ALL.Event.Social.Conflict	{}
84	Employment	78	Hiring or job-related events.	FUCHSIA	ALL.Event.Social.Employment	{}
85	Legal_and_Control	78	Enforcement, permission, prohibition, or prevention.	LIME	ALL.Event.Social.Legal_and_Control	{}
86	Social_creation	78	Formation of social relationships or institutions.	FUCHSIA	ALL.Event.Social.Social_creation	{}
87	Perception	69	Acquiring sensory information or giving an impression.	YELLOW	ALL.Event.Perception	{}
88	Cognition	69	Mental processes such as evaluation, belief, and inquiry.	YELLOW	ALL.Event.Cognition	{}
89	Suspicion	88	Doubting or mistrusting.	RED	ALL.Event.Cognition.Suspicion	{}
90	Awareness	88	Becoming conscious of or understanding something.	BLUE	ALL.Event.Cognition.Awareness	{}
91	Inspection	88	Examining to gather information.	GRAY	ALL.Event.Cognition.Inspection	{}
92	Investigation	88	Systematic inquiry.	GRAY	ALL.Event.Cognition.Investigation	{}
93	Categorization	88	Assigning items to categories.	FUCHSIA	ALL.Event.Cognition.Categorization	{}
94	Mental_change	88	Shifts in belief, decision, opinion, or ideation.	BLUE	ALL.Event.Cognition.Mental_change	{}
95	Seeking	88	Searching for information or goals.	SKYBLUE	ALL.Event.Cognition.Seeking	{}
96	Avoidance	69	Deliberate evasion of undesired outcomes.	INDIGO	ALL.Event.Avoidance	{}
97	Relation	1	Ownership, leadership, causal, or economic relations.	TEAL	ALL.Relation	{}
98	Accord	97	Relations based on granting power, leadership, status, or recognition.	YELLOW	ALL.Relation.Accord	{}
99	Association	97	Relations based on inclusion, containment, or similarity.	PINK	ALL.Relation.Association	{}
100	Dependency	97	Causal or contingent relations between events.	LIME	ALL.Relation.Dependency	{}
101	Comparison	97	Relations based on relative qualities.	AMBER	ALL.Relation.Comparison	{}
102	Possession	97	Ownership, transfer, or supply of goods and assets.	EMERALD	ALL.Relation.Possession	{}
103	Commerce	97	Monetary or transactional exchange.	PURPLE	ALL.Relation.Commerce	{}
104	Commerce_billing	103	Issuing or processing bills.	ORANGE	ALL.Relation.Commerce.Commerce_billing	{}
105	Exchange	103	Reciprocal transfer of goods.	SLATE	ALL.Relation.Commerce.Exchange	{}
106	Economic_value	103	Estimating price, worth, or earnings.	SLATE	ALL.Relation.Commerce.Economic_value	{}
107	State	1	Static conditions and locative states.	GRAY	ALL.State	{}
108	Condition	107	Operational or health state of an entity.	CYAN	ALL.State.Condition	{}
109	Configuration	107	Physical posture or arrangement.	PINK	ALL.State.Configuration	{}
110	Status	107	Category membership or social standing.	ORANGE	ALL.State.Status	{}
111	LocativeState	107	Situating an entity in space.	ORANGE	ALL.State.LocativeState	{}
112	Residency	111	Long-term or habitual location.	AMBER	ALL.State.LocativeState.Residency	{}
\.
COPY public.sentence_topics (document_id, sentence_id, topic_id, similarity) FROM stdin;
old-1	old-1-s	1	0.9
\.
COPY public.text_annotations_part_0 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_1 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_2 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
old-1-e	Ada Lovelace	Ada Lovelace	ada lovelace	0	12	entity	Person	old	entity	0	old-1-s	f	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	{}	2026-12-29 15:51:51.790319+00	2026-12-29 15:51:51.790319+00	old-1	old-1-text
\.
COPY public.text_annotations_part_3 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
old-1-s	Ada Lovelace lived in London.	Ada Lovelace lived in London.	ada lovelace lived in london.	0	29	sentence	sentence	old	sentence	0	old-1-s	f	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	{}	2026-12-29 15:51:51.790319+00	2026-12-29 15:51:51.790319+00	old-1	old-1-text
\.
COPY public.text_annotations_part_4 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
old-2-s	東京は日本の首都です。	東京は日本の首都です。	東京は日本の首都です。	0	11	sentence	sentence	old	sentence	0	old-2-s	f	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	{}	2026-12-29 15:51:51.790319+00	2026-12-29 15:51:51.790319+00	old-2	old-2-text
\.
COPY public.text_annotations_part_5 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_6 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_7 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_8 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.text_annotations_part_9 (id, content, cleaned, normalized, start, "end", type, value, source, mapping, sentence_index, sentence_id, is_stopword, embedding, metadata, created_at, updated_at, document_id, owner_id) FROM stdin;
\.
COPY public.texts (id, content, embedding, metadata, created_at, updated_at, document_id) FROM stdin;
old-1-text	Ada Lovelace lived in London.	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	{}	2026-12-29 15:51:51.758129+00	2026-12-29 15:51:51.758129+00	old-1
old-2-text	東京は日本の首都です。	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	{}	2026-12-29 15:51:51.758129+00	2026-12-29 15:51:51.758129+00	old-2
\.
COPY public.topics (id, name, is_fixed, embedding, sentence_count, document_count, created_at, updated_at) FROM stdin;
1	Old topic	f	[0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793,0.049987793]	2	2	2026-12-29 15:51:51.796402+00	2026-12-29 15:51:51.796402+00
\.
SELECT pg_catalog.setval('public.annotation_ontology_mappings_id_seq', 435, true);
SELECT pg_catalog.setval('public.jobs_id_seq', 1, true);
SELECT pg_catalog.setval('public.kb_entities_id_seq', 1, true);
SELECT pg_catalog.setval('public.kb_entity_aliases_id_seq', 1, true);
SELECT pg_catalog.setval('public.ontology_id_seq', 112, true);
SELECT pg_catalog.setval('public.topics_id_seq', 1, true);
ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);
ALTER TABLE ONLY public.annotation_ontology_mappings
    ADD CONSTRAINT annotation_ontology_mappings_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.global_metadata
    ADD CONSTRAINT global_metadata_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.kb_entities
    ADD CONSTRAINT kb_entities_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.kb_entity_aliases
    ADD CONSTRAINT kb_entity_aliases_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.kb_entity_mentions
    ADD CONSTRAINT kb_entity_mentions_pkey PRIMARY KEY (annotation_id);
ALTER TABLE ONLY public.ontology
    ADD CONSTRAINT ontology_name_key UNIQUE (name);
ALTER TABLE ONLY public.ontology
    ADD CONSTRAINT ontology_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.sentence_topics
    ADD CONSTRAINT sentence_topics_pkey PRIMARY KEY (sentence_id, topic_id);
ALTER TABLE ONLY public.text_annotations
    ADD CONSTRAINT text_annotations_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_0
    ADD CONSTRAINT text_annotations_part_0_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_1
    ADD CONSTRAINT text_annotations_part_1_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_2
    ADD CONSTRAINT text_annotations_part_2_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_3
    ADD CONSTRAINT text_annotations_part_3_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_4
    ADD CONSTRAINT text_annotations_part_4_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_5
    ADD CONSTRAINT text_annotations_part_5_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_6
    ADD CONSTRAINT text_annotations_part_6_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_7
    ADD CONSTRAINT text_annotations_part_7_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_8
    ADD CONSTRAINT text_annotations_part_8_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.text_annotations_part_9
    ADD CONSTRAINT text_annotations_part_9_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.texts
    ADD CONSTRAINT texts_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.topics
    ADD CONSTRAINT topics_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.annotation_ontology_mappings
    ADD CONSTRAINT uniq_annotation_ontology_mapping_ontology_id UNIQUE (mapping, ontology_id);
ALTER TABLE ONLY public.kb_entity_aliases
    ADD CONSTRAINT uq_kb_entity_aliases_entity_blocking_key UNIQUE (kb_entity_id, blocking_key);
CREATE INDEX idx_documents_metadata_gin_idx ON public.documents USING gin (metadata jsonb_path_ops);
CREATE UNIQUE INDEX idx_global_metadata_source_name ON public.global_metadata USING btree (source, name);
CREATE INDEX idx_kb_entities_canonical_name_fts ON public.kb_entities USING pgroonga (canonical_name) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX idx_kb_entities_embedding_hnsw ON public.kb_entities USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX idx_ontology_path ON public.ontology USING gist (path);
CREATE INDEX idx_ontology_properties ON public.ontology USING gin (properties);
CREATE INDEX idx_sentence_topics_document_id ON public.sentence_topics USING btree (document_id);
CREATE INDEX idx_sentence_topics_topic_id ON public.sentence_topics USING btree (topic_id);
CREATE INDEX idx_text_annotations_content_fts ON ONLY public.text_annotations USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX idx_text_annotations_embedding_hnsw ON ONLY public.text_annotations USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX idx_text_annotations_metadata_gin_idx ON ONLY public.text_annotations USING gin (metadata jsonb_path_ops);
CREATE INDEX idx_text_annotations_normalized_fts ON ONLY public.text_annotations USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX idx_texts_content_fts ON public.texts USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX idx_texts_embedding_hnsw ON public.texts USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX idx_texts_metadata_gin_idx ON public.texts USING gin (metadata jsonb_path_ops);
CREATE INDEX idx_topics_embedding_hnsw ON public.topics USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX ix_annotation_ontology_mappings_id ON public.annotation_ontology_mappings USING btree (id);
CREATE INDEX ix_annotation_ontology_mappings_mapping ON public.annotation_ontology_mappings USING btree (mapping);
CREATE INDEX ix_annotation_ontology_mappings_ontology_id ON public.annotation_ontology_mappings USING btree (ontology_id);
CREATE INDEX ix_documents_id ON public.documents USING btree (id);
CREATE INDEX ix_global_metadata_links_to_metadata_id ON public.global_metadata USING btree (links_to_metadata_id);
CREATE INDEX ix_jobs_name ON public.jobs USING btree (name);
CREATE INDEX ix_jobs_status ON public.jobs USING btree (status);
CREATE INDEX ix_jobs_type ON public.jobs USING btree (type);
CREATE INDEX ix_jobs_user_id ON public.jobs USING btree (user_id);
CREATE INDEX ix_kb_entities_normalized_name ON public.kb_entities USING btree (normalized_name);
CREATE INDEX ix_kb_entities_ontology_id ON public.kb_entities USING btree (ontology_id);
CREATE INDEX ix_kb_entities_ontology_path ON public.kb_entities USING btree (ontology_path);
CREATE INDEX ix_kb_entity_aliases_blocking_key ON public.kb_entity_aliases USING btree (blocking_key);
CREATE INDEX ix_kb_entity_aliases_kb_entity_id ON public.kb_entity_aliases USING btree (kb_entity_id);
CREATE INDEX ix_kb_entity_mentions_document_id ON public.kb_entity_mentions USING btree (document_id);
CREATE INDEX ix_kb_entity_mentions_kb_entity_id ON public.kb_entity_mentions USING btree (kb_entity_id);
CREATE INDEX ix_ontology_id ON public.ontology USING btree (id);
CREATE INDEX ix_ontology_parent_id ON public.ontology USING btree (parent_id);
CREATE INDEX ix_text_annotations_agent_coref_text ON ONLY public.text_annotations USING btree (agent_coref_text);
CREATE INDEX ix_text_annotations_agent_text ON ONLY public.text_annotations USING btree (agent_text);
CREATE INDEX ix_text_annotations_complement_coref_text ON ONLY public.text_annotations USING btree (complement_coref_text);
CREATE INDEX ix_text_annotations_complement_text ON ONLY public.text_annotations USING btree (complement_text);
CREATE INDEX ix_text_annotations_document_id ON ONLY public.text_annotations USING btree (document_id);
CREATE INDEX ix_text_annotations_id ON ONLY public.text_annotations USING btree (id);
CREATE INDEX ix_text_annotations_is_stopword ON ONLY public.text_annotations USING btree (is_stopword);
CREATE INDEX ix_text_annotations_location_text ON ONLY public.text_annotations USING btree (location_text);
CREATE INDEX ix_text_annotations_mapping ON ONLY public.text_annotations USING btree (mapping);
CREATE INDEX ix_text_annotations_normalized ON ONLY public.text_annotations USING btree (normalized);
CREATE INDEX ix_text_annotations_owner_id ON ONLY public.text_annotations USING btree (owner_id);
CREATE INDEX ix_text_annotations_patient_coref_text ON ONLY public.text_annotations USING btree (patient_coref_text);
CREATE INDEX ix_text_annotations_patient_text ON ONLY public.text_annotations USING btree (patient_text);
CREATE INDEX ix_text_annotations_sentence_id ON ONLY public.text_annotations USING btree (sentence_id);
CREATE INDEX ix_text_annotations_sentence_non_stopword_hnsw ON ONLY public.text_annotations USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX ix_text_annotations_time_text ON ONLY public.text_annotations USING btree (time_text);
CREATE INDEX ix_text_annotations_type ON ONLY public.text_annotations USING btree (type);
CREATE INDEX ix_texts_document_id ON public.texts USING btree (document_id);
CREATE INDEX ix_texts_id ON public.texts USING btree (id);
CREATE INDEX text_annotations_part_0_agent_coref_text_idx ON public.text_annotations_part_0 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_0_agent_text_idx ON public.text_annotations_part_0 USING btree (agent_text);
CREATE INDEX text_annotations_part_0_complement_coref_text_idx ON public.text_annotations_part_0 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_0_complement_text_idx ON public.text_annotations_part_0 USING btree (complement_text);
CREATE INDEX text_annotations_part_0_content_idx ON public.text_annotations_part_0 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_0_document_id_idx ON public.text_annotations_part_0 USING btree (document_id);
CREATE INDEX text_annotations_part_0_embedding_idx ON public.text_annotations_part_0 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_0_embedding_idx1 ON public.text_annotations_part_0 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_0_id_idx ON public.text_annotations_part_0 USING btree (id);
CREATE INDEX text_annotations_part_0_is_stopword_idx ON public.text_annotations_part_0 USING btree (is_stopword);
CREATE INDEX text_annotations_part_0_location_text_idx ON public.text_annotations_part_0 USING btree (location_text);
CREATE INDEX text_annotations_part_0_mapping_idx ON public.text_annotations_part_0 USING btree (mapping);
CREATE INDEX text_annotations_part_0_metadata_idx ON public.text_annotations_part_0 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_0_normalized_idx ON public.text_annotations_part_0 USING btree (normalized);
CREATE INDEX text_annotations_part_0_normalized_idx1 ON public.text_annotations_part_0 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_0_owner_id_idx ON public.text_annotations_part_0 USING btree (owner_id);
CREATE INDEX text_annotations_part_0_patient_coref_text_idx ON public.text_annotations_part_0 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_0_patient_text_idx ON public.text_annotations_part_0 USING btree (patient_text);
CREATE INDEX text_annotations_part_0_sentence_id_idx ON public.text_annotations_part_0 USING btree (sentence_id);
CREATE INDEX text_annotations_part_0_time_text_idx ON public.text_annotations_part_0 USING btree (time_text);
CREATE INDEX text_annotations_part_0_type_idx ON public.text_annotations_part_0 USING btree (type);
CREATE INDEX text_annotations_part_1_agent_coref_text_idx ON public.text_annotations_part_1 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_1_agent_text_idx ON public.text_annotations_part_1 USING btree (agent_text);
CREATE INDEX text_annotations_part_1_complement_coref_text_idx ON public.text_annotations_part_1 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_1_complement_text_idx ON public.text_annotations_part_1 USING btree (complement_text);
CREATE INDEX text_annotations_part_1_content_idx ON public.text_annotations_part_1 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_1_document_id_idx ON public.text_annotations_part_1 USING btree (document_id);
CREATE INDEX text_annotations_part_1_embedding_idx ON public.text_annotations_part_1 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_1_embedding_idx1 ON public.text_annotations_part_1 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_1_id_idx ON public.text_annotations_part_1 USING btree (id);
CREATE INDEX text_annotations_part_1_is_stopword_idx ON public.text_annotations_part_1 USING btree (is_stopword);
CREATE INDEX text_annotations_part_1_location_text_idx ON public.text_annotations_part_1 USING btree (location_text);
CREATE INDEX text_annotations_part_1_mapping_idx ON public.text_annotations_part_1 USING btree (mapping);
CREATE INDEX text_annotations_part_1_metadata_idx ON public.text_annotations_part_1 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_1_normalized_idx ON public.text_annotations_part_1 USING btree (normalized);
CREATE INDEX text_annotations_part_1_normalized_idx1 ON public.text_annotations_part_1 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_1_owner_id_idx ON public.text_annotations_part_1 USING btree (owner_id);
CREATE INDEX text_annotations_part_1_patient_coref_text_idx ON public.text_annotations_part_1 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_1_patient_text_idx ON public.text_annotations_part_1 USING btree (patient_text);
CREATE INDEX text_annotations_part_1_sentence_id_idx ON public.text_annotations_part_1 USING btree (sentence_id);
CREATE INDEX text_annotations_part_1_time_text_idx ON public.text_annotations_part_1 USING btree (time_text);
CREATE INDEX text_annotations_part_1_type_idx ON public.text_annotations_part_1 USING btree (type);
CREATE INDEX text_annotations_part_2_agent_coref_text_idx ON public.text_annotations_part_2 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_2_agent_text_idx ON public.text_annotations_part_2 USING btree (agent_text);
CREATE INDEX text_annotations_part_2_complement_coref_text_idx ON public.text_annotations_part_2 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_2_complement_text_idx ON public.text_annotations_part_2 USING btree (complement_text);
CREATE INDEX text_annotations_part_2_content_idx ON public.text_annotations_part_2 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_2_document_id_idx ON public.text_annotations_part_2 USING btree (document_id);
CREATE INDEX text_annotations_part_2_embedding_idx ON public.text_annotations_part_2 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_2_embedding_idx1 ON public.text_annotations_part_2 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_2_id_idx ON public.text_annotations_part_2 USING btree (id);
CREATE INDEX text_annotations_part_2_is_stopword_idx ON public.text_annotations_part_2 USING btree (is_stopword);
CREATE INDEX text_annotations_part_2_location_text_idx ON public.text_annotations_part_2 USING btree (location_text);
CREATE INDEX text_annotations_part_2_mapping_idx ON public.text_annotations_part_2 USING btree (mapping);
CREATE INDEX text_annotations_part_2_metadata_idx ON public.text_annotations_part_2 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_2_normalized_idx ON public.text_annotations_part_2 USING btree (normalized);
CREATE INDEX text_annotations_part_2_normalized_idx1 ON public.text_annotations_part_2 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_2_owner_id_idx ON public.text_annotations_part_2 USING btree (owner_id);
CREATE INDEX text_annotations_part_2_patient_coref_text_idx ON public.text_annotations_part_2 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_2_patient_text_idx ON public.text_annotations_part_2 USING btree (patient_text);
CREATE INDEX text_annotations_part_2_sentence_id_idx ON public.text_annotations_part_2 USING btree (sentence_id);
CREATE INDEX text_annotations_part_2_time_text_idx ON public.text_annotations_part_2 USING btree (time_text);
CREATE INDEX text_annotations_part_2_type_idx ON public.text_annotations_part_2 USING btree (type);
CREATE INDEX text_annotations_part_3_agent_coref_text_idx ON public.text_annotations_part_3 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_3_agent_text_idx ON public.text_annotations_part_3 USING btree (agent_text);
CREATE INDEX text_annotations_part_3_complement_coref_text_idx ON public.text_annotations_part_3 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_3_complement_text_idx ON public.text_annotations_part_3 USING btree (complement_text);
CREATE INDEX text_annotations_part_3_content_idx ON public.text_annotations_part_3 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_3_document_id_idx ON public.text_annotations_part_3 USING btree (document_id);
CREATE INDEX text_annotations_part_3_embedding_idx ON public.text_annotations_part_3 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_3_embedding_idx1 ON public.text_annotations_part_3 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_3_id_idx ON public.text_annotations_part_3 USING btree (id);
CREATE INDEX text_annotations_part_3_is_stopword_idx ON public.text_annotations_part_3 USING btree (is_stopword);
CREATE INDEX text_annotations_part_3_location_text_idx ON public.text_annotations_part_3 USING btree (location_text);
CREATE INDEX text_annotations_part_3_mapping_idx ON public.text_annotations_part_3 USING btree (mapping);
CREATE INDEX text_annotations_part_3_metadata_idx ON public.text_annotations_part_3 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_3_normalized_idx ON public.text_annotations_part_3 USING btree (normalized);
CREATE INDEX text_annotations_part_3_normalized_idx1 ON public.text_annotations_part_3 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_3_owner_id_idx ON public.text_annotations_part_3 USING btree (owner_id);
CREATE INDEX text_annotations_part_3_patient_coref_text_idx ON public.text_annotations_part_3 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_3_patient_text_idx ON public.text_annotations_part_3 USING btree (patient_text);
CREATE INDEX text_annotations_part_3_sentence_id_idx ON public.text_annotations_part_3 USING btree (sentence_id);
CREATE INDEX text_annotations_part_3_time_text_idx ON public.text_annotations_part_3 USING btree (time_text);
CREATE INDEX text_annotations_part_3_type_idx ON public.text_annotations_part_3 USING btree (type);
CREATE INDEX text_annotations_part_4_agent_coref_text_idx ON public.text_annotations_part_4 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_4_agent_text_idx ON public.text_annotations_part_4 USING btree (agent_text);
CREATE INDEX text_annotations_part_4_complement_coref_text_idx ON public.text_annotations_part_4 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_4_complement_text_idx ON public.text_annotations_part_4 USING btree (complement_text);
CREATE INDEX text_annotations_part_4_content_idx ON public.text_annotations_part_4 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_4_document_id_idx ON public.text_annotations_part_4 USING btree (document_id);
CREATE INDEX text_annotations_part_4_embedding_idx ON public.text_annotations_part_4 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_4_embedding_idx1 ON public.text_annotations_part_4 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_4_id_idx ON public.text_annotations_part_4 USING btree (id);
CREATE INDEX text_annotations_part_4_is_stopword_idx ON public.text_annotations_part_4 USING btree (is_stopword);
CREATE INDEX text_annotations_part_4_location_text_idx ON public.text_annotations_part_4 USING btree (location_text);
CREATE INDEX text_annotations_part_4_mapping_idx ON public.text_annotations_part_4 USING btree (mapping);
CREATE INDEX text_annotations_part_4_metadata_idx ON public.text_annotations_part_4 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_4_normalized_idx ON public.text_annotations_part_4 USING btree (normalized);
CREATE INDEX text_annotations_part_4_normalized_idx1 ON public.text_annotations_part_4 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_4_owner_id_idx ON public.text_annotations_part_4 USING btree (owner_id);
CREATE INDEX text_annotations_part_4_patient_coref_text_idx ON public.text_annotations_part_4 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_4_patient_text_idx ON public.text_annotations_part_4 USING btree (patient_text);
CREATE INDEX text_annotations_part_4_sentence_id_idx ON public.text_annotations_part_4 USING btree (sentence_id);
CREATE INDEX text_annotations_part_4_time_text_idx ON public.text_annotations_part_4 USING btree (time_text);
CREATE INDEX text_annotations_part_4_type_idx ON public.text_annotations_part_4 USING btree (type);
CREATE INDEX text_annotations_part_5_agent_coref_text_idx ON public.text_annotations_part_5 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_5_agent_text_idx ON public.text_annotations_part_5 USING btree (agent_text);
CREATE INDEX text_annotations_part_5_complement_coref_text_idx ON public.text_annotations_part_5 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_5_complement_text_idx ON public.text_annotations_part_5 USING btree (complement_text);
CREATE INDEX text_annotations_part_5_content_idx ON public.text_annotations_part_5 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_5_document_id_idx ON public.text_annotations_part_5 USING btree (document_id);
CREATE INDEX text_annotations_part_5_embedding_idx ON public.text_annotations_part_5 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_5_embedding_idx1 ON public.text_annotations_part_5 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_5_id_idx ON public.text_annotations_part_5 USING btree (id);
CREATE INDEX text_annotations_part_5_is_stopword_idx ON public.text_annotations_part_5 USING btree (is_stopword);
CREATE INDEX text_annotations_part_5_location_text_idx ON public.text_annotations_part_5 USING btree (location_text);
CREATE INDEX text_annotations_part_5_mapping_idx ON public.text_annotations_part_5 USING btree (mapping);
CREATE INDEX text_annotations_part_5_metadata_idx ON public.text_annotations_part_5 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_5_normalized_idx ON public.text_annotations_part_5 USING btree (normalized);
CREATE INDEX text_annotations_part_5_normalized_idx1 ON public.text_annotations_part_5 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_5_owner_id_idx ON public.text_annotations_part_5 USING btree (owner_id);
CREATE INDEX text_annotations_part_5_patient_coref_text_idx ON public.text_annotations_part_5 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_5_patient_text_idx ON public.text_annotations_part_5 USING btree (patient_text);
CREATE INDEX text_annotations_part_5_sentence_id_idx ON public.text_annotations_part_5 USING btree (sentence_id);
CREATE INDEX text_annotations_part_5_time_text_idx ON public.text_annotations_part_5 USING btree (time_text);
CREATE INDEX text_annotations_part_5_type_idx ON public.text_annotations_part_5 USING btree (type);
CREATE INDEX text_annotations_part_6_agent_coref_text_idx ON public.text_annotations_part_6 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_6_agent_text_idx ON public.text_annotations_part_6 USING btree (agent_text);
CREATE INDEX text_annotations_part_6_complement_coref_text_idx ON public.text_annotations_part_6 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_6_complement_text_idx ON public.text_annotations_part_6 USING btree (complement_text);
CREATE INDEX text_annotations_part_6_content_idx ON public.text_annotations_part_6 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_6_document_id_idx ON public.text_annotations_part_6 USING btree (document_id);
CREATE INDEX text_annotations_part_6_embedding_idx ON public.text_annotations_part_6 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_6_embedding_idx1 ON public.text_annotations_part_6 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_6_id_idx ON public.text_annotations_part_6 USING btree (id);
CREATE INDEX text_annotations_part_6_is_stopword_idx ON public.text_annotations_part_6 USING btree (is_stopword);
CREATE INDEX text_annotations_part_6_location_text_idx ON public.text_annotations_part_6 USING btree (location_text);
CREATE INDEX text_annotations_part_6_mapping_idx ON public.text_annotations_part_6 USING btree (mapping);
CREATE INDEX text_annotations_part_6_metadata_idx ON public.text_annotations_part_6 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_6_normalized_idx ON public.text_annotations_part_6 USING btree (normalized);
CREATE INDEX text_annotations_part_6_normalized_idx1 ON public.text_annotations_part_6 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_6_owner_id_idx ON public.text_annotations_part_6 USING btree (owner_id);
CREATE INDEX text_annotations_part_6_patient_coref_text_idx ON public.text_annotations_part_6 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_6_patient_text_idx ON public.text_annotations_part_6 USING btree (patient_text);
CREATE INDEX text_annotations_part_6_sentence_id_idx ON public.text_annotations_part_6 USING btree (sentence_id);
CREATE INDEX text_annotations_part_6_time_text_idx ON public.text_annotations_part_6 USING btree (time_text);
CREATE INDEX text_annotations_part_6_type_idx ON public.text_annotations_part_6 USING btree (type);
CREATE INDEX text_annotations_part_7_agent_coref_text_idx ON public.text_annotations_part_7 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_7_agent_text_idx ON public.text_annotations_part_7 USING btree (agent_text);
CREATE INDEX text_annotations_part_7_complement_coref_text_idx ON public.text_annotations_part_7 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_7_complement_text_idx ON public.text_annotations_part_7 USING btree (complement_text);
CREATE INDEX text_annotations_part_7_content_idx ON public.text_annotations_part_7 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_7_document_id_idx ON public.text_annotations_part_7 USING btree (document_id);
CREATE INDEX text_annotations_part_7_embedding_idx ON public.text_annotations_part_7 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_7_embedding_idx1 ON public.text_annotations_part_7 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_7_id_idx ON public.text_annotations_part_7 USING btree (id);
CREATE INDEX text_annotations_part_7_is_stopword_idx ON public.text_annotations_part_7 USING btree (is_stopword);
CREATE INDEX text_annotations_part_7_location_text_idx ON public.text_annotations_part_7 USING btree (location_text);
CREATE INDEX text_annotations_part_7_mapping_idx ON public.text_annotations_part_7 USING btree (mapping);
CREATE INDEX text_annotations_part_7_metadata_idx ON public.text_annotations_part_7 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_7_normalized_idx ON public.text_annotations_part_7 USING btree (normalized);
CREATE INDEX text_annotations_part_7_normalized_idx1 ON public.text_annotations_part_7 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_7_owner_id_idx ON public.text_annotations_part_7 USING btree (owner_id);
CREATE INDEX text_annotations_part_7_patient_coref_text_idx ON public.text_annotations_part_7 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_7_patient_text_idx ON public.text_annotations_part_7 USING btree (patient_text);
CREATE INDEX text_annotations_part_7_sentence_id_idx ON public.text_annotations_part_7 USING btree (sentence_id);
CREATE INDEX text_annotations_part_7_time_text_idx ON public.text_annotations_part_7 USING btree (time_text);
CREATE INDEX text_annotations_part_7_type_idx ON public.text_annotations_part_7 USING btree (type);
CREATE INDEX text_annotations_part_8_agent_coref_text_idx ON public.text_annotations_part_8 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_8_agent_text_idx ON public.text_annotations_part_8 USING btree (agent_text);
CREATE INDEX text_annotations_part_8_complement_coref_text_idx ON public.text_annotations_part_8 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_8_complement_text_idx ON public.text_annotations_part_8 USING btree (complement_text);
CREATE INDEX text_annotations_part_8_content_idx ON public.text_annotations_part_8 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_8_document_id_idx ON public.text_annotations_part_8 USING btree (document_id);
CREATE INDEX text_annotations_part_8_embedding_idx ON public.text_annotations_part_8 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_8_embedding_idx1 ON public.text_annotations_part_8 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_8_id_idx ON public.text_annotations_part_8 USING btree (id);
CREATE INDEX text_annotations_part_8_is_stopword_idx ON public.text_annotations_part_8 USING btree (is_stopword);
CREATE INDEX text_annotations_part_8_location_text_idx ON public.text_annotations_part_8 USING btree (location_text);
CREATE INDEX text_annotations_part_8_mapping_idx ON public.text_annotations_part_8 USING btree (mapping);
CREATE INDEX text_annotations_part_8_metadata_idx ON public.text_annotations_part_8 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_8_normalized_idx ON public.text_annotations_part_8 USING btree (normalized);
CREATE INDEX text_annotations_part_8_normalized_idx1 ON public.text_annotations_part_8 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_8_owner_id_idx ON public.text_annotations_part_8 USING btree (owner_id);
CREATE INDEX text_annotations_part_8_patient_coref_text_idx ON public.text_annotations_part_8 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_8_patient_text_idx ON public.text_annotations_part_8 USING btree (patient_text);
CREATE INDEX text_annotations_part_8_sentence_id_idx ON public.text_annotations_part_8 USING btree (sentence_id);
CREATE INDEX text_annotations_part_8_time_text_idx ON public.text_annotations_part_8 USING btree (time_text);
CREATE INDEX text_annotations_part_8_type_idx ON public.text_annotations_part_8 USING btree (type);
CREATE INDEX text_annotations_part_9_agent_coref_text_idx ON public.text_annotations_part_9 USING btree (agent_coref_text);
CREATE INDEX text_annotations_part_9_agent_text_idx ON public.text_annotations_part_9 USING btree (agent_text);
CREATE INDEX text_annotations_part_9_complement_coref_text_idx ON public.text_annotations_part_9 USING btree (complement_coref_text);
CREATE INDEX text_annotations_part_9_complement_text_idx ON public.text_annotations_part_9 USING btree (complement_text);
CREATE INDEX text_annotations_part_9_content_idx ON public.text_annotations_part_9 USING pgroonga (content) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_9_document_id_idx ON public.text_annotations_part_9 USING btree (document_id);
CREATE INDEX text_annotations_part_9_embedding_idx ON public.text_annotations_part_9 USING hnsw (embedding public.halfvec_cosine_ops) WITH (m='16', ef_construction='64') WHERE (((type)::text = 'sentence'::text) AND (is_stopword IS FALSE));
CREATE INDEX text_annotations_part_9_embedding_idx1 ON public.text_annotations_part_9 USING hnsw (embedding public.halfvec_cosine_ops);
CREATE INDEX text_annotations_part_9_id_idx ON public.text_annotations_part_9 USING btree (id);
CREATE INDEX text_annotations_part_9_is_stopword_idx ON public.text_annotations_part_9 USING btree (is_stopword);
CREATE INDEX text_annotations_part_9_location_text_idx ON public.text_annotations_part_9 USING btree (location_text);
CREATE INDEX text_annotations_part_9_mapping_idx ON public.text_annotations_part_9 USING btree (mapping);
CREATE INDEX text_annotations_part_9_metadata_idx ON public.text_annotations_part_9 USING gin (metadata jsonb_path_ops);
CREATE INDEX text_annotations_part_9_normalized_idx ON public.text_annotations_part_9 USING btree (normalized);
CREATE INDEX text_annotations_part_9_normalized_idx1 ON public.text_annotations_part_9 USING pgroonga (normalized) WITH (tokenizer='TokenBigramSplitSymbolAlphaDigit');
CREATE INDEX text_annotations_part_9_owner_id_idx ON public.text_annotations_part_9 USING btree (owner_id);
CREATE INDEX text_annotations_part_9_patient_coref_text_idx ON public.text_annotations_part_9 USING btree (patient_coref_text);
CREATE INDEX text_annotations_part_9_patient_text_idx ON public.text_annotations_part_9 USING btree (patient_text);
CREATE INDEX text_annotations_part_9_sentence_id_idx ON public.text_annotations_part_9 USING btree (sentence_id);
CREATE INDEX text_annotations_part_9_time_text_idx ON public.text_annotations_part_9 USING btree (time_text);
CREATE INDEX text_annotations_part_9_type_idx ON public.text_annotations_part_9 USING btree (type);
CREATE UNIQUE INDEX uq_jobs_single_active_reannotation ON public.jobs USING btree (type) WHERE ((type = 'Reannotation'::public.job_type_enum) AND ((status = 'Waiting'::public.job_status_enum) OR (status = 'Running'::public.job_status_enum)));
CREATE UNIQUE INDEX uq_jobs_single_running_annotation ON public.jobs USING btree (type) WHERE ((type = 'Annotation'::public.job_type_enum) AND (status = 'Running'::public.job_status_enum));
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_0_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_0_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_0_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_0_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_0_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_0_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_0_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_0_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_0_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_0_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_0_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_0_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_0_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_0_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_0_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_0_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_0_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_0_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_0_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_0_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_0_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_0_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_1_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_1_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_1_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_1_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_1_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_1_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_1_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_1_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_1_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_1_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_1_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_1_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_1_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_1_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_1_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_1_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_1_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_1_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_1_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_1_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_1_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_1_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_2_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_2_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_2_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_2_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_2_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_2_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_2_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_2_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_2_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_2_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_2_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_2_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_2_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_2_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_2_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_2_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_2_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_2_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_2_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_2_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_2_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_2_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_3_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_3_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_3_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_3_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_3_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_3_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_3_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_3_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_3_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_3_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_3_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_3_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_3_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_3_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_3_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_3_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_3_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_3_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_3_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_3_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_3_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_3_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_4_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_4_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_4_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_4_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_4_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_4_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_4_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_4_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_4_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_4_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_4_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_4_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_4_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_4_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_4_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_4_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_4_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_4_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_4_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_4_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_4_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_4_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_5_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_5_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_5_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_5_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_5_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_5_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_5_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_5_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_5_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_5_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_5_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_5_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_5_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_5_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_5_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_5_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_5_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_5_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_5_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_5_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_5_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_5_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_6_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_6_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_6_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_6_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_6_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_6_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_6_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_6_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_6_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_6_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_6_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_6_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_6_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_6_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_6_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_6_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_6_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_6_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_6_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_6_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_6_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_6_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_7_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_7_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_7_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_7_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_7_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_7_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_7_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_7_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_7_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_7_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_7_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_7_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_7_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_7_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_7_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_7_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_7_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_7_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_7_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_7_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_7_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_7_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_8_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_8_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_8_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_8_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_8_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_8_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_8_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_8_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_8_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_8_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_8_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_8_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_8_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_8_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_8_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_8_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_8_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_8_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_8_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_8_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_8_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_8_type_idx;
ALTER INDEX public.ix_text_annotations_agent_coref_text ATTACH PARTITION public.text_annotations_part_9_agent_coref_text_idx;
ALTER INDEX public.ix_text_annotations_agent_text ATTACH PARTITION public.text_annotations_part_9_agent_text_idx;
ALTER INDEX public.ix_text_annotations_complement_coref_text ATTACH PARTITION public.text_annotations_part_9_complement_coref_text_idx;
ALTER INDEX public.ix_text_annotations_complement_text ATTACH PARTITION public.text_annotations_part_9_complement_text_idx;
ALTER INDEX public.idx_text_annotations_content_fts ATTACH PARTITION public.text_annotations_part_9_content_idx;
ALTER INDEX public.ix_text_annotations_document_id ATTACH PARTITION public.text_annotations_part_9_document_id_idx;
ALTER INDEX public.ix_text_annotations_sentence_non_stopword_hnsw ATTACH PARTITION public.text_annotations_part_9_embedding_idx;
ALTER INDEX public.idx_text_annotations_embedding_hnsw ATTACH PARTITION public.text_annotations_part_9_embedding_idx1;
ALTER INDEX public.ix_text_annotations_id ATTACH PARTITION public.text_annotations_part_9_id_idx;
ALTER INDEX public.ix_text_annotations_is_stopword ATTACH PARTITION public.text_annotations_part_9_is_stopword_idx;
ALTER INDEX public.ix_text_annotations_location_text ATTACH PARTITION public.text_annotations_part_9_location_text_idx;
ALTER INDEX public.ix_text_annotations_mapping ATTACH PARTITION public.text_annotations_part_9_mapping_idx;
ALTER INDEX public.idx_text_annotations_metadata_gin_idx ATTACH PARTITION public.text_annotations_part_9_metadata_idx;
ALTER INDEX public.ix_text_annotations_normalized ATTACH PARTITION public.text_annotations_part_9_normalized_idx;
ALTER INDEX public.idx_text_annotations_normalized_fts ATTACH PARTITION public.text_annotations_part_9_normalized_idx1;
ALTER INDEX public.ix_text_annotations_owner_id ATTACH PARTITION public.text_annotations_part_9_owner_id_idx;
ALTER INDEX public.ix_text_annotations_patient_coref_text ATTACH PARTITION public.text_annotations_part_9_patient_coref_text_idx;
ALTER INDEX public.ix_text_annotations_patient_text ATTACH PARTITION public.text_annotations_part_9_patient_text_idx;
ALTER INDEX public.text_annotations_pkey ATTACH PARTITION public.text_annotations_part_9_pkey;
ALTER INDEX public.ix_text_annotations_sentence_id ATTACH PARTITION public.text_annotations_part_9_sentence_id_idx;
ALTER INDEX public.ix_text_annotations_time_text ATTACH PARTITION public.text_annotations_part_9_time_text_idx;
ALTER INDEX public.ix_text_annotations_type ATTACH PARTITION public.text_annotations_part_9_type_idx;
ALTER TABLE ONLY public.annotation_ontology_mappings
    ADD CONSTRAINT annotation_ontology_mappings_ontology_id_fkey FOREIGN KEY (ontology_id) REFERENCES public.ontology(id) ON DELETE CASCADE;
ALTER TABLE public.text_annotations
    ADD CONSTRAINT fk_text_annotations_owner_id FOREIGN KEY (owner_id) REFERENCES public.texts(id) ON DELETE CASCADE;
ALTER TABLE public.text_annotations
    ADD CONSTRAINT fk_text_annotations_sentence_id FOREIGN KEY (sentence_id) REFERENCES public.text_annotations(id) ON DELETE CASCADE;
ALTER TABLE public.text_annotations
    ADD CONSTRAINT fk_text_document_id FOREIGN KEY (document_id) REFERENCES public.documents(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.texts
    ADD CONSTRAINT fk_text_document_id FOREIGN KEY (document_id) REFERENCES public.documents(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.global_metadata
    ADD CONSTRAINT global_metadata_links_to_metadata_id_fkey FOREIGN KEY (links_to_metadata_id) REFERENCES public.global_metadata(id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.kb_entities
    ADD CONSTRAINT kb_entities_ontology_id_fkey FOREIGN KEY (ontology_id) REFERENCES public.ontology(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.kb_entity_aliases
    ADD CONSTRAINT kb_entity_aliases_kb_entity_id_fkey FOREIGN KEY (kb_entity_id) REFERENCES public.kb_entities(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.kb_entity_mentions
    ADD CONSTRAINT kb_entity_mentions_annotation_id_fkey FOREIGN KEY (annotation_id) REFERENCES public.text_annotations(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.kb_entity_mentions
    ADD CONSTRAINT kb_entity_mentions_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.documents(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.kb_entity_mentions
    ADD CONSTRAINT kb_entity_mentions_kb_entity_id_fkey FOREIGN KEY (kb_entity_id) REFERENCES public.kb_entities(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.ontology
    ADD CONSTRAINT ontology_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.ontology(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.sentence_topics
    ADD CONSTRAINT sentence_topics_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.documents(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.sentence_topics
    ADD CONSTRAINT sentence_topics_sentence_id_fkey FOREIGN KEY (sentence_id) REFERENCES public.text_annotations(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.sentence_topics
    ADD CONSTRAINT sentence_topics_topic_id_fkey FOREIGN KEY (topic_id) REFERENCES public.topics(id) ON DELETE CASCADE;
