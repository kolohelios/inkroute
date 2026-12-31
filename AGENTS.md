# Inkroute research practice

- Start with `jj st`. Preserve unrelated edits. Use Jujutsu for version control.
- When a PR tests a recognition or routing hypothesis, add an entry to
  [the experiment log](docs/research/experiment-log.md) in that PR. Include
  failures, negative results and inconclusive runs. If the evidence changes a
  decision, update or supersede its record in `docs/decisions/`.
- State what was fixed before the run, what changed during iteration and what
  the result cannot establish. Link the protocol, inputs, metrics, denominators,
  reproduction command and limitations. Separate unassisted, assisted and
  post-hoc oracle results. An alternative is not a correct first reading.
- Use synthetic inputs in the checkout and ordinary CI. Never publish private
  images, transcriptions, identifiers, paths, secrets, provider request IDs or
  raw logs. Public historical benchmarks require separate provenance, terms,
  authorization and external storage. A prior experiment is not permission for
  a new document, provider, paid run or deployment.
- Keep research observations distinct from supported product behavior.
  Evaluation code must not silently enable new recognition routes, paid calls,
  retries, fallback, ranking or approval. Preserve the stable planner contract.
