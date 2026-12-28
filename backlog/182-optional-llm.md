status: approved
approved_by: David Bracewell
approved_hash: 49edff9fab8d2969b9c3e7c6eea060225a02cbac35f3e7551595c81b88dccf9f

# 182-optional-llm Run with or without an LLM
Depends on: none

## User story
As an operator, I want the LLM to be optional and its key kept as a secret so that I can start without one and add it later.

## Context
At runtime, only topic naming uses the LLM. When a call fails, the topic keeps its keyword name, but each topic first tries the call and logs a full traceback. `AGENT_API_KEY` is a plain string read only from the environment.

## Acceptance criteria
- [ ] With `AGENT_BASE_URL` unset, topic finalization makes no LLM call, topics get their keyword names, and one log line says that LLM naming is off.
- [ ] With `AGENT_BASE_URL` set, topics are named by the configured model as before.
- [ ] When the endpoint is unreachable or returns an error, the affected topics keep their keyword names, and finalization still finishes and publishes its message.
- [ ] `AGENT_API_KEY` is read from the environment, or from `/run/secrets/AGENT_API_KEY` when that is unset.
- [ ] The key is masked when the settings are printed and never appears in logs, including when a call fails.
- [ ] An endpoint that needs no key works with `AGENT_API_KEY` unset.

## Out of scope
- Bundling a model.
- Changing the naming prompt.
- The LoRA agent and the training scripts.
