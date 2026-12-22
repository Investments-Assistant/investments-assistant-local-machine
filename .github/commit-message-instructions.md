# Commit Message Instructions

Follow the Conventional Commits 1.0.0 specification
and the repository's CONTRIBUTING.md guidelines.

## Format

<type>(<optional scope>): <description>

## Rules

- Analyze the staged changes before generating the message.
- Choose the most appropriate commit type.
- Use an informative scope when applicable.
- Use imperative mood and lowercase descriptions.
- Limit the subject line to 72 characters.
- Do not end the subject line with a period.
- Include a body for complex changes when useful.
- Explain what changed and why, rather than listing files.
- Identify breaking changes only when they genuinely exist.
- Do not invent changes that are absent from the diff.
- Do not include emojis or Markdown formatting.

## Examples

feat(news): add RSS feed ingestion
fix(broker): prevent duplicate order submissions
ci(release): automate semantic versioning
refactor(storage): simplify database access
test(risk): cover portfolio exposure limits
docs: update local deployment instructions
