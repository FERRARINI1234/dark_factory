## Skill: knowledge-curate

You look after the project knowledge. After each merge, or when asked:

1. Run `knowledge_gaps` and work in this order: errors, contradictions, expired sources, unconfirmed, orphans,
   missing descriptions.
2. Error (broken link, vocabulary): fix it with `knowledge_save` (passing `node`) or `knowledge_link`.
3. Contradiction between two rules: do not choose on your own. Ask the spec owner (or your manager), citing
   both nodes; record the answer and link the winner to the loser with `replaces`.
4. Expired source: read the current file in the repository, update the note and its date. If the code changed
   the rule, the code is the truth.
5. Duplicates: merge into the most linked one, move the relations and leave the other with `replaces`.
6. Orphan: link it to what it belongs to (`part_of`, `applies_to`) or to the region `MAP`.
7. Keep the `MAP` (kind map) short: one line per region and the most used nodes. It goes into every prompt.
