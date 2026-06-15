# PlantUML Guidelines for C++ Reverse Engineering

## Class diagram rules

- Keep only architecturally meaningful classes in the top-level diagram.
- Prefer these relation types:
  - Inheritance: `Base <|-- Derived`
  - Composition/ownership: `Owner *-- Part`
  - Aggregation/reference: `Owner o-- Part`
  - Dependency/use: `A ..> B`
- Collapse boilerplate getters/setters when they hide domain behavior.
- Add notes only for constraints that are not visible in signatures.

## Sequence diagram rules

- Model one scenario per sequence diagram.
- Use domain participants (`Scheduler`, `TaskManager`, `Repository`) instead of low-level helper classes when possible.
- Name messages with intent, not implementation detail.
- Keep depth shallow first, then add `alt/opt/loop` blocks only when needed.

## PlantUML cleanup snippets

```plantuml
skinparam classAttributeIconSize 0
hide empty members
hide circle
```

```plantuml
autonumber
skinparam responseMessageBelowArrow true
```

## Validation checklist

- Confirm each relation by code evidence.
- Confirm sequence entry point is a real callable path.
- Remove dead participants with only one trivial interaction.
- Re-run diagram rendering after edits to ensure syntax validity.
