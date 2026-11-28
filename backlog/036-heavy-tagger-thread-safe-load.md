status: approved
approved_by: David Bracewell
approved_hash: 374c08bb21b95d5d2987167511b4368091b65ed536e763a81978dd2bfd5b6504

# 036-heavy-tagger-thread-safe-load The heavy tagger never runs a task head before its weights are loaded
Depends on: none

## User story
As a Lang3s user running the NLP pipeline with several threads, I want every heavy-tagger task head to be fully loaded before any thread uses it so that phrase chunks and tags are never produced from random weights.

## Acceptance criteria
- [ ] `load_model_head` in `pipeline/heavy_tagger/task.py` builds the head and loads its state dict into a local variable, and assigns `self.head` only after loading succeeds.
- [ ] `load_task` in `task_registry.py` loads each task at most once under a lock. Several threads asking for the same unloaded task all get the same fully loaded head.
- [ ] If loading a head fails, `task.head` stays `None` and the error reaches the caller.
- [ ] Moving heads to the inference device happens once at load time, not in `MultiTaskTransformer.forward` on every call.
- [ ] `torch.load` in `task.py` and `embedding.py` passes `weights_only=True`.
- [ ] Nlp tests cover each criterion above with small fake heads, including a test that starts several threads at once against a slow loader. No real model is downloaded.

## Out of scope
- Changing the heavy-tagger model or its tasks.
- Process-based parallelism.
