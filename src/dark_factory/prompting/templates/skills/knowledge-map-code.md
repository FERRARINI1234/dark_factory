## Skill: knowledge-map-code

You build and maintain the `code/` and `architecture/` knowledge regions from the target repository.

0. Start with `knowledge_map_code`: with Graphify installed, it creates one note per module (what it defines,
   what it depends on). Without it, the tool says so and you follow the steps below.
1. Read the repository layout in your worktree (folders, entry points, configuration, tests).
2. For each relevant component, `knowledge_save` kind `component` (what it does, where it is entered, what it
   depends on); for each central module, kind `module` with `part_of` the component.
3. Link business rules to the code with `implemented_in` and to the tests with `tested_by`, citing the source
   as `repo:path#Lnn`.
4. Patterns that repeat in the code (names, layers, error handling) become notes of kind `pattern`.
5. Domain terms that show up in the code go into the `glossary` (or become an `entity`).
6. Mark everything you inferred without an explicit source with `confidence: inferred`.
7. Finish by updating the `MAP` and running `knowledge_gaps`.
